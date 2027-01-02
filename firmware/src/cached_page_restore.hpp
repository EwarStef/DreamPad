#pragma once

#include "profile_page_protocol.hpp"

#include <cstddef>
#include <string_view>

template <typename FindIcon>
constexpr bool restore_cached_page_data(const ProfilePageProtocol* cached, ProfilePageProtocol& staging,
                                        std::string_view transfer, FindIcon&& find_icon)
{
    if (!cached) return false;
    staging = *cached;
    for (std::size_t slot = 0; slot < ProfilePageProtocol::page_slots; ++slot) {
        if (!staging.has_icon(slot)) continue;
        const auto* pixels = find_icon(staging, slot);
        if (!pixels) return false;
        staging.use_cached_icon(slot, pixels);
    }
    return staging.set_cached_transfer(transfer);
}
