#pragma once

#include "local_snapshot_sync.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <string_view>

namespace local_snapshot_wire {

constexpr std::size_t chunk_bytes = 160;

struct Reply {
    bool handled = false;
    bool replyable = false;
    std::string_view nonce;
    std::string_view transaction;
    local_snapshot_sync::Status status = local_snapshot_sync::Status::invalid;
    std::size_t position = 0;
    uint64_t generation = 0;
    std::array<char, 33> pending_revision{};
};

inline bool hex_token(std::string_view value, std::size_t length)
{
    if (value.size() != length) return false;
    for (const char c : value)
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    return true;
}

inline uint8_t hex_digit(char c)
{
    return static_cast<uint8_t>(c <= '9' ? c - '0' : c - 'a' + 10);
}

inline bool decimal(std::string_view value, std::size_t& number)
{
    if (value.empty() || value.size() > 10) return false;
    number = 0;
    for (char c : value) {
        if (c < '0' || c > '9' || number > (std::numeric_limits<std::size_t>::max() - (c - '0')) / 10)
            return false;
        number = number * 10 + static_cast<std::size_t>(c - '0');
    }
    return true;
}

inline bool kind(std::string_view value, local_snapshot_sync::Kind& result)
{
    if (value == "I") result = local_snapshot_sync::Kind::icon;
    else if (value == "P") result = local_snapshot_sync::Kind::page;
    else if (value == "M") result = local_snapshot_sync::Kind::manifest;
    else if (value == "J") result = local_snapshot_sync::Kind::journal;
    else return false;
    return true;
}

template <typename Session>
Reply consume(Session& session, std::string_view line)
{
    Reply reply;
    if (!line.starts_with("DREAMPAD/1 SNAP_")) return reply;
    reply.handled = true;
    std::array<std::string_view, 7> fields{};
    std::size_t count = 0, start = 0;
    while (start < line.size()) {
        if (count == fields.size()) return reply;
        const auto end = line.find(' ', start);
        fields[count++] = line.substr(start, end == std::string_view::npos ? line.size() - start : end - start);
        if (fields[count - 1].empty()) return reply;
        if (end == std::string_view::npos) break;
        start = end + 1;
        if (start == line.size()) return reply;
    }
    if (count < 4 || !hex_token(fields[2], 32) || !hex_token(fields[3], 32)) return reply;
    reply.replyable = true;
    reply.nonce = fields[2];
    reply.transaction = fields[3];
    const auto command = fields[1];
    if ((command == "SNAP_QUERY" && count == 6) || (command == "SNAP_BEGIN" && count == 7)) {
        local_snapshot_sync::Kind object_kind;
        if (!kind(fields[4], object_kind) || !hex_token(fields[5], 64)) return reply;
        std::array<uint8_t, 32> key{};
        for (std::size_t i = 0; i < key.size(); ++i)
            key[i] = static_cast<uint8_t>((hex_digit(fields[5][i * 2]) << 4) | hex_digit(fields[5][i * 2 + 1]));
        if (command == "SNAP_QUERY") {
            reply.status = session.query(reply.nonce, object_kind, key);
        } else {
            std::size_t size = 0;
            if (!decimal(fields[6], size)) return reply;
            reply.status = session.begin(reply.nonce, reply.transaction, object_kind, key, size);
        }
    } else if (command == "SNAP_PENDING" && count == 4) {
        std::array<uint8_t, 16> revision{};
        reply.status = session.pending(reply.nonce, revision);
        if (reply.status == local_snapshot_sync::Status::pending) {
            constexpr char digits[] = "0123456789abcdef";
            for (std::size_t i = 0; i < revision.size(); ++i) {
                reply.pending_revision[i * 2] = digits[revision[i] >> 4];
                reply.pending_revision[i * 2 + 1] = digits[revision[i] & 15];
            }
        }
    } else if (command == "SNAP_DROP" && count == 5 && hex_token(fields[4], 32)) {
        std::array<uint8_t, 16> revision{};
        for (std::size_t i = 0; i < revision.size(); ++i)
            revision[i] = static_cast<uint8_t>((hex_digit(fields[4][i * 2]) << 4) | hex_digit(fields[4][i * 2 + 1]));
        reply.status = session.abandon(reply.nonce, revision);
    } else if (command == "SNAP_DATA" && count == 6) {
        std::size_t offset = 0;
        const auto hex = fields[5];
        if (!decimal(fields[4], offset) || hex.empty() || hex.size() > chunk_bytes * 2 ||
            hex.size() % 2 || !hex_token(hex, hex.size())) return reply;
        std::array<uint8_t, chunk_bytes> bytes{};
        const auto size = hex.size() / 2;
        for (std::size_t i = 0; i < size; ++i)
            bytes[i] = static_cast<uint8_t>((hex_digit(hex[i * 2]) << 4) | hex_digit(hex[i * 2 + 1]));
        reply.status = session.append(reply.nonce, reply.transaction, offset, bytes.data(), size);
        if (reply.status == local_snapshot_sync::Status::ready) reply.position = offset + size;
    } else if (command == "SNAP_FINISH" && count == 4) {
        reply.status = session.finish(reply.nonce, reply.transaction, reply.generation);
    } else if (command == "SNAP_ABORT" && count == 4) {
        reply.status = session.abort(reply.nonce, reply.transaction);
    }
    return reply;
}
}
