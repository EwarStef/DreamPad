#pragma once

#include "display_text.hpp"
#include "health_protocol.hpp"

#include <array>
#include <string_view>

namespace profile_menu_protocol {
inline constexpr std::size_t page_size = 8;

inline constexpr bool complete(uint32_t received, std::size_t count)
{
    return count > 0 && count <= page_size && received == ((1u << count) - 1);
}

struct Text {
    std::string_view transfer;
    std::array<char, 65> name{};
    uint32_t enabled = 0;
};
struct List {
    std::string_view transfer, revision;
    uint32_t offset = 0, count = 0, total = 0;
};
struct Item {
    std::string_view transfer, revision;
    uint32_t index = 0;
    std::array<char, 65> name{};
};
inline constexpr bool token(std::string_view text)
{
    if (text.size() != 32) return false;
    for (char c : text) if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    return true;
}
inline constexpr bool name(std::string_view hex, std::array<char, 65>& out)
{
    if (hex.empty() || hex.size() > 128 || hex.size() % 2) return false;
    const auto digit = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    };
    for (std::size_t i = 0; i < hex.size(); i += 2) {
        const auto high = digit(hex[i]), low = digit(hex[i + 1]);
        if (high < 0 || low < 0) return false;
        out[i / 2] = static_cast<char>(high * 16 + low);
    }
    return dreampad::valid_display_text(std::string_view(out.data(), hex.size() / 2));
}
inline constexpr bool meta(std::string_view line, std::string_view nonce, Text& out)
{
    std::array<std::string_view, 6> f{};
    Text value{};
    if (!health_protocol::split(line, f) || f[0] != "DREAMPAD/1" || f[1] != "PROFILE_META" ||
        f[2] != nonce || !token(f[3]) || !health_protocol::decimal(f[4], value.enabled) ||
        value.enabled > 1 || !name(f[5], value.name)) return false;
    value.transfer = f[3]; out = value; return true;
}
inline constexpr bool list(std::string_view line, std::string_view nonce, List& out,
                           std::string_view command = "PROFILE_LIST")
{
    std::array<std::string_view, 8> f{};
    List value{};
    if (!health_protocol::split(line, f) || f[0] != "DREAMPAD/1" || f[1] != command ||
        f[2] != nonce || !token(f[3]) || !token(f[4]) ||
        !health_protocol::decimal(f[5], value.offset) || !health_protocol::decimal(f[6], value.count) ||
        !health_protocol::decimal(f[7], value.total) || !value.total || value.offset >= value.total ||
        value.count == 0 || value.count > page_size || value.count > value.total - value.offset) return false;
    value.transfer = f[3]; value.revision = f[4]; out = value; return true;
}
inline constexpr bool item(std::string_view line, std::string_view nonce, Item& out,
                           std::string_view command = "PROFILE_ITEM")
{
    std::array<std::string_view, 7> f{};
    Item value{};
    if (!health_protocol::split(line, f) || f[0] != "DREAMPAD/1" || f[1] != command ||
        f[2] != nonce || !token(f[3]) || !token(f[4]) ||
        !health_protocol::decimal(f[5], value.index) || !name(f[6], value.name)) return false;
    value.transfer = f[3]; value.revision = f[4]; out = value; return true;
}
}
