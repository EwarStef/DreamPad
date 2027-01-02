#pragma once

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "profile_page_protocol.hpp"
#include "revision_slots.hpp"

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <string_view>

class LocalSnapshotWorker {
public:
    struct Response {
        std::array<char, 33> nonce{};
        std::array<char, 192> frame{};
        std::size_t length = 0;
    };

    struct PageRequest {
        std::array<char, 32> session{};
        std::array<uint8_t, 16> revision{};
        uint64_t generation = 0;
        std::size_t profile_ordinal = 0;
        std::size_t page_index = 0;
        ProfilePageProtocol* page = nullptr;
    };

    struct PageResponse {
        PageRequest request{};
        revision_slots::Result result = revision_slots::Result::io_error;
        std::array<char, 257> profile_id{};
        std::array<char, 257> page_id{};
        std::size_t profile_id_size = 0;
        std::size_t page_id_size = 0;
        std::size_t page_count = 0;
    };

    bool start();
    bool available() const { return available_.load(std::memory_order_acquire); }
    bool submit(std::string_view nonce, std::string_view line);
    bool receive(Response& response);
    // Call these on the UI task. Keep buffers untouched until release and recheck identity before displaying.
    bool request_page(const PageRequest& request);
    bool receive_page(PageResponse& response);
    bool release_page();

private:
    struct Command {
        enum class Type { wire, page };
        Type type = Type::wire;
        std::array<char, 33> nonce{};
        std::array<char, 512> line{};
        std::size_t length = 0;
        PageRequest page{};
    };

    static void task_entry(void* argument);
    void run();
    bool complete_page_locked(const PageResponse& response);
    void fail_pending_page_locked();

    QueueHandle_t commands_ = nullptr;
    QueueHandle_t responses_ = nullptr;
    QueueHandle_t page_responses_ = nullptr;
    SemaphoreHandle_t page_gate_ = nullptr;
    std::atomic<bool> available_{false};
    std::atomic<bool> page_pending_{false};
    std::atomic<bool> page_completed_{false};
    PageResponse page_failure_{};
    bool page_failure_ready_ = false;
    bool page_received_ = false;
};
