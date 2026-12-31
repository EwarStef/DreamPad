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

    constexpr void put(const Digest& digest, uint32_t crc, const uint8_t* image)
    {
        if (!count_) return;
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].digest == digest && entries_[i].crc == crc) {
                entries_[i].age = ++age_;
                return;
            }
        }
        std::size_t selected = 0;
        for (std::size_t i = 0; i < count_; ++i) {
            if (!entries_[i].used) {
                selected = i;
                break;
            }
            if (entries_[i].age < entries_[selected].age) selected = i;
        }
        std::copy_n(image, image_bytes_, storage_ + selected * image_bytes_);
        entries_[selected] = {digest, crc, ++age_, true};
    }

private:
    struct Entry {
        Digest digest{};
        uint32_t crc = 0;
        uint64_t age = 0;
        bool used = false;
    };
    std::array<Entry, max_slots> entries_{};
    uint8_t* storage_ = nullptr;
    std::size_t count_ = 0;
    std::size_t image_bytes_ = 0;
    uint64_t age_ = 0;
};
