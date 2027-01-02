#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "profile_page_protocol.hpp"
#include "revision_slots.hpp"
#include "host_connection.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <string_view>
#include <thread>
#include <vector>

#define private public
#include "local_snapshot_worker.hpp"
#undef private

#include "local_page_navigator.hpp"
#include "local_page_mount.hpp"
#include "freertos/task.h"

struct FakeQueue {
    std::mutex gate;
    std::deque<std::vector<unsigned char>> items;
    std::size_t capacity;
    std::size_t item_size;
};

struct FakeSemaphore { std::mutex gate; };

QueueHandle_t xQueueCreate(std::size_t length, std::size_t item_size)
{
    auto* queue = new FakeQueue;
    queue->capacity = length;
    queue->item_size = item_size;
    return queue;
}

BaseType_t xQueueSend(QueueHandle_t queue, const void* item, TickType_t)
{
    std::lock_guard<std::mutex> lock(queue->gate);
    if (queue->items.size() >= queue->capacity) return 0;
    const auto* bytes = static_cast<const unsigned char*>(item);
    queue->items.emplace_back(bytes, bytes + queue->item_size);
    return pdTRUE;
}

BaseType_t xQueueSendToFront(QueueHandle_t queue, const void* item, TickType_t)
{
    std::lock_guard<std::mutex> lock(queue->gate);
    if (queue->items.size() >= queue->capacity) return 0;
    const auto* bytes = static_cast<const unsigned char*>(item);
    queue->items.emplace_front(bytes, bytes + queue->item_size);
    return pdTRUE;
}

std::size_t uxQueueSpacesAvailable(QueueHandle_t queue)
{
    std::lock_guard<std::mutex> lock(queue->gate);
    return queue->capacity - queue->items.size();
}

BaseType_t xQueueReceive(QueueHandle_t queue, void* item, TickType_t)
{
    std::lock_guard<std::mutex> lock(queue->gate);
    if (queue->items.empty()) return 0;
    std::memcpy(item, queue->items.front().data(), queue->item_size);
    queue->items.pop_front();
    return pdTRUE;
}

void vQueueDelete(QueueHandle_t queue) { delete queue; }
SemaphoreHandle_t xSemaphoreCreateMutex() { return new FakeSemaphore; }
BaseType_t xSemaphoreTake(SemaphoreHandle_t semaphore, TickType_t timeout)
{
    if (timeout == portMAX_DELAY) {
        semaphore->gate.lock();
        return pdTRUE;
    }
    return semaphore->gate.try_lock() ? pdTRUE : 0;
}
BaseType_t xSemaphoreGive(SemaphoreHandle_t semaphore)
{
    semaphore->gate.unlock();
    return pdTRUE;
}
void vSemaphoreDelete(SemaphoreHandle_t semaphore) { delete semaphore; }
BaseType_t xTaskCreate(void (*)(void*), const char*, unsigned, void*, unsigned, void*) { return pdPASS; }
void vTaskDelete(void*) {}
static int failed_allocation = -1;
static int allocation_count = 0;
static int live_allocations = 0;
static bool mount_succeeds = false;
static int unmount_count = 0;
void* heap_caps_malloc(std::size_t size, unsigned)
{
    if (allocation_count++ == failed_allocation) return nullptr;
    auto* memory = std::malloc(size);
    if (memory) ++live_allocations;
    return memory;
}
void heap_caps_free(void* memory)
{
    if (memory) --live_allocations;
    std::free(memory);
}
std::size_t heap_caps_get_free_size(unsigned) { return 1024 * 1024; }
std::size_t heap_caps_get_largest_free_block(unsigned) { return 1024 * 1024; }
const char* esp_err_to_name(esp_err_t) { return "test"; }
esp_err_t LocalPageMount::mount() { return mount_succeeds ? ESP_OK : 1; }
esp_err_t LocalPageMount::unmount() { ++unmount_count; return ESP_OK; }

static void cleanup(LocalSnapshotWorker& worker)
{
    vQueueDelete(worker.commands_);
    vQueueDelete(worker.responses_);
    vQueueDelete(worker.page_responses_);
    vSemaphoreDelete(worker.page_gate_);
}

static LocalSnapshotWorker::PageRequest request(ProfilePageProtocol& page)
{
    LocalSnapshotWorker::PageRequest value{};
    value.session.fill('a');
    value.revision[0] = 1;
    value.generation = 1;
    value.page = &page;
    return value;
}

static void shutdown(LocalSnapshotWorker& worker)
{
    worker.available_.store(false, std::memory_order_release);
    assert(xSemaphoreTake(worker.page_gate_, portMAX_DELAY) == pdTRUE);
    worker.fail_pending_page_locked();
    assert(xSemaphoreGive(worker.page_gate_) == pdTRUE);
}

static void finish_page(LocalSnapshotWorker& worker, const char* profile, const char* page_id,
                        std::size_t profile_size = 0)
{
    LocalSnapshotWorker::Command command{};
    assert(xQueueReceive(worker.commands_, &command, 0) == pdTRUE);
    assert(command.type == LocalSnapshotWorker::Command::Type::page);
    LocalSnapshotWorker::PageResponse response{};
    response.request = command.page;
    response.result = revision_slots::Result::ok;
    if (!profile_size) profile_size = std::strlen(profile);
    std::copy(profile, profile + profile_size, response.profile_id.begin());
    std::copy(page_id, page_id + std::strlen(page_id), response.page_id.begin());
    response.profile_id_size = profile_size;
    response.page_id_size = std::strlen(page_id);
    response.page_count = 2;
    assert(xSemaphoreTake(worker.page_gate_, portMAX_DELAY) == pdTRUE);
    assert(worker.complete_page_locked(response));
    assert(xSemaphoreGive(worker.page_gate_) == pdTRUE);
}

int main()
{
    mount_succeeds = true;
    for (int failed = 0; failed < 5; ++failed) {
        failed_allocation = failed;
        allocation_count = 0;
        unmount_count = 0;
        LocalSnapshotWorker worker;
        worker.run();
        assert(!worker.available());
        assert(allocation_count == 5 && live_allocations == 0 && unmount_count == 1);
    }
    failed_allocation = -1;
    mount_succeeds = false;
    {
        std::array<uint8_t, 4> storage{}, first{1, 2, 3, 4}, second{4, 3, 2, 1};
        IconCache icons;
        icons.initialize(storage.data(), 1, storage.size());
        IconCache::Digest a{}, b{};
        b[0] = 1;
        assert(icons.put(a, 1, first.data()));
        assert(icons.capacity() == 1 && icons.used() == 1 && icons.contains(a, 1));
        assert(icons.pin(a, 1));
        assert(!icons.put(b, 2, second.data()));
        assert(icons.find(a, 1));
        icons.clear_pins();
        assert(icons.put(b, 2, second.data()));
        assert(!icons.find(a, 1) && icons.find(b, 2));
        assert(!icons.contains(a, 1) && icons.contains(b, 2));
    }
    {
        HostConnection connection;
        connection.start(100);
        assert(!connection.expired(15099, true));
        assert(connection.expired(15100, true));
        connection.start(15100);
        connection.received(15101);
        assert(!connection.expired(15102, true));
    }
    ProfilePageProtocol page(nullptr, 0);
    const auto job = request(page);
    {
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        assert(worker.submit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "snapshot command"));
        assert(!worker.submit("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "second snapshot command"));
        assert(worker.request_page(job));
        assert(!worker.request_page(job));
        LocalSnapshotWorker::Command command{};
        assert(xQueueReceive(worker.commands_, &command, 0) == pdTRUE);
        assert(command.type == LocalSnapshotWorker::Command::Type::page);
        LocalSnapshotWorker::Command wire{};
        assert(xQueueReceive(worker.commands_, &wire, 0) == pdTRUE);
        assert(wire.type == LocalSnapshotWorker::Command::Type::wire);
        LocalSnapshotWorker::PageResponse produced{};
        produced.request = command.page;
        produced.result = revision_slots::Result::ok;
        assert(xSemaphoreTake(worker.page_gate_, portMAX_DELAY) == pdTRUE);
        assert(worker.complete_page_locked(produced));
        assert(xSemaphoreGive(worker.page_gate_) == pdTRUE);
        LocalSnapshotWorker::PageResponse received{};
        assert(worker.receive_page(received));
        assert(received.result == revision_slots::Result::ok && received.request.page == &page);
        assert(!worker.receive_page(received));
        assert(!worker.request_page(job));
        assert(worker.release_page());
        assert(!worker.release_page());
        assert(worker.request_page(job));
        shutdown(worker);
        assert(worker.receive_page(received));
        assert(received.result == revision_slots::Result::io_error && received.request.page == &page);
        assert(worker.release_page());
        cleanup(worker);
    }
    {
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        assert(worker.request_page(job));
        LocalSnapshotWorker::Command command{};
        assert(xQueueReceive(worker.commands_, &command, 0) == pdTRUE);
        LocalSnapshotWorker::PageResponse unrelated{};
        assert(xQueueSend(worker.page_responses_, &unrelated, 0) == pdTRUE);
        LocalSnapshotWorker::PageResponse produced{};
        produced.request = command.page;
        produced.result = revision_slots::Result::ok;
        assert(xSemaphoreTake(worker.page_gate_, portMAX_DELAY) == pdTRUE);
        assert(!worker.complete_page_locked(produced));
        assert(xSemaphoreGive(worker.page_gate_) == pdTRUE);
        assert(!worker.available());
        LocalSnapshotWorker::PageResponse received{};
        assert(worker.receive_page(received));
        assert(received.result == revision_slots::Result::io_error && received.request.page == &page);
        assert(worker.release_page());
        assert(!worker.receive_page(received));
        cleanup(worker);
    }
    for (int attempt = 0; attempt < 1000; ++attempt) {
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        std::atomic<bool> ready{false};
        std::thread closer([&] {
            while (!ready.load(std::memory_order_acquire)) std::this_thread::yield();
            shutdown(worker);
        });
        ready.store(true, std::memory_order_release);
        const bool accepted = worker.request_page(job);
        closer.join();
        LocalSnapshotWorker::PageResponse received{};
        if (accepted) {
            assert(worker.receive_page(received));
            assert(received.result == revision_slots::Result::io_error && received.request.page == &page);
            assert(worker.release_page());
        } else {
            assert(!worker.receive_page(received));
        }
        cleanup(worker);
    }
    {
        using local_page_navigator::Navigator;
        using local_page_navigator::Result;
        bool local_view = true;
        local_page_navigator::remote_page_committed(local_view, true);
        assert(local_view);
        assert(!local_page_navigator::actions_allowed(local_view, false, false));
        assert(!local_page_navigator::actions_allowed(local_view, true, true));
        assert(local_page_navigator::actions_allowed(local_view, false, true));
        local_page_navigator::remote_page_committed(local_view, false);
        assert(!local_view);
        assert(local_page_navigator::actions_allowed(local_view, false, false));
        constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        constexpr std::string_view next_session = "cccccccccccccccccccccccccccccccc";
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        ProfilePageProtocol local_page(nullptr, 0);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
            "dddddddddddddddddddddddddddddddd 1 2 43 G", session).type == ProfilePageProtocol::Type::begin);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd",
            session).type == ProfilePageProtocol::Type::commit);
        Navigator navigation(worker, local_page);
        assert(navigation.connect(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        assert(navigation.request(1) == Result::ok);
        assert(!navigation.actions_allowed());
        assert(navigation.poll() == Result::waiting);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.transfer() == "aaaaaaaaaaaaaaaa0000000000000001");
        assert(!navigation.actions_allowed());
        assert(navigation.commit() == Result::ok);
        assert(navigation.pending() && navigation.pending()->page_index == 1 &&
               navigation.pending()->profile_ordinal == 3 && navigation.pending()->page.view() == "page-1");
        assert(!navigation.actions_allowed());
        assert(navigation.pause_session(next_session) == Result::stale);
        assert(navigation.armed());
        assert(navigation.pause_session(session) == Result::busy);
        assert(!navigation.armed() && navigation.pending());
        assert(navigation.acknowledge(session, 1) == local_page_activation::Result::ok);
        assert(!navigation.actions_allowed());
        assert(navigation.pause_session(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        assert(!navigation.actions_allowed());
        assert(navigation.request(1) == Result::ok);
        assert(!navigation.actions_allowed());
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::stale);
        assert(!navigation.actions_allowed());
        assert(navigation.request(1) == Result::ok);
        assert(navigation.disconnect());
        assert(navigation.connect(next_session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::stale);
        assert(navigation.request(1) == Result::ok);
        finish_page(worker, "other", "page-1");
        assert(navigation.poll() == Result::stale);
        assert(navigation.request(1) == Result::ok);
        finish_page(worker, "profile\0other", "page-1", 13);
        assert(navigation.poll() == Result::stale);
        assert(navigation.request(1) == Result::ok);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.disconnect());
        assert(!navigation.actions_allowed());
        assert(!worker.page_pending_.load());
        cleanup(worker);
    }
    {
        using local_page_navigator::Navigator;
        using local_page_navigator::Result;
        constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        ProfilePageProtocol local_page(nullptr, 0);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
            "dddddddddddddddddddddddddddddddd 1 2 43 G", session).type == ProfilePageProtocol::Type::begin);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd",
            session).type == ProfilePageProtocol::Type::commit);
        PageCache cache;
        IconCache icons;
        Navigator navigation(worker, local_page, &cache, &icons);
        assert(navigation.connect(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        assert(navigation.request(1) == Result::ok);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.commit() == Result::ok);
        assert(navigation.acknowledge(session, 1) == local_page_activation::Result::ok);
        assert(navigation.request(1) == Result::ok);
        assert(!worker.page_pending_.load());
        assert(navigation.poll() == Result::ready);
        assert(!navigation.actions_allowed());
        assert(navigation.transfer() == "aaaaaaaaaaaaaaaa0000000000000002");
        assert(navigation.commit() == Result::ok);
        assert(navigation.pending() && navigation.pending()->page.view() == "page-1");
        assert(navigation.acknowledge(session, 2) == local_page_activation::Result::ok);
        assert(navigation.authorize(revision, 8, 3, "profile", 2) == Result::ok);
        assert(navigation.request(1) == Result::ok);
        assert(worker.page_pending_.load());
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.discard());
        assert(!worker.page_pending_.load());
        cleanup(worker);
    }
    {
        using local_page_navigator::Navigator;
        using local_page_navigator::Result;
        constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        std::vector<uint8_t> buffer(ProfilePageProtocol::icon_buffer_bytes);
        std::vector<uint8_t> pixels(ProfilePageProtocol::icon_bytes, 0x55);
        std::vector<uint8_t> storage(ProfilePageProtocol::icon_bytes);
        ProfilePageProtocol local_page(buffer.data(), buffer.size());
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
            "dddddddddddddddddddddddddddddddd 1 2 43 G", session).type == ProfilePageProtocol::Type::begin);
        assert(local_page.consume(
            "DREAMPAD/1 ICON_TILE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd "
            "0 123456 01234567 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            session).type == ProfilePageProtocol::Type::reference);
        local_page.use_cached_icon(0, pixels.data());
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd",
            session).type == ProfilePageProtocol::Type::commit);
        PageCache cache;
        IconCache icons;
        icons.initialize(storage.data(), 1, ProfilePageProtocol::icon_bytes);
        Navigator navigation(worker, local_page, &cache, &icons);
        assert(navigation.connect(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        assert(navigation.request(1) == Result::ok);
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.commit() == Result::ok);
        assert(navigation.acknowledge(session, 1) == local_page_activation::Result::ok);
        std::fill(buffer.begin(), buffer.end(), 0);
        assert(navigation.request(1) == Result::ok);
        assert(!worker.page_pending_.load());
        assert(navigation.poll() == Result::ready);
        assert(std::equal(pixels.begin(), pixels.begin() + local_page.current_icon_bytes(),
                          local_page.icon(0)));
        assert(navigation.commit() == Result::ok);
        assert(navigation.acknowledge(session, 2) == local_page_activation::Result::ok);
        IconCache::Digest other{};
        icons.put(other, 0, pixels.data());
        assert(navigation.request(1) == Result::ok);
        assert(worker.page_pending_.load());
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll() == Result::ready);
        assert(navigation.discard());
        cleanup(worker);
    }
    {
        using local_page_navigator::Navigator;
        using local_page_navigator::Result;
        constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        ProfilePageProtocol local_page(nullptr, 0);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_BEGIN aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
            "dddddddddddddddddddddddddddddddd 1 2 43 G", session).type == ProfilePageProtocol::Type::begin);
        assert(local_page.consume(
            "DREAMPAD/1 PAGE_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd",
            session).type == ProfilePageProtocol::Type::commit);
        PageCache cache;
        IconCache icons;
        Navigator navigation(worker, local_page, &cache, &icons);
        assert(navigation.connect(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        assert(navigation.prefetch(4, 1) == Result::ok);
        assert(navigation.poll_prefetch() == Result::waiting);
        assert(navigation.request(1) == Result::busy);
        finish_page(worker, "other", "other-page");
        assert(navigation.poll_prefetch() == Result::stale);
        assert(!worker.page_pending_.load());
        assert(navigation.prefetch(4, 1) == Result::ok);
        finish_page(worker, "other", "other-page");
        assert(navigation.poll_prefetch() == Result::ok);
        assert(navigation.authorize(revision, 7, 4, "other", 2) == Result::ok);
        assert(navigation.request(1) == Result::ok);
        assert(!worker.page_pending_.load());
        assert(navigation.poll() == Result::ready);
        assert(navigation.commit() == Result::ok);
        assert(navigation.pending() && navigation.pending()->profile.view() == "other" &&
               navigation.pending()->page.view() == "other-page");
        assert(navigation.acknowledge(session, 1) == local_page_activation::Result::ok);
        assert(navigation.prefetch(3, 1) == Result::ok);
        assert(navigation.pause());
        finish_page(worker, "profile", "page-1");
        assert(navigation.poll_prefetch() == Result::stale);
        assert(!worker.page_pending_.load());
        assert(navigation.authorize(revision, 7, 4, "other", 2) == Result::ok);
        std::array<local_page_navigator::PrefetchTarget, PageCache::capacity> targets{};
        targets[0] = {4, 1};
        targets[1] = {3, 1};
        assert(navigation.set_prefetch_plan(session, revision, 8, targets, 2) == Result::stale);
        targets[1] = targets[0];
        assert(navigation.set_prefetch_plan(session, revision, 7, targets, 2) == Result::invalid);
        targets[1] = {3, 1};
        assert(navigation.set_prefetch_plan(session, revision, 7, targets, 2) == Result::ok);
        assert(navigation.advance_prefetch() == Result::ok);
        assert(worker.page_pending_.load());
        finish_page(worker, "profile", "page-1");
        assert(navigation.advance_prefetch() == Result::ok);
        assert(!worker.page_pending_.load());
        assert(navigation.advance_prefetch() == Result::ok);
        assert(!worker.page_pending_.load());
        targets[0] = {5, 1};
        assert(navigation.set_prefetch_plan(session, revision, 7, targets, 1) == Result::ok);
        assert(navigation.advance_prefetch() == Result::ok);
        assert(worker.page_pending_.load());
        assert(navigation.set_prefetch_plan(session, revision, 7, targets, 0) == Result::ok);
        finish_page(worker, "another", "another-page");
        assert(navigation.poll_prefetch() == Result::stale);
        assert(navigation.advance_prefetch() == Result::ok);
        assert(!worker.page_pending_.load());
        cleanup(worker);
    }
    {
        using local_page_navigator::Navigator;
        using local_page_navigator::Result;
        constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        constexpr std::string_view revision = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
        LocalSnapshotWorker worker;
        assert(worker.start());
        worker.available_.store(true);
        std::vector<uint8_t> buffer(ProfilePageProtocol::icon_buffer_bytes);
        std::vector<uint8_t> pixels(ProfilePageProtocol::icon_bytes, 0x55);
        std::vector<uint8_t> storage(ProfilePageProtocol::icon_bytes);
        ProfilePageProtocol local_page(buffer.data(), buffer.size());
        const auto prepare = [&](int index, char digest) {
            std::string begin = "DREAMPAD/1 PAGE_BEGIN " + std::string(session) +
                " dddddddddddddddddddddddddddddddd " + std::to_string(index) + " 2 43 G";
            std::string icon = "DREAMPAD/1 ICON_TILE " + std::string(session) +
                " dddddddddddddddddddddddddddddddd 0 123456 01234567 " + std::string(64, digest);
            assert(local_page.consume(begin, session).type == ProfilePageProtocol::Type::begin);
            assert(local_page.consume(icon, session).type == ProfilePageProtocol::Type::reference);
            local_page.use_cached_icon(0, pixels.data());
            assert(local_page.consume(
                "DREAMPAD/1 PAGE_COMMIT aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa dddddddddddddddddddddddddddddddd",
                session).type == ProfilePageProtocol::Type::commit);
        };
        PageCache cache;
        IconCache icons;
        icons.initialize(storage.data(), 1, ProfilePageProtocol::icon_bytes);
        Navigator navigation(worker, local_page, &cache, &icons);
        assert(navigation.connect(session) == Result::ok);
        assert(navigation.authorize(revision, 7, 3, "profile", 2) == Result::ok);
        std::array<local_page_navigator::PrefetchTarget, PageCache::capacity> targets{};
        targets[0] = {3, 0};
        targets[1] = {3, 1};
        assert(navigation.set_prefetch_plan(session, revision, 7, targets, 2) == Result::ok);
        assert(navigation.advance_prefetch() == Result::ok);
        prepare(0, 'a');
        finish_page(worker, "profile", "first");
        assert(navigation.poll_prefetch() == Result::ok);
        assert(navigation.advance_prefetch() == Result::ok);
        prepare(1, 'b');
        finish_page(worker, "profile", "second");
        assert(navigation.poll_prefetch() == Result::incomplete);
        assert(navigation.request(0) == Result::ok);
        assert(!worker.page_pending_.load());
        assert(navigation.poll() == Result::ready);
        assert(navigation.page().digest(0)[0] == 0xaa);
        assert(navigation.discard());
        cleanup(worker);
    }
}
