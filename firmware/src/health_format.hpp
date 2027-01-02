#pragma once

#include <cstdint>

namespace health_format {

enum class DiskRow { keep_until_detail, hide, empty, unavailable };

constexpr DiskRow disk_row(uint32_t index, bool enabled, bool valid, uint32_t rows, bool had_rows)
{
    if (!enabled) return DiskRow::hide;
    if (index == 0 && (!valid || !rows)) return valid ? DiskRow::empty : DiskRow::unavailable;
    if (!valid || index >= rows || (index == 0 && !had_rows)) return DiskRow::hide;
    return DiskRow::keep_until_detail;
}

constexpr uint64_t decimal_gb_hundredths(uint32_t mib)
{
    return (uint64_t{mib} * 1048576 * 100 + 500000000) / 1000000000;
}

}
