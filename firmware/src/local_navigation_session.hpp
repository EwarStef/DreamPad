#pragma once

#include "health_protocol.hpp"
#include "cache_pin_protocol.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <limits>
#include <string_view>

class LocalNavigationSession {
public:
    enum class State { inactive, ready, pending, resync, resynced };
    enum class DisarmResult { invalid, busy, done };

    constexpr bool arm(std::string_view session, std::string_view transfer, std::string_view key)
    {
        if (state_ == State::ready && sequence_ == 0 && session == view(session_) &&
            transfer == view(source_transfer_) && key == view(source_key_)) return true;
        if ((state_ != State::inactive && state_ != State::resynced) || !PageCache::valid_token(session) ||
            session == "00000000000000000000000000000000" ||
            !PageCache::valid_token(transfer) || !PageCache::valid_key(key) ||
            session == std::string_view(last_session_.data(), last_session_.size())) return false;
        std::copy(session.begin(), session.end(), session_.begin());
        std::copy(transfer.begin(), transfer.end(), source_transfer_.begin());
        std::copy(key.begin(), key.end(), source_key_.begin());
        last_session_ = session_;
        sequence_ = 0;
        resync_page_ready_ = false;
        state_ = State::ready;
        return true;
    }

    constexpr bool begin(std::string_view source_transfer, std::string_view source_key,
                         std::string_view target_transfer, std::string_view target_key,
                         std::string_view action, std::string_view context)
    {
        const bool revision_required = action.starts_with("footer") || action.starts_with("page") ||
                                       action.starts_with("prof");
        if (state_ != State::ready || sequence_ == UINT64_MAX ||
            source_transfer != view(source_transfer_) || source_key != view(source_key_) ||
            !PageCache::valid_key(target_key) || target_transfer == source_transfer ||
            !cache_pin_protocol::Protocol::valid_action(action) ||
            (revision_required ? !PageCache::valid_token(context) : context != "-") ||
            !matches_transfer(target_transfer, sequence_ + 1))
            return false;
        ++sequence_;
        std::copy(target_transfer.begin(), target_transfer.end(), target_transfer_.begin());
        std::copy(target_key.begin(), target_key.end(), target_key_.begin());
        action_ = {};
        context_ = {};
        std::copy(action.begin(), action.end(), action_.begin());
        std::copy(context.begin(), context.end(), context_.begin());
        state_ = State::pending;
        return true;
    }

    constexpr bool next_transfer(std::array<char, 33>& transfer) const
    {
        if (state_ != State::ready || sequence_ == UINT64_MAX) return false;
        std::copy_n(session_.begin(), 16, transfer.begin());
        constexpr char hex[] = "0123456789abcdef";
        auto value = sequence_ + 1;
        for (std::size_t i = 0; i < 16; ++i) {
            transfer[31 - i] = hex[value & 15];
            value >>= 4;
        }
        transfer[32] = '\0';
        return true;
    }

    constexpr std::size_t event(std::string_view nonce, std::array<char, 512>& output) const
    {
        if (state_ != State::pending || !PageCache::valid_token(nonce)) return 0;
        std::size_t size = 0;
        const auto append = [&](std::string_view text) {
            if (text.size() > output.size() - size) return false;
            for (const char ch : text) output[size++] = ch;
            return true;
        };
        std::array<char, 20> digits{};
        auto value = sequence_;
        std::size_t first = digits.size();
        do {
            digits[--first] = static_cast<char>('0' + value % 10);
            value /= 10;
        } while (value);
        if (!append("DREAMPAD/1 LOCAL_CACHE_PAGE ") || !append(nonce) || !append(" ") ||
            !append(view(session_)) || !append(" ") ||
            !append(std::string_view(digits.data() + first, digits.size() - first)) || !append(" ") ||
            !append(view(source_transfer_)) || !append(" ") || !append(view(source_key_)) || !append(" ") ||
            !append(std::string_view(action_.data())) || !append(" ") ||
            !append(std::string_view(context_.data())) || !append(" ") ||
            !append(view(target_key_)) || !append(" ") || !append(view(target_transfer_)) || !append("\n"))
            return 0;
        return size;
    }

    constexpr bool confirm(std::string_view session, uint64_t sequence, std::string_view transfer,
                           std::string_view key)
    {
        if ((state_ != State::pending && state_ != State::ready) || session != view(session_) ||
            sequence != sequence_ || !sequence || transfer != view(target_transfer_) ||
            key != view(target_key_)) return false;
        if (state_ == State::pending) {
            source_transfer_ = target_transfer_;
            source_key_ = target_key_;
            state_ = State::ready;
        }
        return true;
    }

    constexpr bool acknowledge(std::string_view line, std::string_view nonce)
    {
        std::array<std::string_view, 7> fields{};
        if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
            fields[1] != "LOCAL_CACHE_ACK" || !PageCache::valid_token(nonce) || fields[2] != nonce ||
            fields[4].empty()) return false;
        uint64_t sequence = 0;
        if (!parse_sequence(fields[4], sequence)) return false;
        return confirm(fields[3], sequence, fields[5], fields[6]);
    }

    constexpr bool reject(std::string_view session, uint64_t sequence, std::string_view transfer)
    {
        if ((state_ != State::pending && state_ != State::resync) ||
            session != view(session_) || sequence != sequence_ ||
            transfer != view(target_transfer_)) return false;
        state_ = State::resync;
        return true;
    }

    constexpr bool reject_frame(std::string_view line, std::string_view nonce)
    {
        std::array<std::string_view, 6> fields{};
        uint64_t sequence = 0;
        if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
            fields[1] != "LOCAL_CACHE_REJECT" || !PageCache::valid_token(nonce) || fields[2] != nonce ||
            !parse_sequence(fields[4], sequence)) return false;
        return reject(fields[3], sequence, fields[5]);
    }

    constexpr bool resync_started()
    {
        if (state_ != State::resync) return false;
        resync_page_ready_ = false;
        return true;
    }

    constexpr bool resync_presented(std::string_view transfer, std::string_view key)
    {
        if (state_ != State::resync || !PageCache::valid_token(transfer) || !PageCache::valid_key(key))
            return false;
        std::copy(transfer.begin(), transfer.end(), source_transfer_.begin());
        std::copy(key.begin(), key.end(), source_key_.begin());
        resync_page_ready_ = true;
        return true;
    }

    constexpr bool acknowledge_resync(std::string_view line, std::string_view nonce)
    {
        std::array<std::string_view, 7> fields{};
        uint64_t sequence = 0;
        if ((state_ != State::resync && state_ != State::resynced) || !resync_page_ready_ ||
            !health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
            fields[1] != "LOCAL_CACHE_RESYNC_ACK" || !PageCache::valid_token(nonce) ||
            fields[2] != nonce || fields[3] != view(session_) ||
            !parse_sequence(fields[4], sequence) || sequence != sequence_ ||
            fields[5] != view(source_transfer_) || fields[6] != view(source_key_)) return false;
        state_ = State::resynced;
        return true;
    }

    constexpr bool disarm()
    {
        if (state_ == State::pending || state_ == State::resync) return false;
        disconnect();
        return true;
    }

    constexpr DisarmResult disarm_frame(std::string_view line, std::string_view nonce, bool request_queued = false)
    {
        std::array<std::string_view, 4> fields{};
        if (!health_protocol::split(line, fields) || fields[0] != "DREAMPAD/1" ||
            fields[1] != "LOCAL_CACHE_DISARM" || !PageCache::valid_token(nonce) ||
            fields[2] != nonce || fields[3] != view(last_session_) ||
            fields[3] == "00000000000000000000000000000000")
            return DisarmResult::invalid;
        if (request_queued || state_ == State::pending || state_ == State::resync)
            return DisarmResult::busy;
        if (state_ != State::inactive && fields[3] != view(session_))
            return DisarmResult::invalid;
        disconnect();
        return DisarmResult::done;
    }

    constexpr void disconnect()
    {
        state_ = State::inactive;
        session_ = {};
        source_transfer_ = {};
        source_key_ = {};
        target_transfer_ = {};
        target_key_ = {};
        action_ = {};
        context_ = {};
        sequence_ = 0;
        resync_page_ready_ = false;
    }

    constexpr State state() const { return state_; }
    constexpr uint64_t sequence() const { return sequence_; }
    constexpr bool accepts_source(std::string_view transfer, std::string_view key) const
    {
        return state_ == State::ready && transfer == view(source_transfer_) && key == view(source_key_);
    }

private:
    static constexpr bool parse_sequence(std::string_view text, uint64_t& result)
    {
        if (text.empty() || text[0] == '0') return false;
        uint64_t value = 0;
        for (const char digit : text) {
            if (digit < '0' || digit > '9') return false;
            const auto number = static_cast<uint64_t>(digit - '0');
            if (value > (std::numeric_limits<uint64_t>::max() - number) / 10) return false;
            value = value * 10 + number;
        }
        result = value;
        return true;
    }

    template <std::size_t N>
    static constexpr std::string_view view(const std::array<char, N>& value)
    {
        return {value.data(), value.size()};
    }

    constexpr bool matches_transfer(std::string_view transfer, uint64_t sequence) const
    {
        if (!PageCache::valid_token(transfer) || transfer.substr(0, 16) != view(session_).substr(0, 16))
            return false;
        constexpr char hex[] = "0123456789abcdef";
        for (std::size_t i = 0; i < 16; ++i) {
            if (transfer[31 - i] != hex[sequence & 15]) return false;
            sequence >>= 4;
        }
        return true;
    }

    State state_ = State::inactive;
    uint64_t sequence_ = 0;
    std::array<char, 32> session_{};
    std::array<char, 32> last_session_{};
    std::array<char, 32> source_transfer_{};
    std::array<char, 32> target_transfer_{};
    std::array<char, 64> source_key_{};
    std::array<char, 64> target_key_{};
    std::array<char, 9> action_{};
    std::array<char, 33> context_{};
    bool resync_page_ready_ = false;
};
