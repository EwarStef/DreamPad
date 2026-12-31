#pragma once

#include "health_protocol.hpp"
#include "profile_menu_protocol.hpp"

#include <array>
#include <string_view>

namespace footer_revision_mode {
class Negotiation {
public:
    constexpr void reset() { enabled_ = false; }

    constexpr bool negotiate(std::string_view line, std::string_view nonce)
    {
        std::array<std::string_view, 4> fields{};
        if (!profile_menu_protocol::token(nonce) || !health_protocol::split(line, fields) ||
            fields[0] != "DREAMPAD/1" || fields[1] != "FOOTER_MODE" ||
            fields[2] != nonce || fields[3] != "2") return false;
        enabled_ = true;
        return true;
    }

    constexpr bool enabled() const { return enabled_; }

private:
    bool enabled_ = false;
};
}
