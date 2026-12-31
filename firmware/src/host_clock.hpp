#pragma once

#include <cstdint>
#include <string_view>

class HostClock {
public:
    constexpr bool sync(std::string_view line, std::string_view nonce, uint32_t now)
    {
        constexpr std::string_view prefix = "DREAMPAD/1 TIME ";
        if (line.size() != prefix.size() + nonce.size() + 9 ||
            line.substr(0, prefix.size()) != prefix ||
            line.substr(prefix.size(), nonce.size()) != nonce ||
            line[prefix.size() + nonce.size()] != ' ') return false;
        const auto text = line.substr(prefix.size() + nonce.size() + 1);
        if (text[2] != ':' || text[5] != ':') return false;
        const auto number = [&](std::size_t offset) constexpr -> int {
            if (text[offset] < '0' || text[offset] > '9' ||
                text[offset + 1] < '0' || text[offset + 1] > '9') return -1;
            return (text[offset] - '0') * 10 + text[offset + 1] - '0';
        };
        const int hours = number(0), minutes = number(3), seconds = number(6);
        if (hours < 0 || hours > 23 || minutes < 0 || minutes > 59 || seconds < 0 || seconds > 59) return false;
        seconds_ = static_cast<uint32_t>(hours * 3600 + minutes * 60 + seconds);
        tick_ = now;
        valid_ = true;
        return true;
    }

    constexpr bool valid() const { return valid_; }
    constexpr uint32_t seconds(uint32_t now) const { return (seconds_ + (now - tick_) / 1000) % 86400; }
    constexpr void clear() { valid_ = false; }

private:
    uint32_t seconds_ = 0;
    uint32_t tick_ = 0;
    bool valid_ = false;
};
