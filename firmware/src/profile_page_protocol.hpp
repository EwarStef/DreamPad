#pragma once

#include "display_text.hpp"
#include "icon_cache.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

class ProfilePageProtocol {
public:
    static constexpr std::size_t page_slots = 20;
    static constexpr std::size_t max_text_bytes = 64;
    static constexpr std::size_t home_icon_width = 204;
    static constexpr std::size_t home_icon_height = 74;
    static constexpr std::size_t grid_icon_width = 98;
    static constexpr std::size_t grid_icon_height = 80;
    static constexpr std::size_t icon_bytes = home_icon_width * home_icon_height * 2;
    static constexpr std::size_t icon_buffer_bytes = page_slots * icon_bytes;
    static constexpr std::size_t max_blob_bytes = 1024;

    enum class Type { ignored, invalid, begin, tile, reference, blob, commit };
    enum class IconMode { render, verify_only };

    constexpr explicit ProfilePageProtocol(uint8_t* icons = nullptr, std::size_t capacity = 0,
                                           IconMode icon_mode = IconMode::render)
        : icons_(icons), icon_capacity_(capacity), icon_mode_(icon_mode) {}

    struct Result {
        Type type = Type::ignored;
        std::size_t page_index = 0;
        std::string_view transfer_id;
        std::size_t sequence = 0;
        std::size_t slot = 0;
    };

    constexpr Result consume(std::string_view line, std::string_view nonce)
    {
        std::array<std::string_view, 8> fields{};
        const auto count = split(line, fields);
        if (count < 2 || fields[0] != "DREAMPAD/1") {
            return {};
        }
        if (fields[1] == "PAGE_BEGIN") {
            active_ = false;
            blob_remaining_ = 0;
            if ((count != 8 || (fields[7] != "H" && fields[7] != "M" && fields[7] != "G")) ||
                fields[2] != nonce || !valid_token(fields[3])) {
                return {fields[1] == "PAGE_BEGIN" && count >= 2 ? Type::invalid : Type::ignored, 0, {}};
            }
            std::size_t page_index = 0, page_count = 0;
            if (!parse_decimal(fields[4], page_index) || !parse_decimal(fields[5], page_count) ||
                page_count == 0 || page_count > 10000 || page_index >= page_count ||
                !decode_text(fields[6], title_.data(), title_.size())) {
                return {Type::invalid, 0, {}};
            }
            transfer_id_.fill('\0');
            for (std::size_t i = 0; i < fields[3].size(); ++i) {
                transfer_id_[i] = fields[3][i];
            }
            page_index_ = page_index;
            page_count_ = page_count;
            home_ = count == 8 && fields[7] == "H";
            health_ = count == 8 && fields[7] == "M";
            sequence_ = 0;
            for (std::size_t i = 0; i < labels_.size(); ++i) {
                labels_[i].fill('\0');
                colors_[i] = 0x2b3c5a;
                occupied_[i] = false;
                has_icon_[i] = false;
                has_clock_[i] = false;
                icon_received_[i] = 0;
                icon_crc_[i] = 0xffffffff;
                icon_has_digest_[i] = false;
                icon_verified_[i] = false;
            }
            active_ = true;
            return {Type::begin, page_index_, transfer()};
        }
        if (fields[1] != "TILE" && fields[1] != "ICON_DATA" && fields[1] != "ICON_REF" &&
            fields[1] != "ICON_TILE" &&
            fields[1] != "ICON_BLOB" && fields[1] != "PAGE_COMMIT") {
            return {};
        }
        const std::size_t expected_count = fields[1] == "PAGE_COMMIT" ? 4 :
            (fields[1] == "ICON_REF" ? 6 : (fields[1] == "ICON_TILE" ? 8 : 7));
        if (count != expected_count || fields[2] != nonce || !active_ || fields[3] != transfer()) {
            return {};
        }
        if (fields[1] == "PAGE_COMMIT") {
            active_ = false;
            for (std::size_t i = 0; i < page_slots; ++i) {
                if (has_icon_[i] && (icon_received_[i] != current_icon_bytes() ||
                                     (icon_crc_[i] ^ 0xffffffff) != icon_expected_crc_[i] ||
                                     (icon_has_digest_[i] && !icon_verified_[i]))) {
                    return {Type::invalid, page_index_, transfer()};
                }
            }
            return {Type::commit, page_index_, transfer()};
        }
        if (health_) {
            active_ = false;
            return {Type::invalid, 0, {}};
        }
        std::size_t slot = 0;
        if (!parse_decimal(fields[4], slot) || slot >= page_slots) {
            active_ = false;
            return {Type::invalid, 0, {}};
        }
        if (home_ && slot >= 10) {
            active_ = false;
            return {Type::invalid, 0, {}};
        }
        if (fields[1] == "ICON_TILE") {
            uint32_t color = 0, expected_crc = 0;
            const auto hex = fields[7];
            if (occupied_[slot] ||
                (icon_mode_ == IconMode::render && (!icons_ || icon_capacity_ < icon_buffer_bytes)) ||
                !parse_color(fields[5], color) || !parse_hex(fields[6], 8, expected_crc) || hex.size() != 64) {
                active_ = false;
                return {Type::invalid, page_index_, transfer()};
            }
            for (std::size_t i = 0; i < icon_digest_[slot].size(); ++i) {
                const int high = hex_value(hex[i * 2]), low = hex_value(hex[i * 2 + 1]);
                if (high < 0 || low < 0) {
                    active_ = false;
                    return {Type::invalid, page_index_, transfer()};
                }
                icon_digest_[slot][i] = static_cast<uint8_t>((high << 4) | low);
            }
            occupied_[slot] = true;
            has_icon_[slot] = true;
            colors_[slot] = color;
            icon_expected_crc_[slot] = expected_crc;
            icon_has_digest_[slot] = true;
            return {Type::reference, page_index_, transfer(), ++sequence_, slot};
        }
        if (fields[1] == "ICON_REF") {
            const auto hex = fields[5];
            if (!has_icon_[slot] || icon_received_[slot] != 0 || icon_has_digest_[slot] || hex.size() != 64) {
                active_ = false;
                return {Type::invalid, 0, {}};
            }
            for (std::size_t i = 0; i < icon_digest_[slot].size(); ++i) {
                const int high = hex_value(hex[i * 2]), low = hex_value(hex[i * 2 + 1]);
                if (high < 0 || low < 0) {
                    active_ = false;
                    return {Type::invalid, 0, {}};
                }
                icon_digest_[slot][i] = static_cast<uint8_t>((high << 4) | low);
            }
            icon_has_digest_[slot] = true;
            return {Type::reference, page_index_, transfer(), ++sequence_, slot};
        }
        if (fields[1] == "ICON_BLOB") {
            std::size_t offset = 0, length = 0;
            if (icon_mode_ == IconMode::verify_only || !has_icon_[slot] || !parse_decimal(fields[5], offset) ||
                !parse_decimal(fields[6], length) || offset != icon_received_[slot] ||
                length == 0 || length > max_blob_bytes || length > current_icon_bytes() - offset) {
                active_ = false;
                return {Type::invalid, 0, {}};
            }
            blob_slot_ = slot;
            blob_remaining_ = length;
            return {Type::blob, page_index_, transfer(), 0, slot};
        }
        if (fields[1] == "ICON_DATA") {
            std::size_t offset = 0;
            const auto hex = fields[6];
            if (icon_mode_ == IconMode::verify_only || !has_icon_[slot] ||
                !parse_decimal(fields[5], offset) || offset != icon_received_[slot] ||
                hex.empty() || hex.size() % 2 != 0 || hex.size() > 128 ||
                hex.size() / 2 > current_icon_bytes() - offset) {
                active_ = false;
                return {Type::invalid, 0, {}};
            }
            for (std::size_t i = 0; i < hex.size(); ++i) {
                if (hex_value(hex[i]) < 0) {
                    active_ = false;
                    return {Type::invalid, 0, {}};
                }
            }
            for (std::size_t i = 0; i < hex.size() / 2; ++i) {
                const auto byte = static_cast<uint8_t>((hex_value(hex[i * 2]) << 4) | hex_value(hex[i * 2 + 1]));
                add_icon_byte(slot, byte);
            }
            return {Type::tile, page_index_, transfer(), ++sequence_, slot};
        }
        uint32_t color = 0;
        const bool icon = fields[6].size() == 9 && fields[6][0] == 'I';
        const bool clock = fields[6] == "C";
        uint32_t expected_crc = 0;
        if (occupied_[slot] || !parse_color(fields[5], color) ||
            (icon ? (!icons_ || icon_capacity_ < icon_buffer_bytes ||
                     !parse_hex(fields[6].substr(1), 8, expected_crc))
                  : (!clock && !decode_text(fields[6], labels_[slot].data(), labels_[slot].size())))) {
            active_ = false;
            return {Type::invalid, 0, {}};
        }
        occupied_[slot] = true;
        has_icon_[slot] = icon;
        has_clock_[slot] = clock;
        icon_expected_crc_[slot] = expected_crc;
        colors_[slot] = color;
        return {Type::tile, page_index_, transfer(), ++sequence_, slot};
    }

    constexpr Result consume_blob(uint8_t byte)
    {
        if (!active_ || !blob_remaining_) return {};
        add_icon_byte(blob_slot_, byte);
        if (--blob_remaining_) return {};
        return {Type::tile, page_index_, transfer(), ++sequence_, blob_slot_};
    }

    constexpr bool reading_blob() const { return active_ && blob_remaining_ != 0; }
    constexpr const char* title() const { return title_.data(); }
    constexpr bool active() const { return active_; }
    constexpr void abort() { active_ = false; blob_remaining_ = 0; }
    constexpr bool set_cached_transfer(std::string_view transfer)
    {
        if (active_ || !valid_token(transfer)) return false;
        transfer_id_.fill('\0');
        for (std::size_t i = 0; i < transfer.size(); ++i) transfer_id_[i] = transfer[i];
        return true;
    }
    constexpr std::size_t page_index() const { return page_index_; }
    constexpr std::size_t page_count() const { return page_count_; }
    constexpr bool home() const { return home_; }
    constexpr bool health() const { return health_; }
    constexpr std::size_t icon_width() const { return home_ ? home_icon_width : grid_icon_width; }
    constexpr std::size_t icon_height() const { return home_ ? home_icon_height : grid_icon_height; }
    constexpr std::size_t current_icon_bytes() const { return icon_width() * icon_height() * 2; }
    constexpr const uint8_t* icon_buffer() const { return icons_; }
    constexpr std::size_t icon_buffer_capacity() const { return icon_capacity_; }
    constexpr bool renderable() const { return icon_mode_ == IconMode::render; }
    constexpr const char* label(std::size_t slot) const { return slot < page_slots ? labels_[slot].data() : ""; }
    constexpr uint32_t color(std::size_t slot) const { return slot < page_slots ? colors_[slot] : 0x2b3c5a; }
    constexpr bool occupied(std::size_t slot) const { return slot < page_slots && occupied_[slot]; }
    constexpr bool has_icon(std::size_t slot) const { return slot < page_slots && has_icon_[slot]; }
    constexpr bool has_clock(std::size_t slot) const { return slot < page_slots && has_clock_[slot]; }
    constexpr const uint8_t* icon(std::size_t slot) const {
        return has_icon(slot) && icons_ && renderable() ? icons_ + slot * icon_bytes : nullptr;
    }
    constexpr bool has_digest(std::size_t slot) const { return slot < page_slots && icon_has_digest_[slot]; }
    constexpr const IconCache::Digest& digest(std::size_t slot) const { return icon_digest_[slot]; }
    constexpr uint32_t expected_crc(std::size_t slot) const { return icon_expected_crc_[slot]; }
    constexpr bool icon_complete(std::size_t slot) const { return icon_received_[slot] == current_icon_bytes(); }
    constexpr bool icon_crc_ok(std::size_t slot) const {
        return icon_complete(slot) && (icon_crc_[slot] ^ 0xffffffff) == icon_expected_crc_[slot];
    }
    constexpr bool icon_verified(std::size_t slot) const { return icon_verified_[slot]; }
    constexpr bool verify_icon(std::size_t slot, const IconCache::Digest& digest)
    {
        if (!has_digest(slot) || !icon_crc_ok(slot) || digest != icon_digest_[slot]) return false;
        icon_verified_[slot] = true;
        return true;
    }
    constexpr void use_cached_icon(std::size_t slot, const uint8_t* data)
    {
        if (icon_mode_ == IconMode::render)
            std::copy_n(data, current_icon_bytes(), icons_ + slot * icon_bytes);
        icon_received_[slot] = current_icon_bytes();
        icon_crc_[slot] = icon_expected_crc_[slot] ^ 0xffffffff;
        icon_verified_[slot] = true;
    }

private:
    constexpr void add_icon_byte(std::size_t slot, uint8_t byte)
    {
        icons_[slot * icon_bytes + icon_received_[slot]++] = byte;
        icon_crc_[slot] ^= byte;
        for (int bit = 0; bit < 8; ++bit) {
            icon_crc_[slot] = (icon_crc_[slot] >> 1) ^ (0xedb88320u & (0u - (icon_crc_[slot] & 1u)));
        }
    }

    static constexpr std::size_t split(std::string_view line, std::array<std::string_view, 8>& fields)
    {
        std::size_t count = 0;
        while (!line.empty()) {
            const auto separator = line.find(' ');
            if (count == fields.size() || separator == 0) {
                return fields.size() + 1;
            }
            fields[count++] = line.substr(0, separator);
            if (separator == std::string_view::npos) {
                return count;
            }
            line.remove_prefix(separator + 1);
        }
        return count;
    }

    static constexpr bool valid_token(std::string_view value)
    {
        if (value.size() != 32) {
            return false;
        }
        for (char ch : value) {
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
                return false;
            }
        }
        return true;
    }

    static constexpr bool parse_decimal(std::string_view value, std::size_t& result)
    {
        if (value.empty() || value.size() > 5) {
            return false;
        }
        result = 0;
        for (char ch : value) {
            if (ch < '0' || ch > '9') {
                return false;
            }
            result = result * 10 + static_cast<std::size_t>(ch - '0');
        }
        return true;
    }

    static constexpr int hex_value(char ch)
    {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
        if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
        return -1;
    }

    static constexpr bool decode_text(std::string_view hex, char* output, std::size_t capacity)
    {
        if (hex.empty() || hex.size() % 2 != 0 || hex.size() / 2 >= capacity ||
            hex.size() / 2 > max_text_bytes) {
            return false;
        }
        const std::size_t length = hex.size() / 2;
        for (std::size_t i = 0; i < length; ++i) {
            const int high = hex_value(hex[i * 2]), low = hex_value(hex[i * 2 + 1]);
            if (high < 0 || low < 0) return false;
            output[i] = static_cast<char>((high << 4) | low);
        }
        output[length] = '\0';
        if (!dreampad::valid_display_text(std::string_view(output, length))) {
            output[0] = '\0';
            return false;
        }
        return true;
    }

    static constexpr bool parse_hex(std::string_view value, std::size_t length, uint32_t& result)
    {
        if (value.size() != length) return false;
        result = 0;
        for (char ch : value) {
            const int digit = hex_value(ch);
            if (digit < 0) return false;
            result = (result << 4) | static_cast<uint32_t>(digit);
        }
        return true;
    }

    static constexpr bool parse_color(std::string_view value, uint32_t& result)
    {
        return parse_hex(value, 6, result);
    }

    constexpr std::string_view transfer() const { return std::string_view(transfer_id_.data(), 32); }

    std::array<char, 33> transfer_id_{};
    std::array<char, max_text_bytes + 1> title_{};
    std::array<std::array<char, max_text_bytes + 1>, page_slots> labels_{};
    std::array<uint32_t, page_slots> colors_{};
    std::array<bool, page_slots> occupied_{};
    std::array<bool, page_slots> has_icon_{};
    std::array<bool, page_slots> has_clock_{};
    std::array<std::size_t, page_slots> icon_received_{};
    std::array<uint32_t, page_slots> icon_crc_{};
    std::array<uint32_t, page_slots> icon_expected_crc_{};
    std::array<IconCache::Digest, page_slots> icon_digest_{};
    std::array<bool, page_slots> icon_has_digest_{};
    std::array<bool, page_slots> icon_verified_{};
    uint8_t* icons_ = nullptr;
    std::size_t icon_capacity_ = 0;
    IconMode icon_mode_ = IconMode::render;
    std::size_t page_index_ = 0;
    std::size_t page_count_ = 0;
    std::size_t sequence_ = 0;
    std::size_t blob_slot_ = 0;
    std::size_t blob_remaining_ = 0;
    bool active_ = false;
    bool home_ = false;
    bool health_ = false;
};
