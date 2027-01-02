#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string_view>
#include <type_traits>

class BitmapBootCache {
public:
    static constexpr std::size_t capacity = 2;
    static constexpr std::size_t key_size = 64;

    constexpr BitmapBootCache(uint8_t* storage, std::size_t storage_bytes, std::size_t frame_bytes)
        : storage_(storage), storage_bytes_(storage_bytes), frame_bytes_(frame_bytes) {}

    constexpr bool available() const
    {
        return storage_ && frame_bytes_ > 0 && frame_bytes_ <= storage_bytes_ / capacity;
    }

    constexpr bool begin(std::size_t slot, std::string_view key)
    {
        if (!available() || slot >= capacity || !valid_key(key) || slots_[slot].state != State::empty)
            return false;
        for (const auto& entry : slots_) {
            if (entry.state == State::preparing ||
                (entry.state == State::ready && std::string_view(entry.key.data(), key_size) == key))
                return false;
        }
        std::copy(key.begin(), key.end(), slots_[slot].key.begin());
        slots_[slot].state = State::preparing;
        return true;
    }

    constexpr bool finish(std::size_t slot, const uint8_t* rendered, std::size_t bytes)
    {
        if (slot >= capacity || slots_[slot].state != State::preparing ||
            !rendered || bytes != frame_bytes_) return false;
        auto* destination = storage_ + slot * frame_bytes_;
        if (std::is_constant_evaluated()) {
            bool backwards = false;
            for (std::size_t offset = 1; offset < frame_bytes_; ++offset) {
                if (rendered + offset == destination) {
                    backwards = true;
                    break;
                }
            }
            if (backwards) {
                for (std::size_t offset = frame_bytes_; offset > 0; --offset)
                    destination[offset - 1] = rendered[offset - 1];
            } else {
                for (std::size_t offset = 0; offset < frame_bytes_; ++offset)
                    destination[offset] = rendered[offset];
            }
        } else {
            std::memmove(destination, rendered, frame_bytes_);
        }
        slots_[slot].state = State::ready;
        return true;
    }

    constexpr bool abort(std::size_t slot)
    {
        if (slot >= capacity || slots_[slot].state != State::preparing) return false;
        slots_[slot] = {};
        return true;
    }

    constexpr bool ready() const
    {
        return available() && slots_[0].state == State::ready && slots_[1].state == State::ready;
    }

    constexpr bool slot_ready(std::size_t slot) const
    {
        return available() && slot < capacity && slots_[slot].state == State::ready;
    }

    constexpr bool slot_preparing(std::size_t slot) const
    {
        return available() && slot < capacity && slots_[slot].state == State::preparing;
    }

    constexpr std::string_view preparing_key(std::size_t slot) const
    {
        return slot_preparing(slot) ? std::string_view(slots_[slot].key.data(), key_size) : std::string_view{};
    }

    constexpr std::string_view slot_key(std::size_t slot) const
    {
        return slot_ready(slot) ? std::string_view(slots_[slot].key.data(), key_size) : std::string_view{};
    }

    constexpr const uint8_t* find(std::string_view key) const
    {
        if (!ready() || !valid_key(key)) return nullptr;
        for (std::size_t slot = 0; slot < capacity; ++slot) {
            if (std::string_view(slots_[slot].key.data(), key_size) == key)
                return storage_ + slot * frame_bytes_;
        }
        return nullptr;
    }

    constexpr std::size_t frame_bytes() const { return frame_bytes_; }

private:
    enum class State { empty, preparing, ready };
    struct Slot {
        std::array<char, key_size> key{};
        State state = State::empty;
    };

    static constexpr bool valid_key(std::string_view key)
    {
        if (key.size() != key_size) return false;
        for (const char ch : key) {
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        }
        return true;
    }

    uint8_t* storage_ = nullptr;
    std::size_t storage_bytes_ = 0;
    std::size_t frame_bytes_ = 0;
    std::array<Slot, capacity> slots_{};
};
