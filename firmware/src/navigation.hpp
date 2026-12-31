#pragma once

#include <cstddef>

template <std::size_t PageCount>
class Navigation {
    static_assert(PageCount > 0);

public:
    [[nodiscard]] constexpr std::size_t current() const { return current_; }

    constexpr bool next()
    {
        if (current_ + 1 >= PageCount) {
            return false;
        }
        ++current_;
        return true;
    }

    constexpr bool previous()
    {
        if (current_ == 0) {
            return false;
        }
        --current_;
        return true;
    }

private:
    std::size_t current_ = 0;
};
