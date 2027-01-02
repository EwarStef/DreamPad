#pragma once

#include <cinttypes>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <span>

namespace bounce_timing {

struct Window {
    int64_t first_us = -1;
    int64_t last_us = -1;
    uint64_t max_gap_us = 0;
    uint32_t max_cycles = 0;
    uint32_t calls = 0;
    uint32_t out_of_order = 0;
    bool overflow = false;

    __attribute__((always_inline)) constexpr void record(int64_t start_us, uint32_t cycles)
    {
        if (calls == std::numeric_limits<uint32_t>::max()) {
            overflow = true;
        } else {
            ++calls;
        }
        if (cycles > max_cycles) max_cycles = cycles;
        if (first_us < 0) first_us = start_us;
        if (last_us >= 0) {
            if (start_us >= last_us) {
                const auto gap = static_cast<uint64_t>(start_us - last_us);
                if (gap > max_gap_us) max_gap_us = gap;
            } else if (out_of_order != std::numeric_limits<uint32_t>::max()) {
                ++out_of_order;
            } else {
                overflow = true;
            }
        }
        last_us = start_us;
    }

    constexpr Window take()
    {
        const auto result = *this;
        *this = {};
        return result;
    }
};

inline bool format(const Window& window, int lines, int cpu_mhz,
                   std::span<uint8_t> output, std::size_t& length)
{
    const int written = std::snprintf(
        reinterpret_cast<char*>(output.data()), output.size(),
        "PAGE_DIAG bounce_window lines=%d calls=%" PRIu32 " first_us=%" PRId64
        " last_us=%" PRId64 " max_fill_cycles=%" PRIu32 " cpu_mhz=%d max_gap_us=%" PRIu64
        " out_of_order=%" PRIu32 " overflow=%u",
        lines, window.calls, window.first_us, window.last_us, window.max_cycles, cpu_mhz,
        window.max_gap_us, window.out_of_order, window.overflow ? 1U : 0U);
    if (written <= 0 || static_cast<std::size_t>(written) >= output.size()) return false;
    length = static_cast<std::size_t>(written);
    return true;
}

}
