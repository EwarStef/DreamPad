#pragma once

#include "icon_crc32.hpp"
#include "page_cache.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <string_view>

namespace diagnostic_dump {
inline constexpr std::size_t max_records = 512;
inline constexpr std::size_t max_parts = 8;
inline constexpr std::size_t max_part_bytes = 256;

struct Frame {
    std::array<uint8_t, 1024> bytes{};
    std::size_t size = 0;
};

namespace detail {
constexpr bool byte(Frame& frame, uint8_t value)
{
    if (frame.size == frame.bytes.size()) return false;
    frame.bytes[frame.size++] = value;
    return true;
}

constexpr bool text(Frame& frame, std::string_view value)
{
    for (const char ch : value) {
        if (!byte(frame, static_cast<uint8_t>(ch))) return false;
    }
    return true;
}

constexpr bool number(Frame& frame, unsigned value)
{
    std::array<char, 10> digits{};
    std::size_t count = 0;
    do {
        digits[count++] = static_cast<char>('0' + value % 10);
        value /= 10;
    } while (value);
    while (count) {
        if (!byte(frame, static_cast<uint8_t>(digits[--count]))) return false;
    }
    return true;
}

constexpr bool checksum(Frame& frame, uint32_t value)
{
    constexpr std::string_view digits = "0123456789ABCDEF";
    for (int shift = 28; shift >= 0; shift -= 4) {
        if (!byte(frame, static_cast<uint8_t>(digits[(value >> shift) & 15]))) return false;
    }
    return true;
}
}

constexpr bool encode_meta(Frame& output, std::string_view transfer, unsigned records)
{
    if (!PageCache::valid_token(transfer) || !records || records > max_records) return false;
    Frame canonical{};
    if (!detail::text(canonical, "META ") || !detail::text(canonical, transfer) ||
        !detail::text(canonical, " ") || !detail::number(canonical, records)) return false;
    const auto crc = icon_crc32(canonical.bytes.data(), canonical.size);
    Frame result{};
    if (!detail::text(result, "DREAMPAD/1 DUMP_META ") || !detail::text(result, transfer) ||
        !detail::text(result, " ") || !detail::number(result, records) ||
        !detail::text(result, " ") || !detail::checksum(result, crc) ||
        !detail::text(result, "\n")) return false;
    output = result;
    return true;
}

constexpr bool encode_end(Frame& output, std::string_view transfer)
{
    if (!PageCache::valid_token(transfer)) return false;
    Frame canonical{};
    if (!detail::text(canonical, "END ") || !detail::text(canonical, transfer)) return false;
    const auto crc = icon_crc32(canonical.bytes.data(), canonical.size);
    Frame result{};
    if (!detail::text(result, "DREAMPAD/1 DUMP_END ") || !detail::text(result, transfer) ||
        !detail::text(result, " ") || !detail::checksum(result, crc) ||
        !detail::text(result, "\n")) return false;
    output = result;
    return true;
}

constexpr bool encode_error_fields(Frame& frame, std::string_view transfer, std::string_view request,
                                   std::string_view reason, unsigned record, unsigned part)
{
    if (!detail::text(frame, transfer) || !detail::text(frame, " ") ||
        !detail::text(frame, request)) return false;
    if (request == "get" &&
        (!detail::text(frame, "-") || !detail::number(frame, record) ||
         !detail::text(frame, "-") || !detail::number(frame, part))) return false;
    return detail::text(frame, " ") && detail::text(frame, reason);
}

constexpr bool encode_error(Frame& output, std::string_view transfer, std::string_view request,
                            std::string_view reason, unsigned record = 0, unsigned part = 0)
{
    if (!PageCache::valid_token(transfer) ||
        (request != "open" && request != "get" && request != "finish") ||
        (request == "get" && (record >= max_records || part >= max_parts)) ||
        (reason != "busy" && reason != "no-memory" && reason != "expired" &&
         reason != "invalid-request" && reason != "serialization")) return false;
    Frame canonical{};
    if (!detail::text(canonical, "ERROR ") ||
        !encode_error_fields(canonical, transfer, request, reason, record, part)) return false;
    const auto crc = icon_crc32(canonical.bytes.data(), canonical.size);
    Frame result{};
    if (!detail::text(result, "DREAMPAD/1 DUMP_ERROR ") ||
        !encode_error_fields(result, transfer, request, reason, record, part) ||
        !detail::text(result, " ") || !detail::checksum(result, crc) ||
        !detail::text(result, "\n")) return false;
    output = result;
    return true;
}

constexpr bool encode_part(Frame& output, std::string_view transfer, unsigned record,
                           unsigned part, unsigned parts, std::span<const uint8_t> payload)
{
    if (!PageCache::valid_token(transfer) || record >= max_records || !parts ||
        parts > max_parts || part >= parts || payload.empty() || payload.size() > max_part_bytes)
        return false;
    Frame canonical{};
    if (!detail::text(canonical, "PART ") || !detail::text(canonical, transfer) ||
        !detail::text(canonical, " ") || !detail::number(canonical, record) ||
        !detail::text(canonical, " ") || !detail::number(canonical, part) ||
        !detail::text(canonical, " ") || !detail::number(canonical, parts) ||
        !detail::text(canonical, " ")) return false;
    for (const auto value : payload) {
        if (!detail::byte(canonical, value)) return false;
    }
    const auto crc = icon_crc32(canonical.bytes.data(), canonical.size);
    Frame result{};
    if (!detail::text(result, "DREAMPAD/1 DUMP_PART ") || !detail::text(result, transfer) ||
        !detail::text(result, " ") || !detail::number(result, record) ||
        !detail::text(result, " ") || !detail::number(result, part) ||
        !detail::text(result, " ") || !detail::number(result, parts) ||
        !detail::text(result, " ") || !detail::checksum(result, crc) ||
        !detail::text(result, " ")) return false;
    constexpr std::string_view hex = "0123456789abcdef";
    for (const auto value : payload) {
        if (!detail::byte(result, static_cast<uint8_t>(hex[value >> 4])) ||
            !detail::byte(result, static_cast<uint8_t>(hex[value & 15]))) return false;
    }
    if (!detail::text(result, "\n")) return false;
    output = result;
    return true;
}
}
