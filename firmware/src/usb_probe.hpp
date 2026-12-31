#pragma once

#include <array>
#include <cstddef>
#include <string_view>

class UsbProbe {
public:
    static constexpr std::string_view prefix = "DREAMPAD/1 PING ";
    static constexpr std::size_t token_size = 32;

    // Returns a token only after a complete, bounded request line.
    constexpr std::string_view consume(char ch)
    {
        if (ch == '\n') {
            const auto length = size_;
            const bool valid = !overflow_ && length == prefix.size() + token_size &&
                std::string_view(buffer_.data(), prefix.size()) == prefix && valid_token();
            size_ = 0;
            overflow_ = false;
            return valid ? std::string_view(buffer_.data() + prefix.size(), token_size) : std::string_view{};
        }
        if (size_ == buffer_.size()) {
            overflow_ = true;
        } else if (!overflow_) {
            buffer_[size_++] = ch;
        }
        return {};
    }

private:
    constexpr bool valid_token() const
    {
        for (std::size_t i = prefix.size(); i < prefix.size() + token_size; ++i) {
            const char ch = buffer_[i];
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
                return false;
            }
        }
        return true;
    }

    std::array<char, 64> buffer_{};
    std::size_t size_ = 0;
    bool overflow_ = false;
};
