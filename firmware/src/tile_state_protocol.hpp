#pragma once

#include "health_protocol.hpp"
#include "profile_menu_protocol.hpp"
#include "profile_page_protocol.hpp"

#include <array>
#include <string_view>

namespace tile_state_protocol {
struct State {
    std::string_view transfer, value;
    uint32_t slot = 0;
};

inline constexpr bool parse(std::string_view line, std::string_view nonce, State& out)
{
    std::array<std::string_view, 6> f{};
    State value{};
    if (!health_protocol::split(line, f) || f[0] != "DREAMPAD/1" || f[1] != "TILE_STATE" ||
        f[2] != nonce || !profile_menu_protocol::token(f[3]) ||
        !health_protocol::decimal(f[4], value.slot) || value.slot >= ProfilePageProtocol::page_slots ||
        (f[5] != "NONE" && f[5] != "EMPTY" && f[5] != "READY" && f[5] != "BUSY" &&
         f[5] != "ERROR" && f[5] != "CONFIRM")) return false;
    value.transfer = f[3];
    value.value = f[5];
    out = value;
    return true;
}
}
