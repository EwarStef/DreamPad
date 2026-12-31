#pragma once

#include <cstdint>

namespace health_format {

constexpr uint64_t decimal_gb_hundredths(uint32_t mib)
{
    return (uint64_t{mib} * 1048576 * 100 + 500000000) / 1000000000;
}

}
