#pragma once

#include <cstddef>
#include <cstdint>

constexpr uint32_t icon_crc32(const uint8_t* data, std::size_t size)
{
    uint32_t crc = 0xffffffff;
    for (std::size_t i = 0; i < size; ++i) {
        crc ^= data[i];
        for (int bit = 0; bit < 8; ++bit) {
            crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
        }
    }
    return crc ^ 0xffffffff;
}
