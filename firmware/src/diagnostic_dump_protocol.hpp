#pragma once

#include "diagnostic_dump_codec.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <span>
#include <string_view>

namespace diagnostic_dump {

enum class RequestKind { other, invalid, open, get, finish };

struct Request {
    RequestKind kind = RequestKind::other;
    std::string_view transfer{};
    unsigned record = 0;
    unsigned part = 0;
};

constexpr bool parse_number(std::string_view text, unsigned limit, unsigned& result)
{
    if (text.empty() || text.size() > 3 || (text.size() > 1 && text[0] == '0')) return false;
    unsigned value = 0;
    for (const char digit : text) {
        if (digit < '0' || digit > '9') return false;
        value = value * 10 + static_cast<unsigned>(digit - '0');
    }
    if (value >= limit) return false;
    result = value;
    return true;
}

constexpr Request parse_request(std::string_view line)
{
    constexpr std::string_view prefix = "DREAMPAD/1 DUMP_";
    if (!line.starts_with(prefix)) return {};
    line.remove_prefix(prefix.size());
    Request result{RequestKind::invalid};
    if (line.starts_with("OPEN ")) {
        result.kind = RequestKind::open;
        line.remove_prefix(5);
    } else if (line.starts_with("GET ")) {
        result.kind = RequestKind::get;
        line.remove_prefix(4);
    } else if (line.starts_with("FINISH ")) {
        result.kind = RequestKind::finish;
        line.remove_prefix(7);
    } else {
        return result;
    }
    if (line.size() < 32 || !PageCache::valid_token(line.substr(0, 32))) {
        result.kind = RequestKind::invalid;
        return result;
    }
    result.transfer = line.substr(0, 32);
    line.remove_prefix(32);
    if (result.kind != RequestKind::get) {
        if (!line.empty()) result.kind = RequestKind::invalid;
        return result;
    }
    if (line.empty() || line[0] != ' ') {
        result.kind = RequestKind::invalid;
        return result;
    }
    line.remove_prefix(1);
    const auto separator = line.find(' ');
    if (separator == std::string_view::npos ||
        !parse_number(line.substr(0, separator), max_records, result.record) ||
        !parse_number(line.substr(separator + 1), max_parts, result.part))
        result.kind = RequestKind::invalid;
    return result;
}

enum class Reply { other, ready, error };

enum class Enqueue { accepted, duplicate, busy, invalid };

class PendingRequest {
public:
    constexpr Enqueue add(std::string_view line)
    {
        const auto request = parse_request(line);
        if (request.kind == RequestKind::invalid || request.kind == RequestKind::other ||
            line.size() > data_.size()) return Enqueue::invalid;
        if (size_) return line == value() ? Enqueue::duplicate : Enqueue::busy;
        std::copy(line.begin(), line.end(), data_.begin());
        size_ = line.size();
        return Enqueue::accepted;
    }

    constexpr std::string_view value() const { return {data_.data(), size_}; }
    constexpr void clear() { size_ = 0; }

private:
    std::array<char, 96> data_{};
    std::size_t size_ = 0;
};

// Snapshot owns stable data until release(); failed capture() must release its resources.
template <typename Snapshot>
class Server {
public:
    static constexpr uint64_t idle_timeout_ms = 30000;
    static constexpr std::size_t max_record_bytes = max_parts * max_part_bytes;

    explicit constexpr Server(Snapshot& snapshot) : snapshot_(snapshot) {}

    constexpr void reset()
    {
        if (active_) snapshot_.release();
        active_ = false;
        finished_ = false;
    }

    constexpr void expire(uint64_t now)
    {
        if (active_ && now >= last_request_ && now - last_request_ >= idle_timeout_ms)
            reset();
    }

    constexpr Reply handle(std::string_view line, uint64_t now, Frame& output)
    {
        const auto request = parse_request(line);
        if (request.kind == RequestKind::other) return Reply::other;
        expire(now);
        if (request.kind == RequestKind::invalid) return Reply::error;
        const bool same = active_ && request.transfer == std::string_view(transfer_.data(), transfer_.size());
        if (request.kind == RequestKind::open) {
            if (active_ && !same && !finished_)
                return error(output, request, "busy");
            if (!same) {
                reset();
                if (!snapshot_.capture())
                    return error(output, request, "no-memory");
                const auto count = snapshot_.count();
                if (!count || count > max_records) {
                    snapshot_.release();
                    return error(output, request, "serialization");
                }
                std::copy(request.transfer.begin(), request.transfer.end(), transfer_.begin());
                active_ = true;
                finished_ = false;
            }
            last_request_ = now;
            return result(encode_meta(output, request.transfer, static_cast<unsigned>(snapshot_.count())));
        }
        if (!same) return error(output, request, "expired");
        last_request_ = now;
        if (request.kind == RequestKind::finish) {
            finished_ = true;
            return result(encode_end(output, request.transfer));
        }
        if (request.record >= snapshot_.count())
            return error(output, request, "invalid-request");
        std::size_t length = 0;
        if (!snapshot_.read(request.record, record_, length) || !length || length > record_.size())
            return error(output, request, "serialization");
        const auto parts = (length + max_part_bytes - 1) / max_part_bytes;
        if (request.part >= parts)
            return error(output, request, "invalid-request");
        const auto offset = request.part * max_part_bytes;
        const auto size = std::min(max_part_bytes, length - offset);
        return result(encode_part(output, request.transfer, request.record, request.part,
                                  static_cast<unsigned>(parts),
                                  std::span<const uint8_t>(record_.data() + offset, size)));
    }

private:
    static constexpr Reply result(bool success) { return success ? Reply::ready : Reply::error; }

    static constexpr Reply error(Frame& output, const Request& request, std::string_view reason)
    {
        const auto action = request.kind == RequestKind::open ? "open" :
                            request.kind == RequestKind::finish ? "finish" : "get";
        return result(encode_error(output, request.transfer, action, reason, request.record, request.part));
    }

    Snapshot& snapshot_;
    std::array<char, 32> transfer_{};
    std::array<uint8_t, max_record_bytes> record_{};
    uint64_t last_request_ = 0;
    bool active_ = false;
    bool finished_ = false;
};
}
