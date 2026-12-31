#pragma once

#include <cstdint>

class HostConnection {
public:
    constexpr void start(uint32_t now) { activity_ = now; usb_missing_ = false; }
    constexpr void received(uint32_t now) { activity_ = now; }
    constexpr bool expired(uint32_t now, bool usb_connected)
    {
        if (usb_connected) {
            usb_missing_ = false;
        } else if (!usb_missing_) {
            usb_missing_ = true;
            missing_since_ = now;
        }
        return now - activity_ >= 15000 || (usb_missing_ && now - missing_since_ >= 1000);
    }

private:
    uint32_t activity_ = 0;
    uint32_t missing_since_ = 0;
    bool usb_missing_ = false;
};
