#include "local_snapshot_worker.hpp"

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "freertos/task.h"
#include "local_page_hash.hpp"
#include "local_page_mount.hpp"
#include "local_page_reader.hpp"
#include "local_snapshot_wire.hpp"

#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <new>

namespace {
constexpr const char* tag = "snapshot_worker";
constexpr auto caps = MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT;
using Store = local_snapshot_store::Store<LocalPageHash>;
using Session = local_snapshot_sync::Session<Store, LocalPageHash>;

void log_psram(const char* phase)
{
    ESP_LOGI(tag, "PSRAM_DIAG phase=%s free=%u largest=%u", phase,
             static_cast<unsigned>(heap_caps_get_free_size(caps)),
             static_cast<unsigned>(heap_caps_get_largest_free_block(caps)));
}

const char* status_name(local_snapshot_sync::Status status)
{
    using local_snapshot_sync::Status;
    switch (status) {
        case Status::ready: return "READY";
        case Status::present: return "PRESENT";
        case Status::missing: return "MISSING";
        case Status::invalid: return "INVALID";
        case Status::io_error: return "IO_ERROR";
        case Status::no_space: return "NO_SPACE";
        case Status::session_error: return "SESSION_ERROR";
        case Status::busy: return "BUSY";
        case Status::order_error: return "ORDER_ERROR";
        case Status::stored: return "STORED";
        case Status::published: return "PUBLISHED";
        case Status::clear: return "CLEAR";
        case Status::pending: return "PENDING";
    }
    return "IO_ERROR";
}
}

bool LocalSnapshotWorker::start()
{
    if (commands_ || responses_ || page_responses_ || page_gate_) return false;
    commands_ = xQueueCreate(2, sizeof(Command));
    responses_ = xQueueCreate(2, sizeof(Response));
    page_responses_ = xQueueCreate(1, sizeof(PageResponse));
    page_gate_ = xSemaphoreCreateMutex();
    if (!commands_ || !responses_ || !page_responses_ || !page_gate_ ||
        xTaskCreate(task_entry, "snapshot", 32768, this, 1, nullptr) != pdPASS) {
        if (commands_) vQueueDelete(commands_);
        if (responses_) vQueueDelete(responses_);
        if (page_responses_) vQueueDelete(page_responses_);
        if (page_gate_) vSemaphoreDelete(page_gate_);
        commands_ = nullptr;
        responses_ = nullptr;
        page_responses_ = nullptr;
        page_gate_ = nullptr;
        return false;
    }
    return true;
}

bool LocalSnapshotWorker::submit(std::string_view nonce, std::string_view line)
{
    if (!available() || nonce.size() != 32 || line.empty() || line.size() > Command{}.line.size()) return false;
    if (!page_gate_ || xSemaphoreTake(page_gate_, 0) != pdTRUE) return false;
    Command command{};
    std::copy(nonce.begin(), nonce.end(), command.nonce.begin());
    std::copy(line.begin(), line.end(), command.line.begin());
    command.length = line.size();
    const bool accepted = available() && uxQueueSpacesAvailable(commands_) > 1 &&
        xQueueSend(commands_, &command, 0) == pdTRUE;
    xSemaphoreGive(page_gate_);
    return accepted;
}

bool LocalSnapshotWorker::receive(Response& response)
{
    return responses_ && xQueueReceive(responses_, &response, 0) == pdTRUE;
}

bool LocalSnapshotWorker::request_page(const PageRequest& request)
{
    const std::string_view session(request.session.data(), request.session.size());
    if (!available() || !local_snapshot_wire::hex_token(session, 32) ||
        session == "00000000000000000000000000000000" || !request.page ||
        !request.generation || request.profile_ordinal >= 4096 || request.page_index >= 10000 ||
        std::all_of(request.revision.begin(), request.revision.end(), [](uint8_t value) { return value == 0; }))
        return false;
    if (!page_gate_ || xSemaphoreTake(page_gate_, 0) != pdTRUE) return false;
    bool expected = false;
    if (!available() || !page_pending_.compare_exchange_strong(expected, true, std::memory_order_acq_rel)) {
        xSemaphoreGive(page_gate_);
        return false;
    }
    page_completed_.store(false, std::memory_order_release);
    Command command{};
    command.type = Command::Type::page;
    command.page = request;
    if (xQueueSendToFront(commands_, &command, 0) != pdTRUE) {
        page_pending_.store(false, std::memory_order_release);
        xSemaphoreGive(page_gate_);
        return false;
    }
    xSemaphoreGive(page_gate_);
    return true;
}

bool LocalSnapshotWorker::receive_page(PageResponse& response)
{
    if (!page_gate_ || xSemaphoreTake(page_gate_, 0) != pdTRUE) return false;
    bool received = false;
    if (!page_received_ && page_pending_.load(std::memory_order_acquire) &&
        page_completed_.load(std::memory_order_acquire)) {
        if (page_failure_ready_) {
            response = page_failure_;
            page_failure_ready_ = false;
            received = true;
        } else if (xQueueReceive(page_responses_, &response, 0) == pdTRUE) {
            received = true;
        } else {
            ESP_LOGE(tag, "Completed local page response is missing");
        }
        page_received_ = received;
    }
    xSemaphoreGive(page_gate_);
    return received;
}

bool LocalSnapshotWorker::complete_page_locked(const PageResponse& response)
{
    const bool queued = xQueueSend(page_responses_, &response, 0) == pdTRUE;
    if (!queued) {
        page_failure_ = {};
        page_failure_.request = response.request;
        page_failure_ready_ = true;
        available_.store(false, std::memory_order_release);
    }
    page_completed_.store(true, std::memory_order_release);
    return queued;
}

void LocalSnapshotWorker::fail_pending_page_locked()
{
    if (!page_pending_.load(std::memory_order_acquire) ||
        page_completed_.load(std::memory_order_acquire))
        return;
    Command pending{};
    while (xQueueReceive(commands_, &pending, 0) == pdTRUE) {
        if (pending.type != Command::Type::page) continue;
        PageResponse response{};
        response.request = pending.page;
        if (!complete_page_locked(response))
            ESP_LOGE(tag, "Interrupted local page response stored outside the full queue");
        return;
    }
    ESP_LOGE(tag, "Cannot find interrupted local page request");
}

bool LocalSnapshotWorker::release_page()
{
    if (!page_received_) return false;
    page_received_ = false;
    page_pending_.store(false, std::memory_order_release);
    return true;
}

void LocalSnapshotWorker::task_entry(void* argument)
{
    static_cast<LocalSnapshotWorker*>(argument)->run();
    vTaskDelete(nullptr);
}

void LocalSnapshotWorker::run()
{
    LocalPageMount mount;
    const auto error = mount.mount();
    if (error != ESP_OK) {
        ESP_LOGW(tag, "Snapshot partition unavailable: %s", esp_err_to_name(error));
        return;
    }
    auto* transfer = static_cast<uint8_t*>(heap_caps_malloc(local_page_manifest::max_bytes, caps));
    auto* scratch = static_cast<uint8_t*>(heap_caps_malloc(ProfilePageProtocol::icon_bytes, caps));
    auto* plan = static_cast<uint8_t*>(heap_caps_malloc(local_pending_manifest::max_bytes, caps));
    void* store_memory = heap_caps_malloc(sizeof(Store), caps);
    void* journal_memory = heap_caps_malloc(sizeof(local_pending_journal::Journal), caps);
    if (!transfer || !scratch || !plan || !store_memory || !journal_memory) {
        ESP_LOGE(tag, "Cannot allocate snapshot buffers in PSRAM");
        heap_caps_free(transfer);
        heap_caps_free(scratch);
        heap_caps_free(plan);
        heap_caps_free(store_memory);
        heap_caps_free(journal_memory);
        const auto unmount_error = mount.unmount();
        if (unmount_error != ESP_OK) ESP_LOGE(tag, "Unmount failed: %s", esp_err_to_name(unmount_error));
        return;
    }
    auto* store = new (store_memory) Store(LocalPageMount::base_path, scratch, ProfilePageProtocol::icon_bytes,
                                            nullptr, 0);
    auto* journal = new (journal_memory) local_pending_journal::Journal(LocalPageMount::base_path);
    Session session(*store, transfer, local_page_manifest::max_bytes);
    std::size_t removed = 0;
    if (!session.enable_journal(*journal, plan, local_pending_manifest::max_bytes) ||
        store->cleanup_stages(16, removed) != revision_slots::IoResult::ok) {
        ESP_LOGE(tag, "Cannot recover snapshot journal or interrupted objects");
        journal->~Journal();
        store->~Store();
        heap_caps_free(journal_memory);
        heap_caps_free(store_memory);
        heap_caps_free(plan);
        heap_caps_free(scratch);
        heap_caps_free(transfer);
        const auto unmount_error = mount.unmount();
        if (unmount_error != ESP_OK) ESP_LOGE(tag, "Unmount failed: %s", esp_err_to_name(unmount_error));
        return;
    }
    bool cleanup_pending = removed == 16;
    if (cleanup_pending) ESP_LOGW(tag, "More interrupted snapshot objects may remain");
    std::array<char, 33> session_nonce{};
    available_.store(true, std::memory_order_release);
    ESP_LOGI(tag, "Snapshot storage ready");
    log_psram("worker-ready");
    for (;;) {
        Command command{};
        if (xQueueReceive(commands_, &command, pdMS_TO_TICKS(500)) != pdTRUE) {
            if (cleanup_pending) {
                if (store->cleanup_stages(4, removed) != revision_slots::IoResult::ok) {
                    ESP_LOGE(tag, "Cannot recover interrupted snapshot objects");
                    available_.store(false, std::memory_order_release);
                    break;
                }
                cleanup_pending = removed == 4;
            }
            continue;
        }
        if (command.type == Command::Type::page) {
            PageResponse response{};
            response.request = command.page;
            {
                local_page_reader::Reader reader(*store);
                local_snapshot_store::IndexedPage identity;
                response.result = reader.load(command.page.profile_ordinal, command.page.page_index,
                                              command.page.generation, command.page.revision,
                                              *command.page.page, identity);
                if (response.result == revision_slots::Result::ok) {
                    std::copy(identity.profile_id.begin(), identity.profile_id.end(), response.profile_id.begin());
                    std::copy(identity.page_id.begin(), identity.page_id.end(), response.page_id.begin());
                    response.profile_id_size = identity.profile_id.size();
                    response.page_id_size = identity.page_id.size();
                    response.page_count = identity.page_count;
                }
            }
            log_psram("page-open");
            xSemaphoreTake(page_gate_, portMAX_DELAY);
            const bool queued = complete_page_locked(response);
            xSemaphoreGive(page_gate_);
            if (!queued) {
                ESP_LOGE(tag, "Local page response queue full; disabling synchronization");
                available_.store(false, std::memory_order_release);
                break;
            }
            continue;
        }
        const std::string_view nonce(command.nonce.data(), 32);
        if (command.nonce != session_nonce) {
            session_nonce = command.nonce;
            if (!session.reset(nonce)) {
                ESP_LOGE(tag, "Invalid snapshot session");
                continue;
            }
        }
        const auto reply = local_snapshot_wire::consume(session, std::string_view(command.line.data(), command.length));
        if (reply.status == local_snapshot_sync::Status::stored) log_psram("object-stored");
        if (reply.status == local_snapshot_sync::Status::published) log_psram("published");
        if (!reply.replyable) {
            ESP_LOGW(tag, "Invalid snapshot request");
            continue;
        }
        Response response{};
        std::copy(reply.nonce.begin(), reply.nonce.end(), response.nonce.begin());
        const int length = std::snprintf(
            response.frame.data(), response.frame.size(), "DREAMPAD/1 SNAP_RESULT %.*s %.*s %s %u %" PRIu64 "%s%s\n",
            static_cast<int>(reply.nonce.size()), reply.nonce.data(),
            static_cast<int>(reply.transaction.size()), reply.transaction.data(),
            status_name(reply.status), static_cast<unsigned>(reply.position), reply.generation,
            reply.status == local_snapshot_sync::Status::pending ? " " : "",
            reply.pending_revision.data());
        if (length <= 0 || static_cast<std::size_t>(length) >= response.frame.size()) {
            ESP_LOGE(tag, "Snapshot response exceeds the transport limit");
            continue;
        }
        response.length = static_cast<std::size_t>(length);
        if (xQueueSend(responses_, &response, pdMS_TO_TICKS(100)) != pdTRUE) {
            ESP_LOGE(tag, "Snapshot response queue full; disabling synchronization");
            available_.store(false, std::memory_order_release);
            break;
        }
    }
    available_.store(false, std::memory_order_release);
    if (xSemaphoreTake(page_gate_, portMAX_DELAY) == pdTRUE) {
        fail_pending_page_locked();
        xSemaphoreGive(page_gate_);
    } else {
        ESP_LOGE(tag, "Cannot lock local page request gate during shutdown");
    }
    journal->~Journal();
    store->~Store();
    heap_caps_free(journal_memory);
    heap_caps_free(store_memory);
    heap_caps_free(plan);
    heap_caps_free(scratch);
    heap_caps_free(transfer);
    const auto unmount_error = mount.unmount();
    if (unmount_error != ESP_OK) ESP_LOGE(tag, "Unmount failed: %s", esp_err_to_name(unmount_error));
}
