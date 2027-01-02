#pragma once

#include <array>
#include <atomic>
#include <cinttypes>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <limits>
#include <span>

namespace bounce_stage {

enum class Phase : uint32_t { other, refresh, render, flush, sd_read, sd_write, bitmap, mixed, count };
inline constexpr std::array phase_names{"other", "refresh", "render", "flush", "sd_read",
                                        "sd_write", "bitmap", "mixed"};
inline constexpr uint32_t phase_mask = 7;
inline std::atomic<uint32_t> activity{0};

inline Phase current_phase()
{
    return static_cast<Phase>(activity.load(std::memory_order_relaxed) & phase_mask);
}

// Only the main/LVGL task writes this marker; the ISR samples it without a lock.
inline void set_phase(Phase phase)
{
    const auto previous = activity.load(std::memory_order_relaxed);
    activity.store(((previous + phase_mask + 1) & ~phase_mask) | static_cast<uint32_t>(phase),
                   std::memory_order_relaxed);
}

class Scope {
public:
    explicit Scope(Phase phase) : previous_(current_phase()) { set_phase(phase); }
    ~Scope() { set_phase(previous_); }
    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;

private:
    Phase previous_;
};

struct Stats {
    uint64_t sum = 0;
    uint32_t min = std::numeric_limits<uint32_t>::max();
    uint32_t max = 0;

    __attribute__((always_inline)) constexpr void record(uint32_t value)
    {
        sum += value;
        if (value < min) min = value;
        if (value > max) max = value;
    }
};

struct Sample {
    int64_t start_us = -1;
    std::array<uint32_t, 4> cycles{}; // lock 1 entry, memcpy, lock 2 entry, callback prefix
    int pixel_offset = 0;
    int bytes = 0;
    uint32_t phase_before = 0;
    uint32_t phase_after = 0;

    constexpr Phase phase() const
    {
        return phase_before == phase_after ? static_cast<Phase>(phase_before & phase_mask) : Phase::mixed;
    }
};

struct PhaseStats {
    Stats copy{};
    uint32_t calls = 0;
};

struct Window {
    static constexpr std::size_t record_count = 1 + 4 + phase_names.size() + 3;
    uint32_t calls = 0;
    bool overflow = false;
    std::array<Stats, 4> stages{};
    std::array<PhaseStats, phase_names.size()> phases{};
    std::array<Sample, 3> worst{};
    uint32_t vsyncs = 0;
    uint32_t completes = 0;
    uint32_t intervals = 0;
    uint32_t min_fills = std::numeric_limits<uint32_t>::max();
    uint32_t max_fills = 0;
    uint32_t core_mask = 0;
    uint32_t entry_level_mask = 0;
    uint32_t task_calls = 0;
    uint32_t ownership_checks = 0;
    uint32_t ownership_conflicts = 0;
    int64_t last_conflict_us = -1;
    uint32_t last_conflict_flags = 0;

    __attribute__((always_inline)) constexpr void increment(uint32_t& value)
    {
        if (value == std::numeric_limits<uint32_t>::max()) overflow = true;
        else ++value;
    }

    __attribute__((always_inline)) constexpr void record(const Sample& sample, unsigned core,
                                                         unsigned entry_level, bool in_isr)
    {
        if (calls == std::numeric_limits<uint32_t>::max()) {
            overflow = true;
            return;
        }
        ++calls;
        for (std::size_t i = 0; i < stages.size(); ++i) stages[i].record(sample.cycles[i]);
        auto& phase = phases[static_cast<std::size_t>(sample.phase())];
        ++phase.calls;
        phase.copy.record(sample.cycles[1]);
        if (calls == 1 || sample.cycles[3] > worst[0].cycles[3]) worst[0] = sample;
        if (calls == 1 || sample.cycles[1] > worst[1].cycles[1]) worst[1] = sample;
        if (calls == 1 || static_cast<uint64_t>(sample.cycles[0]) + sample.cycles[2] >
                          static_cast<uint64_t>(worst[2].cycles[0]) + worst[2].cycles[2]) worst[2] = sample;
        core_mask |= 1U << core;
        entry_level_mask |= 1U << entry_level;
        if (!in_isr) increment(task_calls);
    }

    constexpr void vsync(uint32_t fills, bool complete_interval)
    {
        increment(vsyncs);
        if (!complete_interval) return;
        increment(intervals);
        if (fills < min_fills) min_fills = fills;
        if (fills > max_fills) max_fills = fills;
    }

    constexpr void ownership(int64_t at, uint32_t flags)
    {
        increment(ownership_checks);
        if (!flags) return;
        increment(ownership_conflicts);
        last_conflict_us = at;
        last_conflict_flags = flags;
    }

    constexpr Window take()
    {
        const auto result = *this;
        *this = {};
        return result;
    }
};

inline bool format(const Window& window, unsigned index, int cpu_mhz,
                   std::span<uint8_t> output, std::size_t& length)
{
    int written = -1;
    auto* text = reinterpret_cast<char*>(output.data());
    if (index == 0) {
        written = std::snprintf(text, output.size(),
            "PAGE_DIAG bounce_signals calls=%" PRIu32 " overflow=%u vsyncs=%" PRIu32
            " completes=%" PRIu32 " intervals=%" PRIu32 " min_fills=%" PRIu32
            " max_fills=%" PRIu32 " core_mask=%" PRIu32 " entry_level_mask=%" PRIu32
            " task_calls=%" PRIu32 " ownership_checks=%" PRIu32 " ownership_conflicts=%" PRIu32
            " last_conflict_us=%" PRId64 " last_conflict_flags=%" PRIu32,
            window.calls, window.overflow ? 1U : 0U, window.vsyncs, window.completes,
            window.intervals, window.intervals ? window.min_fills : 0, window.max_fills,
            window.core_mask, window.entry_level_mask, window.task_calls,
            window.ownership_checks, window.ownership_conflicts, window.last_conflict_us,
            window.last_conflict_flags);
    } else if (index < 5 + phase_names.size()) {
        const bool stage = index < 5;
        const unsigned item = stage ? index - 1 : index - 5;
        constexpr std::array stage_names{"lock1", "copy", "lock2", "fill"};
        const auto& stats = stage ? window.stages[item] : window.phases[item].copy;
        const auto calls = stage ? window.calls : window.phases[item].calls;
        written = std::snprintf(text, output.size(),
            "PAGE_DIAG bounce_%s name=%s calls=%" PRIu32 " min_cycles=%" PRIu32
            " sum_cycles=%" PRIu64 " max_cycles=%" PRIu32 " cpu_mhz=%d",
            stage ? "stage" : "phase", stage ? stage_names[item] : phase_names[item],
            calls, calls ? stats.min : 0, stats.sum, stats.max, cpu_mhz);
    } else if (index < Window::record_count) {
        const unsigned item = index - 5 - phase_names.size();
        constexpr std::array names{"fill", "copy", "locks"};
        const auto& sample = window.worst[item];
        written = std::snprintf(text, output.size(),
            "PAGE_DIAG bounce_worst name=%s calls=%" PRIu32 " start_us=%" PRId64
            " pixel_offset=%d bytes=%d phase=%s stamp_before=%" PRIu32 " stamp_after=%" PRIu32
            " lock1_cycles=%" PRIu32 " copy_cycles=%" PRIu32 " lock2_cycles=%" PRIu32
            " fill_cycles=%" PRIu32 " cpu_mhz=%d",
            names[item], window.calls, sample.start_us, sample.pixel_offset, sample.bytes,
            phase_names[static_cast<std::size_t>(sample.phase())], sample.phase_before,
            sample.phase_after, sample.cycles[0], sample.cycles[1], sample.cycles[2],
            sample.cycles[3], cpu_mhz);
    }
    if (written <= 0 || static_cast<std::size_t>(written) >= output.size()) return false;
    length = static_cast<std::size_t>(written);
    return true;
}

}
