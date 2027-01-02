#pragma once

#include "cache_pin_protocol.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <string_view>

namespace local_cache_status {

struct ArmedRoutes {
    std::array<char, 65> source_key{};
    std::array<char, 384> actions{};
    std::size_t actions_size = 0;
    std::size_t page_index = 0;
    bool used = false;

    constexpr std::string_view key() const
    {
        return used ? std::string_view(source_key.data(), 64) : std::string_view("-");
    }

    constexpr std::string_view list() const
    {
        return actions_size ? std::string_view(actions.data(), actions_size) : std::string_view("-");
    }
};

// Keeps the two most recent armed route sets: opening DreamApp can switch the
// device page, which would otherwise hide the routes the user wants to inspect.
class History {
public:
    constexpr void record(const cache_pin_protocol::Protocol& pins, std::string_view key, std::size_t page_index)
    {
        if (key.size() != 64) return;
        if (!entries_[0].used || entries_[0].key() != key) entries_[1] = entries_[0];
        auto& entry = entries_[0];
        entry = {};
        std::copy(key.begin(), key.end(), entry.source_key.begin());
        entry.page_index = page_index;
        entry.used = true;
        for (std::size_t index = 0; index < pins.route_count(); ++index) {
            const auto action = pins.route_action(index);
            if (entry.actions_size + action.size() + 1 >= entry.actions.size()) break;
            if (entry.actions_size) entry.actions[entry.actions_size++] = ',';
            std::copy(action.begin(), action.end(), entry.actions.begin() + entry.actions_size);
            entry.actions_size += action.size();
        }
    }

    constexpr void clear() { entries_ = {}; }
    constexpr const ArmedRoutes& entry(std::size_t slot) const { return entries_[slot]; }

private:
    std::array<ArmedRoutes, 2> entries_{};
};

}
