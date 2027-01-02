#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>

class MemoryTrace {
public:
    static constexpr std::size_t startup_capacity = 4;
    static constexpr std::size_t activity_capacity = 16;

    struct Region {
        std::size_t total = 0;
        std::size_t free = 0;
        std::size_t minimum_free = 0;
        std::size_t largest_free = 0;
    };

    struct LvglRegion {
        bool measured = false;
        std::size_t total = 0;
        std::size_t free = 0;
        std::size_t largest_free = 0;
        std::size_t maximum_used = 0;
        unsigned fragmentation_percent = 0;
    };

    struct Sample {
        const char* stage = nullptr;
        uint64_t time_us = 0;
        Region psram{};
        Region internal{};
        LvglRegion lvgl{};
    };

    constexpr void startup(std::size_t index, Sample sample)
    {
        if (index < startup_capacity) startup_[index] = sample;
    }

    constexpr void activity(Sample sample)
    {
        activity_[next_] = sample;
        next_ = (next_ + 1) % activity_capacity;
        if (count_ < activity_capacity) ++count_;
        else if (overwritten_ < std::numeric_limits<uint32_t>::max()) ++overwritten_;
    }

    constexpr const Sample& startup_at(std::size_t index) const { return startup_[index]; }
    constexpr void set_icon_cache_blocks(std::size_t count) { icon_cache_blocks_ = count; }
    constexpr std::size_t icon_cache_blocks() const { return icon_cache_blocks_; }
    constexpr std::size_t activity_count() const { return count_; }
    constexpr uint32_t overwritten() const { return overwritten_; }
    constexpr const Sample& activity_at(std::size_t index) const
    {
        return activity_[(next_ + activity_capacity - count_ + index) % activity_capacity];
    }

private:
    std::array<Sample, startup_capacity> startup_{};
    std::array<Sample, activity_capacity> activity_{};
    std::size_t next_ = 0;
    std::size_t count_ = 0;
    std::size_t icon_cache_blocks_ = 0;
    uint32_t overwritten_ = 0;
};
