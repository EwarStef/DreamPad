#pragma once

#include "icon_cache.hpp"

#include <cstddef>
#include <cstdint>

namespace esp_panel::board {
class Board;
}

class SdIconCache {
public:
    bool initialize(esp_panel::board::Board& board);
    bool read(const IconCache::Digest& digest, uint32_t crc, uint8_t* output, std::size_t size);
    void put(const IconCache::Digest& digest, const uint8_t* pixels, std::size_t size);
    bool available() const { return available_; }

private:
    bool available_ = false;
    std::size_t entries_ = 0;
    bool limit_reported_ = false;
};
