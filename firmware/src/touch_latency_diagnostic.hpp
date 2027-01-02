#pragma once

#include <algorithm>
#include <cstdint>

namespace touch_latency_diagnostic {

struct Measurement {
    int64_t detected = -1;
    int64_t event = -1;
    int64_t refresh = -1;
    int64_t flush = -1;
    int64_t ready = -1;
    int64_t read_duration = 0;
    int64_t sample_gap = 0;
    int64_t max_sample_gap = 0;
    int64_t max_handler = 0;
    int64_t first_flush = -1;
    int64_t flush_total = 0;
    int64_t wait_start = -1;
    int64_t wait_first = -1;
    int64_t wait_second = -1;
    uint32_t flush_count = 0;
    uint64_t flush_pixels = 0;
};

class Monitor {
public:
    constexpr void sample(int64_t now, bool pressed, int64_t read_duration)
    {
        const auto gap = previous_sample_ >= 0 ? now - previous_sample_ : 0;
        if (gap >= 0) max_sample_gap_ = std::max(max_sample_gap_, gap);
        previous_sample_ = now;
        if (pressed && !down_) {
            measurement_ = {};
            measurement_.detected = now;
            measurement_.read_duration = read_duration;
            measurement_.sample_gap = gap;
            measurement_.max_sample_gap = max_sample_gap_;
            measurement_.max_handler = max_handler_;
            max_sample_gap_ = 0;
            max_handler_ = 0;
            active_ = true;
        }
        down_ = pressed;
    }

    constexpr void handler(int64_t elapsed)
    {
        if (elapsed >= 0) max_handler_ = std::max(max_handler_, elapsed);
    }

    constexpr void press_event(int64_t now)
    {
        if (active_ && measurement_.event < 0 && now >= measurement_.detected)
            measurement_.event = now;
    }

    constexpr void refresh_start(int64_t now)
    {
        if (active_ && measurement_.event >= 0 && measurement_.refresh < 0 && now >= measurement_.event)
            measurement_.refresh = now;
    }

    constexpr void flush_start(int64_t now, uint32_t width, uint32_t height)
    {
        if (!active_ || measurement_.refresh < 0 || now < measurement_.refresh) return;
        if (measurement_.first_flush < 0) measurement_.first_flush = now;
        flush_started_ = now;
        ++measurement_.flush_count;
        measurement_.flush_pixels += static_cast<uint64_t>(width) * height;
    }

    constexpr void wait_start(int64_t now)
    {
        if (active_ && flush_started_ >= 0 && now >= flush_started_) measurement_.wait_start = now;
    }

    constexpr void wait_complete(int64_t now, bool second)
    {
        if (!active_ || measurement_.wait_start < 0 || now < measurement_.wait_start) return;
        if (second) measurement_.wait_second = now;
        else measurement_.wait_first = now;
    }

    constexpr void flush_complete(int64_t now, bool last)
    {
        if (!active_ || flush_started_ < 0 || now < flush_started_) return;
        measurement_.flush_total += now - flush_started_;
        flush_started_ = -1;
        if (last) measurement_.flush = now;
    }

    constexpr bool refresh_ready(int64_t now)
    {
        if (!active_ || measurement_.flush < 0 || now < measurement_.flush) return false;
        measurement_.ready = now;
        active_ = false;
        return true;
    }

    constexpr bool expire(int64_t now)
    {
        if (!active_ || now < measurement_.detected || now - measurement_.detected < 2000000) return false;
        active_ = false;
        return true;
    }

    constexpr const Measurement& measurement() const { return measurement_; }
    constexpr bool active() const { return active_; }
    constexpr bool down() const { return down_; }

private:
    Measurement measurement_{};
    int64_t previous_sample_ = -1;
    int64_t max_sample_gap_ = 0;
    int64_t max_handler_ = 0;
    int64_t flush_started_ = -1;
    bool down_ = false;
    bool active_ = false;
};

}
