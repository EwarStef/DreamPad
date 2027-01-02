#pragma once

#include "icon_crc32.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>

namespace revision_slots {

enum class IoResult { ok, missing, too_large, no_space, error };
enum class Validation { valid, invalid, error };
enum class Result { ok, empty, corrupt, unsupported, io_error, no_space, invalid, too_large, exhausted, not_found, stale };

// Access must be serialized. Storage::replace must durably replace only the
// requested slot before reporting success. Generations are local ordering
// hints, not globally unique revision identities.
template <std::size_t Maximum, typename Storage, typename Validator>
class Slots {
public:
    static_assert(Maximum > 0 && Maximum <= std::numeric_limits<uint32_t>::max());
    static constexpr std::size_t header_size = 28;

    Slots(Storage& storage, Validator& validator) : storage_(storage), validator_(validator) {}

    Result load(uint8_t* output, std::size_t capacity, std::size_t& size, uint64_t& generation)
    {
        size = 0;
        generation = 0;
        if (overlaps_buffer(output, capacity)) return Result::invalid;
        Selection selection{};
        const auto result = select(selection);
        if (result != Result::ok) return result;
        const auto checked = read(selection.slot);
        if (checked.result != Result::ok || checked.generation != selection.generation) {
            return checked.result == Result::io_error ? Result::io_error : Result::corrupt;
        }
        if (checked.size > capacity) return Result::too_large;
        if (checked.size && !output) return Result::invalid;
        if (checked.size) std::copy_n(buffer_.data() + header_size, checked.size, output);
        size = checked.size;
        generation = checked.generation;
        return Result::ok;
    }

    Result publish(const uint8_t* payload, std::size_t size, uint64_t& generation)
    {
        generation = 0;
        if (size > Maximum) return Result::too_large;
        if (size && !payload) return Result::invalid;
        if (overlaps_buffer(payload, size)) return Result::invalid;
        const auto validation = validator_.validate(payload, size);
        if (validation != Validation::valid) {
            return validation == Validation::error ? Result::io_error : Result::invalid;
        }
        Selection current{};
        const auto selected = select(current);
        if (selected != Result::ok && selected != Result::empty) return selected;
        if (selected == Result::ok && current.highest_generation == std::numeric_limits<uint64_t>::max()) {
            return Result::exhausted;
        }
        if (selected == Result::ok) {
            const auto checked = read(current.slot);
            if (checked.result != Result::ok || checked.generation != current.generation) {
                return checked.result == Result::io_error ? Result::io_error : Result::corrupt;
            }
            if constexpr (requires { validator_.validate_transition(buffer_.data() + header_size, checked.size,
                                                                     payload, size); }) {
                const auto transition = validator_.validate_transition(
                    buffer_.data() + header_size, checked.size, payload, size);
                if (transition != Validation::valid)
                    return transition == Validation::error ? Result::io_error : Result::invalid;
            }
            if (current.highest_generation == current.generation && checked.size == size &&
                (!size || std::equal(payload, payload + size, buffer_.data() + header_size))) {
                generation = current.generation;
                return Result::ok;
            }
        }
        const uint64_t next = selected == Result::empty ? 1 : current.highest_generation + 1;
        const std::size_t slot = selected == Result::empty ? 0 : 1 - current.slot;
        std::copy(magic_.begin(), magic_.end(), buffer_.begin());
        put64(buffer_.data() + 8, next);
        put32(buffer_.data() + 16, static_cast<uint32_t>(size));
        if (size) std::copy_n(payload, size, buffer_.data() + header_size);
        put32(buffer_.data() + 20, icon_crc32(buffer_.data() + header_size, size));
        put32(buffer_.data() + 24, icon_crc32(buffer_.data(), 24));
        const auto written = storage_.replace(slot, buffer_.data(), header_size + size);
        if (written == IoResult::no_space) return Result::no_space;
        if (written != IoResult::ok) return Result::io_error;
        const auto checked = read(slot);
        if (checked.result != Result::ok || checked.generation != next || checked.size != size ||
            (size && !std::equal(payload, payload + size, buffer_.data() + header_size))) {
            return checked.result == Result::io_error ? Result::io_error : Result::corrupt;
        }
        generation = next;
        return Result::ok;
    }

    template <typename Visitor>
    Result visit_all(Visitor&& visitor)
    {
        bool found = false;
        uint64_t first_generation = 0;
        for (std::size_t slot = 0; slot < 2; ++slot) {
            const auto checked = read(slot);
            if (checked.result == Result::empty) continue;
            if (checked.result != Result::ok) return checked.result;
            if (found && checked.generation == first_generation) return Result::corrupt;
            first_generation = checked.generation;
            found = true;
            const auto result = visitor(buffer_.data() + header_size, checked.size);
            if (result != Result::ok) return result;
        }
        return found ? Result::ok : Result::empty;
    }

    template <typename Visitor>
    Result visit_current(Visitor&& visitor)
    {
        Selection selection{};
        const auto result = select(selection);
        if (result != Result::ok) return result;
        const auto checked = read(selection.slot);
        if (checked.result != Result::ok || checked.generation != selection.generation)
            return checked.result == Result::io_error ? Result::io_error : Result::corrupt;
        return visitor(buffer_.data() + header_size, checked.size, checked.generation);
    }

private:
    bool overlaps_buffer(const uint8_t* data, std::size_t size) const
    {
        if (!data || !size) return false;
        const auto first = reinterpret_cast<std::uintptr_t>(data);
        const auto second = reinterpret_cast<std::uintptr_t>(buffer_.data());
        return first <= second ? second - first < size : first - second < buffer_.size();
    }

    struct Selection {
        std::size_t slot = 0;
        uint64_t generation = 0;
        uint64_t highest_generation = 0;
    };
    struct Checked {
        Result result;
        uint64_t generation = 0;
        std::size_t size = 0;
    };
    static constexpr std::array<uint8_t, 8> magic_ = {'D', 'P', 'R', 'E', 'V', '0', '0', '1'};

    static uint32_t get32(const uint8_t* bytes)
    {
        uint32_t value = 0;
        for (std::size_t i = 0; i < 4; ++i) value |= uint32_t(bytes[i]) << (8 * i);
        return value;
    }
    static uint64_t get64(const uint8_t* bytes)
    {
        uint64_t value = 0;
        for (std::size_t i = 0; i < 8; ++i) value |= uint64_t(bytes[i]) << (8 * i);
        return value;
    }
    static void put32(uint8_t* bytes, uint32_t value)
    {
        for (std::size_t i = 0; i < 4; ++i) bytes[i] = static_cast<uint8_t>(value >> (8 * i));
    }
    static void put64(uint8_t* bytes, uint64_t value)
    {
        for (std::size_t i = 0; i < 8; ++i) bytes[i] = static_cast<uint8_t>(value >> (8 * i));
    }

    Checked read(std::size_t slot)
    {
        std::size_t bytes = 0;
        const auto result = storage_.read(slot, buffer_.data(), buffer_.size(), bytes);
        if (result == IoResult::missing) return {Result::empty};
        if (result == IoResult::error || result == IoResult::no_space) return {Result::io_error};
        if (result != IoResult::ok || bytes > buffer_.size()) return {Result::corrupt};
        if (bytes >= magic_.size() && !std::equal(magic_.begin(), magic_.end(), buffer_.begin())) {
            return std::equal(magic_.begin(), magic_.begin() + 5, buffer_.begin())
                ? Checked{Result::unsupported} : Checked{Result::corrupt};
        }
        if (bytes < header_size) return {Result::corrupt};
        const auto generation = get64(buffer_.data() + 8);
        const auto size = get32(buffer_.data() + 16);
        if (!generation || size != bytes - header_size ||
            icon_crc32(buffer_.data(), 24) != get32(buffer_.data() + 24) ||
            icon_crc32(buffer_.data() + header_size, size) != get32(buffer_.data() + 20)) {
            return {Result::corrupt};
        }
        const auto valid = validator_.validate(buffer_.data() + header_size, size);
        if (valid == Validation::error) return {Result::io_error};
        if (valid != Validation::valid) return {Result::corrupt, generation, size};
        return {Result::ok, generation, size};
    }

    Result select(Selection& selected)
    {
        bool found = false;
        bool corrupt = false;
        for (std::size_t slot = 0; slot < 2; ++slot) {
            const auto checked = read(slot);
            if (checked.result == Result::io_error) return Result::io_error;
            if (checked.result == Result::unsupported) return Result::unsupported;
            selected.highest_generation = std::max(selected.highest_generation, checked.generation);
            if (checked.result == Result::corrupt) corrupt = true;
            if (checked.result != Result::ok) continue;
            if (found && checked.generation == selected.generation) return Result::corrupt;
            if (!found || checked.generation > selected.generation) {
                selected.slot = slot;
                selected.generation = checked.generation;
                found = true;
            }
        }
        return found ? Result::ok : corrupt ? Result::corrupt : Result::empty;
    }

    Storage& storage_;
    Validator& validator_;
    std::array<uint8_t, header_size + Maximum> buffer_{};
};
}
