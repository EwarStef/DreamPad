#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <string_view>

namespace health_protocol {

struct Sample {
    uint32_t enabled = 0, valid = 0, cpu = 0, ram_used = 0, ram_total = 0;
    uint32_t gpu_used = 0, gpu_total = 0, receive = 0, transmit = 0, disks = 0;
    std::string_view transfer;
};

struct Disk {
    std::string_view transfer;
    std::array<char, 129> mount{};
    uint32_t index = 0, used = 0, total = 0;
};

struct DeviceOptions {
    std::string_view transfer;
    uint32_t enabled = 0;
};

inline constexpr bool decimal(std::string_view text, uint32_t& result)
{
    if (text.empty()) return false;
    result = 0;
    for (const char digit : text) {
        if (digit < '0' || digit > '9') return false;
        const auto value = static_cast<uint32_t>(digit - '0');
        if (result > (std::numeric_limits<uint32_t>::max() - value) / 10) return false;
        result = result * 10 + value;
    }
    return true;
}

template <std::size_t N>
constexpr bool split(std::string_view line, std::array<std::string_view, N>& fields)
{
    for (std::size_t i = 0; i < N; ++i) {
        const auto end = line.find(' ');
        if ((i + 1 == N) != (end == std::string_view::npos)) return false;
        fields[i] = line.substr(0, end);
        if (fields[i].empty()) return false;
        if (end != std::string_view::npos) line.remove_prefix(end + 1);
    }
    return true;
}

inline constexpr bool device_options(std::string_view line, std::string_view nonce, DeviceOptions& out)
{
    std::array<std::string_view, 5> fields{};
    DeviceOptions value{};
    if (!split(line, fields) || fields[0] != "DREAMPAD/1" || fields[1] != "DEVICE_HEALTH" ||
        fields[2] != nonce || fields[3].size() != 32 || !decimal(fields[4], value.enabled) ||
        value.enabled > 7) return false;
    value.transfer = fields[3];
    out = value;
    return true;
}

inline constexpr bool sample(std::string_view line, std::string_view nonce, Sample& out)
{
    std::array<std::string_view, 14> f{};
    Sample value{};
    if (!split(line, f) || f[0] != "DREAMPAD/1" || f[1] != "HEALTH" || f[2] != nonce ||
        f[3].size() != 32 || !decimal(f[4], value.enabled) || !decimal(f[5], value.valid) ||
        !decimal(f[6], value.cpu) || !decimal(f[7], value.ram_used) || !decimal(f[8], value.ram_total) ||
        !decimal(f[9], value.gpu_used) || !decimal(f[10], value.gpu_total) ||
        !decimal(f[11], value.receive) || !decimal(f[12], value.transmit) || !decimal(f[13], value.disks) ||
        value.enabled > 31 || (value.valid & ~value.enabled) || value.cpu > 1000 ||
        value.ram_used > value.ram_total || value.gpu_used > value.gpu_total || value.disks > 64 ||
        (!(value.valid & 16) && value.disks != 0)) return false;
    value.transfer = f[3];
    out = value;
    return true;
}

inline constexpr bool disk(std::string_view line, std::string_view nonce, Disk& out)
{
    std::array<std::string_view, 8> f{};
    Disk value{};
    if (!split(line, f) || f[0] != "DREAMPAD/1" || f[1] != "HDISK" || f[2] != nonce ||
        f[3].size() != 32 || !decimal(f[4], value.index) || value.index >= 64 ||
        f[5].empty() || f[5].size() > 256 || f[5].size() % 2 != 0 ||
        !decimal(f[6], value.used) || !decimal(f[7], value.total) || value.used > value.total) return false;
    const auto hex = [](char c) -> int {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        return -1;
    };
    for (std::size_t i = 0; i < f[5].size(); i += 2) {
        const int hi = hex(f[5][i]), lo = hex(f[5][i + 1]);
        if (hi < 0 || lo < 0) return false;
        const int byte = hi * 16 + lo;
        if (byte < 32 || byte == 127) return false;
        value.mount[i / 2] = static_cast<char>(byte);
    }
    value.transfer = f[3];
    out = value;
    return true;
}

}
