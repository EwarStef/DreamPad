#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace local_page_reachability {

struct Cell {
    char kind = 0;
    std::array<uint8_t, 32> key{};
};

class Set {
public:
    Set(Cell* cells, std::size_t capacity) : cells_(cells), capacity_(capacity) {}

    bool clear()
    {
        if (!cells_ || !capacity_) return false;
        for (std::size_t i = 0; i < capacity_; ++i) cells_[i] = {};
        return true;
    }

    bool insert(char kind, const std::array<uint8_t, 32>& key)
    {
        if (!cells_ || !capacity_ || (kind != 'p' && kind != 'i')) return false;
        const auto initial = hash(kind, key) % capacity_;
        for (std::size_t offset = 0; offset < capacity_; ++offset) {
            auto& cell = cells_[(initial + offset) % capacity_];
            if (!cell.kind) {
                cell.kind = kind;
                cell.key = key;
                return true;
            }
            if (cell.kind == kind && cell.key == key) return true;
        }
        return false;
    }

    bool contains(char kind, const std::array<uint8_t, 32>& key) const
    {
        if (!cells_ || !capacity_) return false;
        const auto initial = hash(kind, key) % capacity_;
        for (std::size_t offset = 0; offset < capacity_; ++offset) {
            const auto& cell = cells_[(initial + offset) % capacity_];
            if (!cell.kind) return false;
            if (cell.kind == kind && cell.key == key) return true;
        }
        return false;
    }

private:
    static uint64_t hash(char kind, const std::array<uint8_t, 32>& key)
    {
        uint64_t value = 14695981039346656037ull;
        value = (value ^ static_cast<uint8_t>(kind)) * 1099511628211ull;
        for (const auto byte : key) value = (value ^ byte) * 1099511628211ull;
        return value;
    }
    Cell* cells_;
    std::size_t capacity_;
};
}
