#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

class BitmapLocalNavigation {
public:
    constexpr bool set_mapping(std::size_t first, std::size_t second, std::size_t count)
    {
        if (count == 0 || count > 10000 || first >= count || second >= count || first == second)
            return false;
        positions_ = {first, second};
        count_ = count;
        return true;
    }

    constexpr std::size_t target(std::size_t displayed, std::size_t requested,
                                 std::string_view action) const
    {
        if (displayed >= positions_.size() || count_ == 0) return SIZE_MAX;
        const auto source = positions_[displayed];
        const auto other = 1 - displayed;
        if (requested != positions_[other]) return SIZE_MAX;
        if (action == "next" && source + 1 == requested) return other;
        if (action == "previous" && requested + 1 == source) return other;
        return SIZE_MAX;
    }

    constexpr std::size_t index(std::size_t slot) const { return positions_[slot]; }
    constexpr std::size_t count() const { return count_; }

private:
    std::array<std::size_t, 2> positions_{};
    std::size_t count_ = 0;
};
