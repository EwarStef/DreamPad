#pragma once

#include "profile_page_protocol.hpp"
#include "usb_probe.hpp"

#include <array>
#include <cstddef>
#include <string_view>

class ProfileTouch {
public:
    constexpr void press(std::string_view transfer_id, std::size_t slot, bool occupied)
    {
        armed_ = occupied && transfer_id.size() == transfer_.size() && slot < ProfilePageProtocol::page_slots;
        if (armed_) {
            for (std::size_t i = 0; i < transfer_.size(); ++i) {
                transfer_[i] = transfer_id[i];
            }
            slot_ = slot;
        }
    }

    constexpr void cancel() { armed_ = false; }

    constexpr bool release(std::string_view transfer_id, std::size_t slot)
    {
        const bool valid = armed_ && slot == slot_ &&
            transfer_id == std::string_view(transfer_.data(), transfer_.size());
        armed_ = false;
        return valid;
    }

private:
    std::array<char, UsbProbe::token_size> transfer_{};
    std::size_t slot_ = 0;
    bool armed_ = false;
};
