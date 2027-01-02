#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>

class IconCache {
public:
    static constexpr std::size_t max_slots = 128;
    using Digest = std::array<uint8_t, 32>;

    constexpr void initialize(uint8_t* storage, std::size_t count, std::size_t image_bytes)
    {
        storage_ = storage;
        count_ = storage && count <= max_slots ? count : 0;
        image_bytes_ = image_bytes;
        entries_ = {};
        age_ = 0;
    }

    constexpr const uint8_t* find(const Digest& digest, uint32_t crc)
    {
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].crc == crc && entries_[i].digest == digest) {
                entries_[i].age = ++age_;
                return storage_ + i * image_bytes_;
            }
        }
        return nullptr;
    }

    constexpr bool put(const Digest& digest, uint32_t crc, const uint8_t* image)
    {
        if (!count_) return false;
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].digest == digest && entries_[i].crc == crc) {
                entries_[i].age = ++age_;
                return true;
            }
        }
        std::size_t selected = count_;
        for (std::size_t i = 0; i < count_; ++i) {
            if (!entries_[i].used) {
                selected = i;
                break;
            }
            if (!entries_[i].pinned && (selected == count_ || entries_[i].age < entries_[selected].age))
                selected = i;
        }
        if (selected == count_) return false;
        std::copy_n(image, image_bytes_, storage_ + selected * image_bytes_);
        entries_[selected] = {digest, crc, ++age_, true, false};
        return true;
    }

    constexpr bool pin(const Digest& digest, uint32_t crc)
    {
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].digest == digest && entries_[i].crc == crc) {
                entries_[i].pinned = true;
                return true;
            }
        }
        return false;
    }

    constexpr void clear_pins()
    {
        for (std::size_t i = 0; i < count_; ++i) entries_[i].pinned = false;
    }

    constexpr std::size_t capacity() const { return count_; }
    constexpr std::size_t used() const
    {
        std::size_t result = 0;
        for (std::size_t i = 0; i < count_; ++i) result += entries_[i].used ? 1 : 0;
        return result;
    }

    constexpr bool contains(const Digest& digest, uint32_t crc) const
    {
        for (std::size_t i = 0; i < count_; ++i)
            if (entries_[i].used && entries_[i].crc == crc && entries_[i].digest == digest) return true;
        return false;
    }

private:
    struct Entry {
        Digest digest{};
        uint32_t crc = 0;
        uint64_t age = 0;
        bool used = false;
        bool pinned = false;
    };
    std::array<Entry, max_slots> entries_{};
    uint8_t* storage_ = nullptr;
    std::size_t count_ = 0;
    std::size_t image_bytes_ = 0;
    uint64_t age_ = 0;
};
