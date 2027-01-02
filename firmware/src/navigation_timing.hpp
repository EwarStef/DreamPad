#pragma once

#include <cstdint>

namespace navigation_timing {
struct Trace {
    int64_t press = -1;
    int64_t release = -1;
    int64_t request = -1;
    int64_t sent = -1;
    int64_t response = -1;
    int64_t commit = -1;
    int64_t setup = -1;
    int64_t refresh = -1;
    int64_t swap = -1;
    int64_t vsync1 = -1;
    int64_t vsync2 = -1;
    bool down = false;
    bool active = false;
    const char* kind = nullptr;
    int expected_page = -1;
    int committed_page = -1;

    constexpr void touch(bool pressed, int64_t now)
    {
        if (pressed && !down) {
            *this = {};
            press = now;
            down = true;
        } else if (!pressed && down) {
            release = now;
            down = false;
        }
    }

    constexpr void begin(const char* type, int64_t now, int page = -1)
    {
        if (press < 0 || now < press || now - press > 5000000) return;
        kind = type;
        request = now;
        expected_page = page;
        active = true;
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
};
}
