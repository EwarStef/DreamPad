#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>

class IconCache {
public:
    static constexpr std::size_t max_slots = 256;
    using Digest = std::array<uint8_t, 32>;

    constexpr void initialize(uint8_t* storage, std::size_t count, std::size_t block_bytes)
    {
        storage_ = storage;
        count_ = storage && block_bytes && count <= max_slots ? count : 0;
        block_bytes_ = block_bytes;
        entries_ = {};
        owners_.fill(max_slots);
        age_ = 0;
    }

    constexpr const uint8_t* find(const Digest& digest, uint32_t crc, std::size_t size)
    {
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].crc == crc && entries_[i].size == size &&
                entries_[i].digest == digest) {
                entries_[i].age = ++age_;
                return storage_ + entries_[i].first_block * block_bytes_;
            }
        }
        return nullptr;
    }

    constexpr bool put(const Digest& digest, uint32_t crc, const uint8_t* image, std::size_t size)
    {
        if (!count_ || !image || !size || (size - 1) / block_bytes_ >= count_) return false;
        const auto needed = 1 + (size - 1) / block_bytes_;
        for (std::size_t i = 0; i < count_; ++i) {
            if (entries_[i].used && entries_[i].digest == digest && entries_[i].crc == crc &&
                entries_[i].size == size) {
                entries_[i].age = ++age_;
                return true;
            }
        }

        for (;;) {
            std::size_t selected = max_slots;
            std::size_t oldest = max_slots;
            for (std::size_t i = 0; i < count_; ++i) {
                if (!entries_[i].used && selected == max_slots) selected = i;
                if (entries_[i].used && (oldest == max_slots || entries_[i].age < entries_[oldest].age))
                    oldest = i;
            }
            std::size_t run = 0;
            for (std::size_t i = 0; i < count_; ++i) {
                run = owners_[i] == max_slots ? run + 1 : 0;
                if (run == needed && selected != max_slots) {
                    const auto first = i + 1 - needed;
                    std::copy_n(image, size, storage_ + first * block_bytes_);
                    entries_[selected] = {digest, crc, ++age_, first, needed, size, true};
                    for (std::size_t block = first; block <= i; ++block) owners_[block] = selected;
                    return true;
                }
            }
            if (oldest == max_slots) return false;
            const auto& entry = entries_[oldest];
            for (std::size_t block = entry.first_block; block < entry.first_block + entry.blocks; ++block)
                owners_[block] = max_slots;
            entries_[oldest] = {};
        }
    }

private:
    struct Entry {
        Digest digest{};
        uint32_t crc = 0;
        uint64_t age = 0;
        std::size_t first_block = 0;
        std::size_t blocks = 0;
        std::size_t size = 0;
        bool used = false;
    };
    std::array<Entry, max_slots> entries_{};
    uint8_t* storage_ = nullptr;
    std::size_t count_ = 0;
    std::size_t block_bytes_ = 0;
    uint64_t age_ = 0;
    std::array<std::size_t, max_slots> owners_{};
};
