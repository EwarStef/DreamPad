#pragma once

#include "health_protocol.hpp"
#include "profile_menu_protocol.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace footer_navigation_protocol {
inline constexpr std::size_t button_count = 2;
inline constexpr std::size_t icon_width = 24;
inline constexpr std::size_t icon_height = 24;
inline constexpr std::size_t icon_bytes = icon_width * icon_height * 2;
inline constexpr std::size_t max_label_bytes = 64;

struct Button {
    std::array<char, max_label_bytes + 1> label{};
    std::array<uint8_t, icon_bytes> icon{};
    bool enabled = false;
    bool has_icon = false;
};

enum class Type { ignored, next, commit, invalid };
struct Result {
    Type type = Type::ignored;
    std::string_view transfer{};
    uint32_t sequence = 0;
};

class Protocol {
public:
    Result consume(std::string_view line, std::string_view nonce)
    {
        constexpr std::string_view prefix = "DREAMPAD/1 FOOTER_";
        if (!line.starts_with(prefix)) return {};
        const auto command_end = line.find(' ', prefix.size());
        if (command_end == std::string_view::npos) return {};
        const auto command = line.substr(prefix.size(), command_end - prefix.size());
        if (command == "BEGIN") {
            std::array<std::string_view, 5> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "FOOTER_BEGIN" || !profile_menu_protocol::token(fields[3]))
                return {Type::invalid, fields[3], 0};
            if (fields[2] != nonce) return {};
            if (fields[4] != "0") return {Type::invalid, fields[3], 0};
            return begin(fields);
        }
        if (!active_) return {};
        if (command == "BUTTON") {
            std::array<std::string_view, 10> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "FOOTER_BUTTON") {
                return invalid(fields[3]);
            }
            if (fields[2] != nonce || fields[3] != transfer_.data()) return {};
            return set_button(fields);
        }
        if (command == "ICON") {
            std::array<std::string_view, 8> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "FOOTER_ICON") {
                return invalid({});
            }
            if (fields[2] != nonce || fields[3] != transfer_.data()) return {};
            return set_icon(fields);
        }
        if (command == "COMMIT") {
            std::array<std::string_view, 5> fields{};
            if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
                fields[1] != "FOOTER_COMMIT") {
                return invalid({});
            }
            if (fields[2] != nonce || fields[3] != transfer_.data()) return {};
            return commit(fields);
        }
        return {};
    }

    const std::array<Button, button_count>& buttons() const { return committed_; }
    std::string_view committed_transfer() const
    {
        return committed_transfer_[0] ? std::string_view(committed_transfer_.data(), 32) : std::string_view("-");
    }

private:
    static int hex_value(char value)
    {
        if (value >= '0' && value <= '9') return value - '0';
        if (value >= 'a' && value <= 'f') return value - 'a' + 10;
        if (value >= 'A' && value <= 'F') return value - 'A' + 10;
        return -1;
    }

    static bool decode_hex(std::string_view value, uint8_t* output, std::size_t size)
    {
        if (value.size() != size * 2) return false;
        for (std::size_t index = 0; index < size; ++index) {
            const int high = hex_value(value[index * 2]);
            const int low = hex_value(value[index * 2 + 1]);
            if (high < 0 || low < 0) return false;
            output[index] = static_cast<uint8_t>((high << 4) | low);
        }
        return true;
    }

    static bool decimal(std::string_view value, uint32_t& result)
    {
        return health_protocol::decimal(value, result);
    }

    static bool hex32(std::string_view value, uint32_t& result)
    {
        if (value.size() != 8) return false;
        result = 0;
        for (const char digit : value) {
            const int parsed = hex_value(digit);
            if (parsed < 0) return false;
            result = (result << 4) | static_cast<uint32_t>(parsed);
        }
        return true;
    }

    static uint32_t crc32(const uint8_t* data, std::size_t size)
    {
        uint32_t crc = 0xffffffffU;
        for (std::size_t index = 0; index < size; ++index) {
            crc ^= data[index];
            for (unsigned bit = 0; bit < 8; ++bit) {
                crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U)));
            }
        }
        return ~crc;
    }

    Result begin(const std::array<std::string_view, 5>& fields)
    {
        transfer_.fill('\0');
        std::copy(fields[3].begin(), fields[3].end(), transfer_.begin());
        staging_ = {};
        expected_crc_ = {};
        icon_offset_ = {};
        received_buttons_ = 0;
        expected_sequence_ = 1;
        active_ = true;
        return {Type::next, fields[3], 0};
    }

    Result set_button(const std::array<std::string_view, 10>& fields)
    {
        uint32_t sequence = 0, slot = 0, enabled = 0, has_icon = 0, crc = 0;
        if (!decimal(fields[4], sequence) || sequence != expected_sequence_ ||
            !decimal(fields[5], slot) || slot >= button_count || (received_buttons_ & (1U << slot)) ||
            !decimal(fields[6], enabled) || enabled > 1 || !decimal(fields[7], has_icon) || has_icon > 1 ||
            !hex32(fields[8], crc) || (has_icon == 0 && crc != 0) ||
            fields[9].size() > max_label_bytes * 2 || fields[9].size() % 2 != 0) {
            return invalid(fields[3]);
        }
        auto& button = staging_[slot];
        std::array<uint8_t, max_label_bytes> label{};
        const auto label_size = fields[9].size() / 2;
        if (!decode_hex(fields[9], label.data(), label_size)) return invalid(fields[3]);
        const auto label_text = std::string_view(reinterpret_cast<const char*>(label.data()), label_size);
        if (!dreampad::valid_display_text(label_text)) return invalid(fields[3]);
        for (std::size_t index = 0; index < label_size; ++index) {
            if (label[index] < 32 || label[index] == 127) return invalid(fields[3]);
            button.label[index] = static_cast<char>(label[index]);
        }
        button.label[label_size] = '\0';
        button.enabled = enabled != 0;
        button.has_icon = has_icon != 0;
        expected_crc_[slot] = crc;
        received_buttons_ |= static_cast<uint8_t>(1U << slot);
        ++expected_sequence_;
        return {Type::next, fields[3], sequence};
    }

    Result set_icon(const std::array<std::string_view, 8>& fields)
    {
        uint32_t sequence = 0, slot = 0, offset = 0;
        const auto bytes = fields[7].size() / 2;
        if (!decimal(fields[4], sequence) || sequence != expected_sequence_ ||
            !decimal(fields[5], slot) || slot >= button_count ||
            !(received_buttons_ & (1U << slot)) || !staging_[slot].has_icon ||
            !decimal(fields[6], offset) || offset != icon_offset_[slot] ||
            fields[7].empty() || fields[7].size() % 2 != 0 || bytes > 64 ||
            offset + bytes > icon_bytes ||
            !decode_hex(fields[7], staging_[slot].icon.data() + offset, bytes)) {
            return invalid(fields[3]);
        }
        icon_offset_[slot] += bytes;
        ++expected_sequence_;
        return {Type::next, fields[3], sequence};
    }

    Result commit(const std::array<std::string_view, 5>& fields)
    {
        uint32_t sequence = 0;
        if (!decimal(fields[4], sequence) || sequence != expected_sequence_ ||
            received_buttons_ != ((1U << button_count) - 1)) return invalid(fields[3]);
        for (std::size_t slot = 0; slot < button_count; ++slot) {
            if (staging_[slot].has_icon &&
                (icon_offset_[slot] != icon_bytes || crc32(staging_[slot].icon.data(), icon_bytes) != expected_crc_[slot])) {
                return invalid(fields[3]);
            }
            if (!staging_[slot].has_icon && icon_offset_[slot] != 0) return invalid(fields[3]);
        }
        committed_ = staging_;
        committed_transfer_ = transfer_;
        active_ = false;
        return {Type::commit, fields[3], sequence};
    }

    Result invalid(std::string_view transfer)
    {
        active_ = false;
        return {Type::invalid, transfer, 0};
    }

    std::array<Button, button_count> committed_{};
    std::array<Button, button_count> staging_{};
    std::array<uint32_t, button_count> expected_crc_{};
    std::array<std::size_t, button_count> icon_offset_{};
    std::array<char, 33> transfer_{};
    std::array<char, 33> committed_transfer_{};
    uint32_t expected_sequence_ = 0;
    uint8_t received_buttons_ = 0;
    bool active_ = false;
};
}
