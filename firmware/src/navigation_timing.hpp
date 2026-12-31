#pragma once

#include <array>
#include <cstdint>
#include <string_view>

namespace navigation_timing {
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
    bool cache_decided = false;
    bool cache_hit = false;
    bool down = false;
    bool active = false;
    const char* kind = nullptr;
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
};
}
