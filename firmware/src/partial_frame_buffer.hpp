#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <span>

template<int Width, int Height>
class PartialFrameBuffer {
public:
    struct Area { int x1, y1, x2, y2; };
    static_assert(Width > 0 && Height > 0);
    static constexpr std::size_t row_bytes = static_cast<std::size_t>(Width) * 2;
    static constexpr std::size_t frame_bytes = row_bytes * Height;

    bool write(std::span<uint8_t> frame, Area area, std::span<const uint8_t> pixels,
               std::size_t stride)
    {
        if (frame.size() < frame_bytes || area.x1 < 0 || area.y1 < 0 ||
            area.x2 < area.x1 || area.y2 < area.y1 || area.x2 >= Width || area.y2 >= Height)
            return false;
        const auto bytes = static_cast<std::size_t>(area.x2 - area.x1 + 1) * 2;
        const auto rows = static_cast<std::size_t>(area.y2 - area.y1 + 1);
        if (stride < bytes || pixels.size() < bytes || (rows - 1) > (pixels.size() - bytes) / stride)
            return false;
        for (std::size_t row = 0; row < rows; ++row) {
            const auto offset = (static_cast<std::size_t>(area.y1) + row) * row_bytes +
                                static_cast<std::size_t>(area.x1) * 2;
            std::memcpy(frame.data() + offset, pixels.data() + row * stride, bytes);
        }
        if (dirty_) {
            area_.x1 = std::min(area_.x1, area.x1);
            area_.y1 = std::min(area_.y1, area.y1);
            area_.x2 = std::max(area_.x2, area.x2);
            area_.y2 = std::max(area_.y2, area.y2);
        } else {
            area_ = area;
            dirty_ = true;
        }
        return true;
    }

    // The caller must first retire all LCD readers of the destination frame.
    bool synchronize(std::span<uint8_t> back, std::span<const uint8_t> front)
    {
        if (back.size() < frame_bytes || front.size() < frame_bytes || back.data() == front.data())
            return false;
        if (!dirty_) return true;
        const auto bytes = static_cast<std::size_t>(area_.x2 - area_.x1 + 1) * 2;
        if (bytes == row_bytes) {
            const auto offset = static_cast<std::size_t>(area_.y1) * row_bytes;
            std::memcpy(back.data() + offset, front.data() + offset,
                        static_cast<std::size_t>(area_.y2 - area_.y1 + 1) * row_bytes);
        } else {
            for (int y = area_.y1; y <= area_.y2; ++y) {
                const auto offset = static_cast<std::size_t>(y) * row_bytes +
                                    static_cast<std::size_t>(area_.x1) * 2;
                std::memcpy(back.data() + offset, front.data() + offset, bytes);
            }
        }
        reset();
        return true;
    }

    void reset() { dirty_ = false; }

private:
    Area area_{};
    bool dirty_ = false;
};
