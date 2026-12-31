#pragma once

#include <array>
#include <cstdint>

// Ordering guard only: callers must authenticate events and provide a session-bound ID.
class PairingConfirmation {
public:
    enum class State { idle, handshaking, confirming, ready_to_persist, persisting, persisted_locally, failed };
    using SessionId = std::array<uint8_t, 32>;

    constexpr bool start(uint64_t now_ms, uint64_t timeout_ms)
    {
        if (state_ != State::idle) return fail();
        if (timeout_ms == 0) return false;
        started_ms_ = last_ms_ = now_ms;
        timeout_ms_ = timeout_ms;
        state_ = State::handshaking;
        return true;
    }

    constexpr bool handshake_complete(uint64_t now_ms, const SessionId& session)
    {
        if (!check_time(now_ms)) return false;
        if (state_ != State::handshaking) return fail();
        bool nonzero = false;
        for (auto byte : session) nonzero = nonzero || byte != 0;
        if (!nonzero) return fail();
        session_ = session;
        state_ = State::confirming;
        return true;
    }

    constexpr bool confirm_device(uint64_t now_ms, const SessionId& session)
    {
        if (!check_session(now_ms, session)) return false;
        if (state_ != State::confirming || device_confirmed_) return fail();
        device_confirmed_ = true;
        update_state();
        return true;
    }

    constexpr bool confirm_peer(uint64_t now_ms, const SessionId& session)
    {
        if (!check_session(now_ms, session)) return false;
        if (state_ != State::confirming || peer_confirmed_) return fail();
        peer_confirmed_ = true;
        update_state();
        return true;
    }

    constexpr bool check_time(uint64_t now_ms)
    {
        if (state_ == State::idle || state_ == State::failed ||
            state_ == State::persisted_locally) return false;
        if (now_ms < last_ms_ || now_ms - started_ms_ >= timeout_ms_) return fail();
        last_ms_ = now_ms;
        return true;
    }

    constexpr void cancel()
    {
        if (state_ != State::persisted_locally) state_ = State::failed;
    }
    constexpr void reset() { *this = PairingConfirmation{}; }

    // State is diagnostic only; persistence must use begin_persistence().
    constexpr State state(uint64_t now_ms)
    {
        if (state_ != State::idle && state_ != State::failed && state_ != State::persisted_locally) {
            check_time(now_ms);
        }
        return state_;
    }

    constexpr bool ready_to_persist(uint64_t now_ms, const SessionId& session)
    {
        return check_session(now_ms, session) && state_ == State::ready_to_persist;
    }

    constexpr bool begin_persistence(uint64_t now_ms, const SessionId& session)
    {
        if (!check_session(now_ms, session)) return false;
        if (state_ != State::ready_to_persist) return fail();
        state_ = State::persisting;
        return true;
    }

    constexpr bool finish_persistence(uint64_t now_ms, const SessionId& session, bool succeeded)
    {
        if (!check_session(now_ms, session)) return false;
        if (state_ != State::persisting || !succeeded) return fail();
        state_ = State::persisted_locally;
        return true;
    }

private:
    constexpr bool check_session(uint64_t now_ms, const SessionId& session)
    {
        if (!check_time(now_ms)) return false;
        if ((state_ != State::confirming && state_ != State::ready_to_persist &&
             state_ != State::persisting) ||
            session_ != session) return fail();
        return true;
    }

    constexpr bool fail()
    {
        state_ = State::failed;
        return false;
    }

    constexpr void update_state()
    {
        if (device_confirmed_ && peer_confirmed_) state_ = State::ready_to_persist;
    }

    State state_ = State::idle;
    uint64_t started_ms_ = 0;
    uint64_t last_ms_ = 0;
    uint64_t timeout_ms_ = 0;
    SessionId session_{};
    bool device_confirmed_ = false;
    bool peer_confirmed_ = false;
};
