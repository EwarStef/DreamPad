#pragma once

#include "bounce_frame_source.hpp"

#include <cinttypes>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <span>

namespace bounce_prefetch {

enum class Outcome { ready, boundary, invalid };

struct Plan {
    Outcome outcome = Outcome::invalid;
    uintptr_t address = 0;
    std::size_t bytes = 0;
};

__attribute__((always_inline)) constexpr Plan next_range(
    uintptr_t base, std::size_t frame_bytes, std::size_t pixel_offset,
    std::size_t bytes, std::size_t line_bytes, std::size_t cache_bytes)
{
    if (!base || !line_bytes || (line_bytes & (line_bytes - 1)) || !bytes || bytes % 2 ||
        pixel_offset >= frame_bytes / 2 || frame_bytes % 2 ||
        bytes > frame_bytes - pixel_offset * 2 || bytes > cache_bytes ||
        frame_bytes > std::numeric_limits<uintptr_t>::max() - base) return {};
    const auto next = pixel_offset * 2 + bytes;
    if (next == frame_bytes) return {Outcome::boundary};
    const auto remaining = frame_bytes - next;
    const auto size = bytes < remaining ? bytes : remaining;
    const auto begin = base + next;
    const auto end = begin + size;
    const auto trim = (line_bytes - (begin & (line_bytes - 1))) & (line_bytes - 1);
    if (trim >= size) return {};
    const auto aligned_begin = begin + trim;
    const auto aligned_end = end & ~static_cast<uintptr_t>(line_bytes - 1);
    if (aligned_end <= aligned_begin) return {};
    return {Outcome::ready, aligned_begin, aligned_end - aligned_begin};
}

struct Stats {
    uint32_t started = 0;
    uint32_t completed = 0;
    uint32_t busy = 0;
    uint32_t external_busy = 0;
    uint32_t boundary = 0;
    uint32_t invalid = 0;
    uint32_t stale_source = 0;
    uint32_t deferred_completes = 0;
    uint32_t service_calls = 0;
    uint32_t min_service_cycles = std::numeric_limits<uint32_t>::max();
    uint32_t max_service_cycles = 0;
    uint64_t sum_service_cycles = 0;
    bool overflow = false;
    bool pending_start = false;
    bool pending_end = false;

    __attribute__((always_inline)) constexpr void increment(uint32_t& value)
    {
        if (value == std::numeric_limits<uint32_t>::max()) overflow = true;
        else ++value;
    }

    __attribute__((always_inline)) constexpr void service(uint32_t cycles)
    {
        if (service_calls == std::numeric_limits<uint32_t>::max()) {
            overflow = true;
            return;
        }
        ++service_calls;
        sum_service_cycles += cycles;
        if (cycles < min_service_cycles) min_service_cycles = cycles;
        if (cycles > max_service_cycles) max_service_cycles = cycles;
    }
};

template<bool measure = true> class Controller {
public:
    constexpr Controller(std::size_t frame_bytes, std::size_t line_bytes, std::size_t cache_bytes)
        : frame_bytes_(frame_bytes), line_bytes_(line_bytes), cache_bytes_(cache_bytes) {}

    // Call under the same lock as BounceFrameSource; never wait for the hardware.
    template <typename Hardware>
    __attribute__((always_inline)) void poll(BounceFrameSource& source, Hardware& hardware)
    {
        if (!pending_ || !hardware.done()) return;
        hardware.finish(autoload_);
        source.release(read_);
        pending_ = false;
        if constexpr (measure) stats_.increment(stats_.completed);
    }

    template <typename Hardware>
    __attribute__((always_inline)) void finish_copy(BounceFrameSource& source, BounceFrameSource::Read read,
                                                   std::size_t pixel_offset, std::size_t bytes,
                                                   Hardware& hardware)
    {
        const auto sources = source.sources();
        const auto plan = next_range(reinterpret_cast<uintptr_t>(read.source), frame_bytes_,
                                     pixel_offset, bytes, line_bytes_, cache_bytes_);
        if (!read.generation || read.slot >= BounceFrameSource::reader_capacity ||
            sources.tracking_failed || plan.outcome == Outcome::invalid) {
            if constexpr (measure) stats_.increment(stats_.invalid);
        } else if (plan.outcome == Outcome::boundary) {
            if constexpr (measure) stats_.increment(stats_.boundary);
        } else if (read.source != sources.active) {
            if constexpr (measure) stats_.increment(stats_.stale_source);
        } else if (pending_) {
            if constexpr (measure) stats_.increment(stats_.busy);
        } else if (!hardware.done()) {
            if constexpr (measure) stats_.increment(stats_.external_busy);
        } else {
            autoload_ = hardware.start(plan.address, plan.bytes);
            read_ = read;
            pending_ = true;
            if constexpr (measure) stats_.increment(stats_.started);
            return;
        }
        source.release(read);
    }

    __attribute__((always_inline)) bool allow_completion()
    {
        if (!pending_) return true;
        if constexpr (measure) stats_.increment(stats_.deferred_completes);
        return false;
    }

    __attribute__((always_inline)) void service(uint32_t cycles) { stats_.service(cycles); }

    Stats take()
    {
        auto result = stats_;
        result.pending_end = pending_;
        stats_ = {};
        stats_.pending_start = pending_;
        return result;
    }

private:
    std::size_t frame_bytes_;
    std::size_t line_bytes_;
    std::size_t cache_bytes_;
    BounceFrameSource::Read read_{};
    uint32_t autoload_ = 0;
    bool pending_ = false;
    Stats stats_{};
};

inline bool format(const Stats& stats, int cpu_mhz, std::span<uint8_t> output, std::size_t& length)
{
    const int written = std::snprintf(reinterpret_cast<char*>(output.data()), output.size(),
        "PAGE_DIAG bounce_prefetch started=%" PRIu32 " completed=%" PRIu32 " busy=%" PRIu32
        " external_busy=%" PRIu32 " boundary=%" PRIu32 " invalid=%" PRIu32
        " stale_source=%" PRIu32 " deferred_completes=%" PRIu32
        " service_calls=%" PRIu32 " min_service_cycles=%" PRIu32
        " sum_service_cycles=%" PRIu64 " max_service_cycles=%" PRIu32 " cpu_mhz=%d"
        " pending_start=%u pending_end=%u overflow=%u",
        stats.started, stats.completed, stats.busy, stats.external_busy, stats.boundary, stats.invalid,
        stats.stale_source, stats.deferred_completes, stats.service_calls,
        stats.service_calls ? stats.min_service_cycles : 0, stats.sum_service_cycles,
        stats.max_service_cycles, cpu_mhz, stats.pending_start ? 1U : 0U,
        stats.pending_end ? 1U : 0U, stats.overflow ? 1U : 0U);
    if (written <= 0 || static_cast<std::size_t>(written) >= output.size()) return false;
    length = static_cast<std::size_t>(written);
    return true;
}

}
