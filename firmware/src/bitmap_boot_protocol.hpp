#pragma once

#include "health_protocol.hpp"
#include "page_cache.hpp"
#include "profile_menu_protocol.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace bitmap_boot_protocol {

struct Begin {
    std::size_t slot = 0;
    std::string_view key;
};

struct Show {
    std::string_view transfer;
    std::string_view key;
    std::size_t slot = 0;
    std::size_t index = 0;
    std::size_t count = 0;
};

struct LocalMap {
    std::string_view key0;
    std::string_view key1;
    std::size_t index0 = 0;
    std::size_t index1 = 0;
    std::size_t count = 0;
};

inline constexpr bool local_ack(std::string_view line, std::string_view nonce,
                                std::string_view boot_id, std::string_view transfer)
{
    std::array<std::string_view, 5> fields{};
    return profile_menu_protocol::token(nonce) && profile_menu_protocol::token(boot_id) &&
           profile_menu_protocol::token(transfer) && health_protocol::split(line, fields) &&
           fields[0] == "DREAMPAD/1" && fields[1] == "BITMAP_LOCAL_ACK" &&
           fields[2] == nonce && fields[3] == boot_id && fields[4] == transfer;
}

inline constexpr bool local_map(std::string_view line, std::string_view nonce, LocalMap& out)
{
    std::array<std::string_view, 8> fields{};
    uint32_t first = 0, second = 0, count = 0;
    if (!profile_menu_protocol::token(nonce) || !health_protocol::split(line, fields) ||
        fields[0] != "DREAMPAD/1" || fields[1] != "BITMAP_LOCAL_MAP" || fields[2] != nonce ||
        !PageCache::valid_key(fields[3]) || !health_protocol::decimal(fields[4], first) ||
        !PageCache::valid_key(fields[5]) || !health_protocol::decimal(fields[6], second) ||
        !health_protocol::decimal(fields[7], count) || count == 0 || count > 10000 ||
        first >= count || second >= count || first == second) return false;
    out = {fields[3], fields[5], first, second, count};
    return true;
}

inline constexpr bool status(std::string_view line, std::string_view nonce)
{
    std::array<std::string_view, 3> fields{};
    return profile_menu_protocol::token(nonce) && health_protocol::split(line, fields) &&
           fields[0] == "DREAMPAD/1" && fields[1] == "BITMAP_STATUS" && fields[2] == nonce;
}

inline constexpr bool begin(std::string_view line, std::string_view nonce, Begin& out)
{
    std::array<std::string_view, 5> fields{};
    uint32_t slot = 0;
    if (!profile_menu_protocol::token(nonce) || !health_protocol::split(line, fields) ||
        fields[0] != "DREAMPAD/1" || fields[1] != "BITMAP_BEGIN" || fields[2] != nonce ||
        !health_protocol::decimal(fields[3], slot) || slot >= 2 ||
        !PageCache::valid_key(fields[4])) return false;
    out = {slot, fields[4]};
    return true;
}

inline constexpr bool show(std::string_view line, std::string_view nonce, Show& out)
{
    std::array<std::string_view, 8> fields{};
    uint32_t slot = 0, index = 0, count = 0;
    if (!profile_menu_protocol::token(nonce) || !health_protocol::split(line, fields) ||
        fields[0] != "DREAMPAD/1" || fields[1] != "BITMAP_SHOW" || fields[2] != nonce ||
        !profile_menu_protocol::token(fields[3]) || !health_protocol::decimal(fields[4], slot) ||
        slot >= 2 || !PageCache::valid_key(fields[5]) ||
        !health_protocol::decimal(fields[6], index) || !health_protocol::decimal(fields[7], count) ||
        count == 0 || count > 10000 || index >= count) return false;
    out = {fields[3], fields[5], slot, index, count};
    return true;
}

}
