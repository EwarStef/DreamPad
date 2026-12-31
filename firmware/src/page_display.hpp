#pragma once

#include <string_view>

namespace page_display {
enum class Mode { name, number, both };

constexpr bool parse(std::string_view line, std::string_view nonce, Mode& result)
{
    constexpr std::string_view prefix = "DREAMPAD/1 PAGE_DISPLAY ";
    if (!line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    if (!line.starts_with(nonce) || line.size() <= nonce.size() ||
        line[nonce.size()] != ' ') return false;
    line.remove_prefix(nonce.size() + 1);
    if (line == "name") result = Mode::name;
    else if (line == "number") result = Mode::number;
    else if (line == "both") result = Mode::both;
    else return false;
    return true;
}
}
