#pragma once

#include "revision_slots.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace local_page_manifest {
constexpr std::size_t max_bytes = 512 * 1024;
constexpr std::size_t max_pages = 4096;
constexpr std::size_t max_id_bytes = 256;
constexpr std::size_t max_profile_pages = 10000;

// Dependencies::validate_page verifies the descriptor and every referenced icon.
template <typename Dependencies>
class Validator {
public:
    explicit Validator(Dependencies& dependencies) : dependencies_(dependencies) {}

    revision_slots::Validation validate_transition(const uint8_t* current, std::size_t current_size,
                                                   const uint8_t* next, std::size_t next_size) const
    {
        if (current_size < 24 || next_size < 24 || !current || !next) return revision_slots::Validation::invalid;
        if (std::equal(current + 8, current + 24, next + 8) &&
            (current_size != next_size || !std::equal(current, current + current_size, next)))
            return revision_slots::Validation::invalid;
        return revision_slots::Validation::valid;
    }

    revision_slots::Validation validate(const uint8_t* data, std::size_t size)
    {
        using revision_slots::Validation;
        constexpr std::string_view magic = "DPMAN001";
        if (!data || size < 28 || size > max_bytes ||
            std::string_view(reinterpret_cast<const char*>(data), 8) != magic) return Validation::invalid;
        if (std::all_of(data + 8, data + 24, [](uint8_t value) { return value == 0; })) return Validation::invalid;
        const uint32_t count = read32(data + 24);
        if (count > max_pages) return Validation::invalid;
        std::size_t offset = 28;
        std::string_view previous_profile, previous_page;
        uint16_t profile_count = 0;
        std::size_t seen = 0;
        std::array<uint8_t, (max_profile_pages + 7) / 8> indices{};
        for (uint32_t item = 0; item < count; ++item) {
            if (size - offset < 8) return Validation::invalid;
            const auto profile_size = read16(data + offset);
            const auto page_size = read16(data + offset + 2);
            const auto index = read16(data + offset + 4);
            const auto page_count = read16(data + offset + 6);
            offset += 8;
            if (!profile_size || profile_size > max_id_bytes || !page_size || page_size > max_id_bytes ||
                !page_count || page_count > max_profile_pages || index >= page_count ||
                size - offset < std::size_t(profile_size) + page_size + 32) return Validation::invalid;
            const std::string_view profile(reinterpret_cast<const char*>(data + offset), profile_size);
            offset += profile_size;
            const std::string_view page(reinterpret_cast<const char*>(data + offset), page_size);
            offset += page_size;
            if (item && profile < previous_profile) return Validation::invalid;
            if (!item || profile != previous_profile) {
                if (item && seen != profile_count) return Validation::invalid;
                profile_count = page_count;
                seen = 0;
                indices.fill(0);
                previous_page = {};
            } else if (page_count != profile_count || page <= previous_page) {
                return Validation::invalid;
            }
            const uint8_t mask = uint8_t(1u << (index % 8));
            if (indices[index / 8] & mask) return Validation::invalid;
            indices[index / 8] |= mask;
            ++seen;
            std::array<uint8_t, 32> key{};
            std::copy_n(data + offset, key.size(), key.begin());
            offset += key.size();
            const auto valid = dependencies_.validate_page(key, index, page_count);
            if (valid != Validation::valid) return valid;
            previous_profile = profile;
            previous_page = page;
        }
        if ((count && seen != profile_count) || offset != size) return Validation::invalid;
        return Validation::valid;
    }

private:
    static uint16_t read16(const uint8_t* bytes)
    {
        return uint16_t(bytes[0]) | (uint16_t(bytes[1]) << 8);
    }
    static uint32_t read32(const uint8_t* bytes)
    {
        return uint32_t(bytes[0]) | (uint32_t(bytes[1]) << 8) |
            (uint32_t(bytes[2]) << 16) | (uint32_t(bytes[3]) << 24);
    }

    Dependencies& dependencies_;
};
}
