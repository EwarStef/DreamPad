#pragma once

#include "page_cache.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

class LocalActionQueue {
public:
    static constexpr std::size_t capacity = 16;
    enum class Kind { tile, long_press, footer };
    enum class Result { queued, full, stale, invalid, not_pending };

    struct Action {
        Kind kind{};
        std::size_t slot = 0;
        std::array<char, 33> footer_revision{};
    };

    // The local session is independent of the transport nonce, which can change on PONG.
    constexpr bool begin(std::string_view session, std::string_view transfer, std::string_view key)
    {
        if (state_ != State::idle || !PageCache::valid_token(session) || !PageCache::valid_token(transfer) ||
            !PageCache::valid_key(key))
            return false;
        std::copy(session.begin(), session.end(), session_.begin());
        std::copy(transfer.begin(), transfer.end(), transfer_.begin());
        std::copy(key.begin(), key.end(), key_.begin());
        state_ = State::pending;
        return true;
    }

    constexpr Result enqueue(
        std::string_view session, std::string_view transfer, Kind kind, std::size_t slot,
        std::string_view footer_revision = {})
    {
        if (state_ == State::idle) return Result::not_pending;
        if (!matches(session, transfer)) return Result::stale;
        if ((kind == Kind::footer && (slot >= 2 || !PageCache::valid_token(footer_revision))) ||
            ((kind == Kind::tile || kind == Kind::long_press) &&
             (slot >= ProfilePageProtocol::page_slots || !footer_revision.empty())) ||
            (kind != Kind::tile && kind != Kind::long_press && kind != Kind::footer))
            return Result::invalid;
        if (size_ == capacity) return Result::full;
        auto& action = actions_[(head_ + size_) % capacity];
        action = {};
        action.kind = kind;
        action.slot = slot;
        if (kind == Kind::footer)
            std::copy(footer_revision.begin(), footer_revision.end(), action.footer_revision.begin());
        ++size_;
        return Result::queued;
    }

    constexpr bool confirm(std::string_view session, std::string_view transfer, std::string_view key)
    {
        if (state_ != State::pending || !matches(session, transfer) ||
            key != std::string_view(key_.data(), key_.size())) return false;
        state_ = State::confirmed;
        return true;
    }

    constexpr const Action* front() const
    {
        return state_ == State::confirmed && size_ ? &actions_[head_] : nullptr;
    }

    constexpr bool pop()
    {
        if (!front()) return false;
        head_ = (head_ + 1) % capacity;
        --size_;
        return true;
    }

    constexpr bool finish()
    {
        if (state_ != State::confirmed || size_) return false;
        reset();
        return true;
    }

    constexpr std::size_t cancel()
    {
        const auto discarded = size_;
        reset();
        return discarded;
    }

private:
    enum class State { idle, pending, confirmed };

    constexpr bool matches(std::string_view session, std::string_view transfer) const
    {
        return session == std::string_view(session_.data(), session_.size()) &&
               transfer == std::string_view(transfer_.data(), transfer_.size());
    }

    constexpr void reset()
    {
        state_ = State::idle;
        size_ = head_ = 0;
        session_ = {};
        transfer_ = {};
        key_ = {};
        actions_ = {};
    }

    State state_ = State::idle;
    std::array<char, 32> session_{};
    std::array<char, 32> transfer_{};
    std::array<char, 64> key_{};
    std::array<Action, capacity> actions_{};
    std::size_t size_ = 0;
    std::size_t head_ = 0;
};
