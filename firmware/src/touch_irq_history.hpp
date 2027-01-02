#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace touch_irq_diagnostic {

struct Event {
    uint32_t sequence = 0;
    uint32_t time_us32 = 0;
};

template <std::size_t Capacity>
class History {
    static_assert(Capacity > 0);

public:
    constexpr void push(uint32_t time_us32)
    {
        events_[next_] = {++sequence_, time_us32};
        next_ = (next_ + 1) % Capacity;
        if (count_ < Capacity) ++count_;
        else ++overwritten_;
    }

    constexpr std::size_t count() const { return count_; }
    constexpr uint32_t sequence() const { return sequence_; }
    constexpr uint32_t overwritten() const { return overwritten_; }
    constexpr Event at(std::size_t index) const
    {
        return events_[(next_ + Capacity - count_ + index) % Capacity];
    }

private:
    std::array<Event, Capacity> events_{};
    std::size_t next_ = 0;
    std::size_t count_ = 0;
    uint32_t overwritten_ = 0;
    uint32_t sequence_ = 0;
};

}
