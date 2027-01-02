#pragma once

#include <array>
#include <cstdint>
#include <string_view>

namespace page_frame_marker {
struct Pending {
    std::array<char, 33> transfer{};
    unsigned page = 0;
    int64_t commit_us = -1;
    bool active = false;
    bool collecting_invalidations = false;
    bool invalidated = false;

    constexpr bool begin(std::string_view id, unsigned page_index, int64_t now)
    {
        *this = {};
        if (id.size() != transfer.size() - 1) return false;
        for (std::size_t i = 0; i < id.size(); ++i) transfer[i] = id[i];
        page = page_index;
        commit_us = now;
        active = true;
        collecting_invalidations = true;
        return true;
    }

    constexpr void invalidate()
    {
        if (active && collecting_invalidations) invalidated = true;
    }

    constexpr bool setup_complete()
    {
        collecting_invalidations = false;
        return active && invalidated;
    }

    constexpr void clear() { *this = {}; }
};
}
