#pragma once

#include <array>
#include <cstdint>
#include <string_view>

namespace navigation_timing {
class BounceSwitch {
public:
    constexpr void request(const uint8_t* source, int64_t now)
    {
        source_ = source;
        requested_ = source && now >= 0 ? now : -1;
        activation_ = copied_ = vsync_ = -1;
        generation_ = 0;
    }

    constexpr void entered(const uint8_t* source, uint64_t generation, int64_t now)
    {
        if (requested_ >= 0 && activation_ < 0 && source == source_ && generation && now >= requested_) {
            activation_ = now;
            generation_ = generation;
        }
    }

    constexpr void copied_at(const uint8_t* source, uint64_t generation, int64_t now)
    {
        if (activation_ >= 0 && copied_ < 0 && source == source_ && generation >= generation_ &&
            now >= activation_) copied_ = now;
    }

    constexpr void vsync_at(int64_t now)
    {
        if (copied_ >= 0 && vsync_ < 0 && now >= copied_) vsync_ = now;
    }

    constexpr int64_t requested() const { return requested_; }
    constexpr int64_t activation() const { return activation_; }
    constexpr int64_t copied() const { return copied_; }
    constexpr int64_t vsync() const { return vsync_; }
    constexpr bool awaiting_activation() const { return requested_ >= 0 && activation_ < 0; }
    constexpr bool awaiting_copy() const { return activation_ >= 0 && copied_ < 0; }
    constexpr bool awaiting_vsync() const { return copied_ >= 0 && vsync_ < 0; }

private:
    const uint8_t* source_ = nullptr;
    uint64_t generation_ = 0;
    int64_t requested_ = -1;
    int64_t activation_ = -1;
    int64_t copied_ = -1;
    int64_t vsync_ = -1;
};

struct Trace {
    int64_t press = -1;
    int64_t irq = -1;
    int64_t release = -1;
    int64_t lvgl_pressed = -1;
    int64_t clicked = -1;
    int64_t request = -1;
    int64_t tx_start = -1;
    int64_t sent = -1;
    int64_t response = -1;
    int64_t cache_lookup_start = -1;
    int64_t cache_lookup_end = -1;
    int64_t first_page_frame = -1;
    int64_t commit = -1;
    int64_t setup = -1;
    int64_t refresh = -1;
    int64_t first_flush = -1;
    int64_t swap = -1;
    int64_t wait_start = -1;
    int64_t vsync1 = -1;
    int64_t vsync2 = -1;
    int64_t ready = -1;
    int64_t staged_prepared = -1;
    int64_t staged_presented = -1;
    int64_t local_handler_return = -1;
    int64_t local_wait_started = -1;
    int64_t local_wait_us = -1;
    int64_t bitmap_pixels_start = -1;
    int64_t bitmap_pixels_end = -1;
    int64_t bitmap_switch_start = -1;
    int64_t source_requested = -1;
    int64_t source_active = -1;
    int64_t source_copied = -1;
    int64_t source_vsync = -1;
    int64_t local_restore_start = -1;
    int64_t local_restore_end = -1;
    int64_t local_event_sent = -1;
    int64_t local_ack = -1;
    int64_t local_reject = -1;
    int64_t local_timeout = -1;
    uint32_t local_wait_count = 0;
    bool local_bitmap_requested = false;
    bool local_cache_requested = false;
    bool frame_preview_requested = false;
    bool cache_decided = false;
    bool cache_hit = false;
    bool down = false;
    bool active = false;
    const char* kind = nullptr;
    const char* path = "normal";
    std::array<char, 33> request_transfer{};
    std::array<char, 33> page_transfer{};
    int expected_page = -1;
    int committed_page = -1;

    constexpr void set_id(std::array<char, 33>& destination, std::string_view value)
    {
        const auto count = value.size() < destination.size() - 1 ? value.size() : destination.size() - 1;
        for (std::size_t i = 0; i < count; ++i) destination[i] = value[i];
        destination[count] = '\0';
    }

    constexpr void touch(bool pressed, int64_t now, int64_t irq_time = -1)
    {
        if (pressed && !down) {
            *this = {};
            press = now;
            irq = irq_time;
            down = true;
        } else if (!pressed && down) {
            release = now;
            down = false;
        }
    }

    constexpr void lvgl_pressed_at(int64_t now)
    {
        if (press >= 0 && now >= press && lvgl_pressed < 0) lvgl_pressed = now;
    }

    constexpr void clicked_at(int64_t now)
    {
        if (press >= 0 && now >= press && now - press <= 5000000 && clicked < 0) clicked = now;
    }

    constexpr void begin(const char* type, int64_t now, int page = -1)
    {
        if (press < 0 || now < press || now - press > 5000000) return;
        if (!kind) kind = type;
        request = now;
        expected_page = page;
        active = true;
    }

    constexpr void tx_started_at(int64_t now)
    {
        if (active && request >= 0 && now >= request && tx_start < 0) tx_start = now;
    }

    constexpr void sent_at(bool ok, int64_t now)
    {
        if (!active) return;
        if (ok) sent = now;
        else active = false;
    }

    constexpr void response_at(int64_t now)
    {
        if (!active || sent < 0 || response >= 0) return;
        if (now < sent || now - sent > 10000000) active = false;
        else response = now;
    }

    constexpr void cache_lookup_started_at(int64_t now)
    {
        if (active && response >= 0 && now >= response && cache_lookup_start < 0)
            cache_lookup_start = now;
    }

    constexpr void cache_decided_at(bool hit, int64_t now)
    {
        if (!active || cache_lookup_start < 0 || now < cache_lookup_start) return;
        cache_lookup_end = now;
        cache_hit = hit;
        cache_decided = true;
    }

    constexpr void first_page_frame_at(int64_t now)
    {
        if (active && response >= 0 && now >= response && first_page_frame < 0)
            first_page_frame = now;
    }

    constexpr void frame_preview_requested_at(int64_t now)
    {
        if (active && response >= 0 && now >= response) {
            path = "frame-cache";
            frame_preview_requested = true;
        }
    }

    constexpr void commit_at(int64_t now, int page)
    {
        if (!active || response < 0) return;
        if (now < response || now - response > 10000000 ||
            (expected_page >= 0 && expected_page != page)) {
            active = false;
            return;
        }
        committed_page = page;
        commit = now;
    }

    constexpr void ready_at(int64_t now)
    {
        if (active && refresh >= 0 && now >= refresh) ready = now;
    }

    constexpr void staged_presented_at(int64_t now)
    {
        if (active && commit >= 0 && now >= commit) {
            path = "staged";
            staged_presented = now;
        }
    }

    constexpr void bitmap_presented_at(int64_t now)
    {
        if (active && commit >= 0 && now >= commit) {
            path = "bitmap";
            staged_presented = now;
        }
    }

    constexpr void local_bitmap_commit_at(int64_t now, int page)
    {
        if (!active || request < 0 || now < request ||
            (expected_page >= 0 && expected_page != page)) return;
        committed_page = page;
        commit = now;
        path = "bitmap-local";
    }

    constexpr void begin_local_bitmap(int64_t now, int page)
    {
        begin("page", now, page);
        if (active && request == now) {
            local_bitmap_requested = true;
            local_wait_us = 0;
        }
    }

    constexpr void begin_local_cache(const char* type, int64_t now, int page = -1)
    {
        begin(type, now, page);
        if (active && request == now) local_cache_requested = true;
    }

    constexpr void local_restore_started_at(int64_t now)
    {
        if (active && local_cache_requested && request >= 0 && now >= request && local_restore_start < 0)
            local_restore_start = now;
    }

    constexpr void local_restore_finished_at(int64_t now)
    {
        if (active && local_cache_requested && local_restore_start >= 0 &&
            now >= local_restore_start && local_restore_end < 0) local_restore_end = now;
    }

    constexpr void local_cache_commit_at(int64_t now, int page)
    {
        if (!active || !local_cache_requested || local_restore_end < 0 || now < local_restore_end ||
            (expected_page >= 0 && expected_page != page)) return;
        committed_page = page;
        commit = now;
        path = "cache-local";
    }

    constexpr void local_event_sent_at(bool ok, int64_t now)
    {
        if (ok && active && local_cache_requested && commit >= 0 && now >= commit && local_event_sent < 0)
            local_event_sent = now;
    }

    constexpr void local_acknowledged_at(int64_t now)
    {
        if (active && local_cache_requested && commit >= 0 && now >= commit && local_ack < 0)
            local_ack = now;
    }

    constexpr void local_rejected_at(int64_t now)
    {
        if (active && local_cache_requested && commit >= 0 && now >= commit && local_reject < 0)
            local_reject = now;
    }

    constexpr void local_timed_out_at(int64_t now)
    {
        if (active && local_cache_requested && commit >= 0 && now >= commit && local_timeout < 0)
            local_timeout = now;
    }

    constexpr void cancel_local_cache()
    {
        if (!local_cache_requested || commit >= 0) return;
        active = false;
        local_cache_requested = false;
        local_restore_start = local_restore_end = -1;
    }

    constexpr void local_wait_started_at(int64_t now)
    {
        if (active && local_bitmap_requested && local_handler_return < 0 && commit < 0 &&
            request >= 0 && now >= request && local_wait_started < 0)
            local_wait_started = now;
    }

    constexpr void local_wait_finished_at(int64_t now)
    {
        if (active && local_wait_started >= 0 && now >= local_wait_started) {
            local_wait_us += now - local_wait_started;
            ++local_wait_count;
            local_wait_started = -1;
        }
    }

    constexpr void local_handler_returned_at(int64_t now)
    {
        if (active && local_bitmap_requested && request >= 0 && now >= request &&
            local_handler_return < 0)
            local_handler_return = now;
    }

    constexpr void local_bitmap_presented_at(int64_t now)
    {
        if (active && commit >= 0 && now >= commit) staged_presented = now;
    }
};
}
