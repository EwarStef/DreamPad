#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

class BounceFrameSource {
public:
    static constexpr std::size_t reader_capacity = 4;

    struct Sources {
        const uint8_t* active;
        const uint8_t* requested;
        std::array<const uint8_t*, reader_capacity> reading;
        bool tracking_failed;
    };

    struct Read {
        const uint8_t* pixels;
        const uint8_t* source;
        uint64_t generation;
        std::size_t slot;
    };

    constexpr void initialize(const uint8_t* source)
    {
        active_ = source;
        requested_ = source;
        readers_ = {};
        generation_ = 0;
        tracking_failed_ = false;
    }

    constexpr void request(const uint8_t* source)
    {
        requested_ = source;
    }

    // Call all methods under the same lock, including the snapshot and cache reservation.
    __attribute__((always_inline)) constexpr Sources sources() const
    {
        Sources result{active_, requested_, {}, tracking_failed_};
        for (std::size_t i = 0; i < readers_.size(); ++i) result.reading[i] = readers_[i].source;
        return result;
    }

    constexpr const uint8_t* segment(std::size_t pixel_offset)
    {
        if (pixel_offset == 0) active_ = requested_;
        return active_ + pixel_offset * 2;
    }

    constexpr Read acquire(std::size_t pixel_offset)
    {
        const auto* pixels = segment(pixel_offset);
        for (std::size_t i = 0; i < readers_.size(); ++i) {
            if (!readers_[i].source) {
                if (++generation_ == 0) break;
                readers_[i] = {active_, generation_};
                return {pixels, active_, generation_, i};
            }
        }
        tracking_failed_ = true;
        return {pixels, active_, 0, reader_capacity};
    }

    __attribute__((always_inline)) constexpr void release(Read read)
    {
        if (read.slot == reader_capacity && read.generation == 0) return;
        if (read.slot < reader_capacity && readers_[read.slot].source == read.source &&
            readers_[read.slot].generation == read.generation && read.generation != 0) {
            readers_[read.slot] = {};
            return;
        }
        tracking_failed_ = true;
    }

private:
    struct Reader {
        const uint8_t* source = nullptr;
        uint64_t generation = 0;
    };

    const uint8_t* requested_ = nullptr;
    const uint8_t* active_ = nullptr;
    std::array<Reader, reader_capacity> readers_{};
    uint64_t generation_ = 0;
    bool tracking_failed_ = false;
};
