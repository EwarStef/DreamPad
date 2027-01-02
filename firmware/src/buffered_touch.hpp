#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>

namespace buffered_touch {
// Odd while the logical page differs from the last published frame.
inline std::atomic<uint32_t> view{0};
inline void changing_view() { view.fetch_or(1); }
inline void frame_presented() { if (view.load() & 1) ++view; }

struct Sample {
    int64_t start{}, end{};
    uint32_t irq{}, seq_start{}, seq_end{}, view_id{};
    int x{}, y{}, count{};
    bool cancel{};
};

template<std::size_t N> class Buffer {
public:
    bool push(Sample s) {
        if (s.count < 0 || used_ == N) {
            if (used_ == N) ++overflows;
            head_ = used_ = 0;
            s.cancel = true;
            suppress_ = true;
        } else if (suppress_) {
            if (s.count == 0) suppress_ = false;
            return false;
        } else if (!down_ && s.count == 0) {
            return false;
        }
        if (!down_ && s.count > 0) contact_view_ = s.view_id;
        s.view_id = contact_view_;
        down_ = !s.cancel && s.count > 0;
        entries_[(head_ + used_++) % N] = s;
        return true;
    }
    bool pop(Sample& s) {
        if (!used_) return false;
        s = entries_[head_];
        head_ = (head_ + 1) % N;
        --used_;
        return true;
    }
    bool pending() const { return used_ != 0; }
    uint32_t overflows{};
private:
    std::array<Sample, N> entries_{};
    std::size_t head_{}, used_{};
    uint32_t contact_view_{};
    bool down_{}, suppress_{};
};
}
