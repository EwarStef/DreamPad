#pragma once

#include "profile_menu_protocol.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <string_view>

namespace footer_press_guard {

struct Press {
    std::array<char, 33> page{};
    std::array<char, 33> footer{};
    std::size_t slot = 0;
};

class Guard {
public:
    constexpr bool press(std::string_view page, std::string_view footer, std::size_t slot)
    {
        cancel();
        if (!profile_menu_protocol::token(page) || !profile_menu_protocol::token(footer) || slot >= 2) return false;
        std::copy(page.begin(), page.end(), press_.page.begin());
        std::copy(footer.begin(), footer.end(), press_.footer.begin());
        press_.slot = slot;
        active_ = true;
        return true;
    }

    constexpr bool release(std::string_view page, std::string_view footer, std::size_t slot, Press& result)
    {
        const bool valid = active_ && page == press_.page.data() &&
                           footer == press_.footer.data() && slot == press_.slot;
        if (valid) result = press_;
        cancel();
        return valid;
    }

    constexpr void cancel()
    {
        active_ = false;
        press_ = {};
    }

private:
    Press press_{};
    bool active_ = false;
};
}
