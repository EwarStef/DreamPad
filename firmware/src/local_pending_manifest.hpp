#pragma once

#include "local_page_reachability.hpp"
#include "revision_slots.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace local_pending_manifest {

constexpr std::size_t max_objects = 8192;
constexpr std::size_t header_size = 28;
constexpr std::size_t record_size = 33;
constexpr std::size_t max_bytes = header_size + max_objects * record_size;
constexpr std::string_view magic = "DPPEND01";

inline uint32_t read32(const uint8_t* bytes)
{
    return uint32_t(bytes[0]) | (uint32_t(bytes[1]) << 8) | (uint32_t(bytes[2]) << 16) | (uint32_t(bytes[3]) << 24);
}

class Validator {
public:
    revision_slots::Validation validate(const uint8_t* data, std::size_t size) const
    {
        using revision_slots::Validation;
        if (!data || size < header_size ||
            std::string_view(reinterpret_cast<const char*>(data), magic.size()) != magic)
            return Validation::invalid;
        const auto count = read32(data + 24);
        if (count > max_objects || size != header_size + count * record_size) return Validation::invalid;
        const bool tombstone = std::all_of(data + 8, data + 24, [](uint8_t value) { return value == 0; });
        if (tombstone && count) return Validation::invalid;
        for (std::size_t i = 0; i < count; ++i) {
            const auto* record = data + header_size + i * record_size;
            if ((record[0] != 'I' && record[0] != 'P') ||
                (i && !std::lexicographical_compare(record - record_size, record, record, record + record_size)))
                return Validation::invalid;
        }
        return Validation::valid;
    }

    revision_slots::Validation validate_transition(
        const uint8_t* old_data, std::size_t old_size, const uint8_t* new_data, std::size_t new_size) const
    {
        using revision_slots::Validation;
        if (validate(old_data, old_size) != Validation::valid || validate(new_data, new_size) != Validation::valid)
            return Validation::invalid;
        if (std::equal(old_data + 8, old_data + 24, new_data + 8) &&
            (old_size != new_size || !std::equal(old_data, old_data + old_size, new_data)))
            return Validation::invalid;
        return Validation::valid;
    }
};

inline bool mark(const uint8_t* data, std::size_t size, local_page_reachability::Set& reachable)
{
    if (Validator{}.validate(data, size) != revision_slots::Validation::valid) return false;
    const auto count = read32(data + 24);
    for (std::size_t i = 0; i < count; ++i) {
        const auto* record = data + header_size + i * record_size;
        std::array<uint8_t, 32> key{};
        std::copy_n(record + 1, key.size(), key.begin());
        if (!reachable.insert(record[0] == 'I' ? 'i' : 'p', key)) return false;
    }
    return true;
}

}
