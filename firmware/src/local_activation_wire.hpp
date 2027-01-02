#pragma once

#include "local_page_activation.hpp"
#include "page_cache.hpp"

#include <array>
#include <cinttypes>
#include <cstdio>
#include <limits>
#include <string_view>

namespace local_activation_wire {

inline bool token(std::string_view value)
{
    if (value.size() != 32) return false;
    for (const char ch : value)
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
    return true;
}

inline bool decimal(std::string_view value, uint64_t& number)
{
    if (value.empty() || value.size() > 20 || (value.size() > 1 && value.front() == '0')) return false;
    number = 0;
    for (const char ch : value) {
        if (ch < '0' || ch > '9' || number > (std::numeric_limits<uint64_t>::max() - (ch - '0')) / 10)
            return false;
        number = number * 10 + static_cast<uint64_t>(ch - '0');
    }
    return true;
}

struct ArmRequest {
    std::array<char, 32> session{};
    std::array<char, 32> revision{};
    std::array<char, 32> displayed_transfer{};
    local_page_activation::Identifier profile{};
    uint64_t generation = 0;
    std::size_t profile_ordinal = 0;
    std::size_t page_count = 0;
};

struct PrefetchTarget {
    std::size_t profile_ordinal = 0;
    std::size_t page_index = 0;
};

struct PrefetchPlan {
    std::array<char, 32> session{};
    std::array<char, 32> revision{};
    std::array<char, 32> displayed_transfer{};
    std::array<char, 32> plan_id{};
    uint64_t generation = 0;
    std::array<PrefetchTarget, PageCache::capacity> targets{};
    std::size_t count = 0;
};

inline bool prefetch_plan(std::string_view line, std::string_view transport_nonce, PrefetchPlan& output)
{
    output = {};
    constexpr std::string_view prefix = "DREAMPAD/1 LOCAL_PLAN ";
    if (!token(transport_nonce) || !line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    std::array<std::string_view, 7 + PageCache::capacity> fields{};
    std::size_t field_count = 0;
    while (!line.empty()) {
        if (field_count == fields.size()) return false;
        const auto separator = line.find(' ');
        fields[field_count++] = line.substr(0, separator);
        if (separator == std::string_view::npos) break;
        line.remove_prefix(separator + 1);
        if (line.empty()) return false;
    }
    uint64_t generation = 0, count = 0;
    if (field_count < 7 || fields[0] != transport_nonce || !token(fields[1]) || !token(fields[2]) ||
        !token(fields[4]) || !token(fields[5]) || fields[1] == "00000000000000000000000000000000" ||
        fields[2] == "00000000000000000000000000000000" ||
        !decimal(fields[3], generation) || !generation || !decimal(fields[6], count) ||
        count > PageCache::capacity || field_count != 7 + count)
        return false;
    for (std::size_t i = 0; i < count; ++i) {
        const auto field = fields[7 + i];
        const auto separator = field.find(':');
        uint64_t profile = 0, index = 0;
        if (separator == std::string_view::npos || !decimal(field.substr(0, separator), profile) ||
            !decimal(field.substr(separator + 1), index) || profile >= 4096 || index >= 10000)
            return false;
        for (std::size_t j = 0; j < i; ++j)
            if (output.targets[j].profile_ordinal == profile && output.targets[j].page_index == index)
                return false;
        output.targets[i] = {static_cast<std::size_t>(profile), static_cast<std::size_t>(index)};
    }
    std::copy(fields[1].begin(), fields[1].end(), output.session.begin());
    std::copy(fields[2].begin(), fields[2].end(), output.revision.begin());
    std::copy(fields[4].begin(), fields[4].end(), output.displayed_transfer.begin());
    std::copy(fields[5].begin(), fields[5].end(), output.plan_id.begin());
    output.generation = generation;
    output.count = static_cast<std::size_t>(count);
    return true;
}

inline bool disarm_request(std::string_view line, std::string_view transport_nonce,
                           std::string_view& session)
{
    session = {};
    constexpr std::string_view prefix = "DREAMPAD/1 LOCAL_DISARM ";
    if (!token(transport_nonce) || !line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    const auto separator = line.find(' ');
    if (separator == std::string_view::npos || line.substr(0, separator) != transport_nonce)
        return false;
    const auto candidate = line.substr(separator + 1);
    if (!token(candidate) || candidate == "00000000000000000000000000000000") return false;
    session = candidate;
    return true;
}

inline bool arm_request(std::string_view line, std::string_view transport_nonce, ArmRequest& output)
{
    output = {};
    constexpr std::string_view prefix = "DREAMPAD/1 LOCAL_ARM ";
    if (!token(transport_nonce) || !line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    std::array<std::string_view, 8> fields{};
    for (std::size_t i = 0; i < fields.size(); ++i) {
        const auto separator = line.find(' ');
        if (i + 1 == fields.size()) {
            if (separator != std::string_view::npos) return false;
            fields[i] = line;
        } else {
            if (separator == std::string_view::npos) return false;
            fields[i] = line.substr(0, separator);
            line.remove_prefix(separator + 1);
        }
    }
    uint64_t generation = 0, ordinal = 0, count = 0;
    const auto profile_hex = fields[6];
    if (fields[0] != transport_nonce || !token(fields[1]) || !token(fields[2]) || !token(fields[7]) ||
        fields[1] == "00000000000000000000000000000000" ||
        fields[2] == "00000000000000000000000000000000" ||
        !decimal(fields[3], generation) || !generation ||
        !decimal(fields[4], ordinal) || ordinal >= 4096 ||
        !decimal(fields[5], count) || !count || count > 10000 ||
        profile_hex.empty() || profile_hex.size() > 2 * local_page_activation::max_id_bytes ||
        profile_hex.size() % 2)
        return false;
    auto digit = [](char value) -> int {
        if (value >= '0' && value <= '9') return value - '0';
        if (value >= 'a' && value <= 'f') return value - 'a' + 10;
        return -1;
    };
    for (std::size_t i = 0; i < profile_hex.size(); i += 2) {
        const int high = digit(profile_hex[i]), low = digit(profile_hex[i + 1]);
        if (high < 0 || low < 0) return false;
        output.profile.bytes[i / 2] = static_cast<char>((high << 4) | low);
    }
    output.profile.size = profile_hex.size() / 2;
    std::copy(fields[1].begin(), fields[1].end(), output.session.begin());
    std::copy(fields[2].begin(), fields[2].end(), output.revision.begin());
    std::copy(fields[7].begin(), fields[7].end(), output.displayed_transfer.begin());
    output.generation = generation;
    output.profile_ordinal = static_cast<std::size_t>(ordinal);
    output.page_count = static_cast<std::size_t>(count);
    return true;
}

inline bool event_frame(const local_page_activation::Event& event, std::string_view transport_nonce,
                        std::array<char, 256>& output, std::size_t& size)
{
    size = 0;
    const std::string_view session(event.nonce.data(), event.nonce.size());
    const std::string_view revision(event.revision.data(), event.revision.size());
    const std::string_view transfer(event.transfer.data(), event.transfer.size());
    if (!token(transport_nonce) || !token(session) || !token(revision) || !token(transfer) ||
        !event.sequence || !event.generation || event.profile_ordinal >= 4096 || event.page_index >= 10000)
        return false;
    const int written = std::snprintf(output.data(), output.size(),
        "DREAMPAD/1 LOCAL_PAGE %.*s %.*s %.*s %" PRIu64 " %" PRIu64 " %.*s %u %u\n",
        static_cast<int>(transport_nonce.size()), transport_nonce.data(),
        static_cast<int>(session.size()), session.data(), static_cast<int>(revision.size()), revision.data(),
        event.generation, event.sequence, static_cast<int>(transfer.size()), transfer.data(),
        static_cast<unsigned>(event.profile_ordinal), static_cast<unsigned>(event.page_index));
    if (written <= 0 || static_cast<std::size_t>(written) >= output.size()) return false;
    size = static_cast<std::size_t>(written);
    return true;
}

inline local_page_activation::Result acknowledge(
    local_page_activation::Coordinator& coordinator, std::string_view line, std::string_view transport_nonce)
{
    using local_page_activation::Result;
    constexpr std::string_view prefix = "DREAMPAD/1 LOCAL_ACK ";
    if (!token(transport_nonce) || !line.starts_with(prefix)) return Result::invalid;
    line.remove_prefix(prefix.size());
    const auto first = line.find(' ');
    if (first == std::string_view::npos || line.substr(0, first) != transport_nonce) return Result::stale;
    line.remove_prefix(first + 1);
    const auto second = line.find(' ');
    if (second == std::string_view::npos) return Result::invalid;
    const auto session = line.substr(0, second);
    uint64_t sequence = 0;
    if (!token(session) || !decimal(line.substr(second + 1), sequence) || !sequence ||
        sequence > static_cast<uint64_t>(std::numeric_limits<int64_t>::max())) return Result::invalid;
    return coordinator.acknowledge(session, sequence);
}
}
