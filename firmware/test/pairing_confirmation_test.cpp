#include "../src/pairing_confirmation.hpp"

using State = PairingConfirmation::State;
using SessionId = PairingConfirmation::SessionId;
constexpr SessionId kSession{1};
constexpr SessionId kOtherSession{2};

constexpr bool both_confirmation_orders()
{
    PairingConfirmation first;
    if (!first.start(100, 50) || !first.handshake_complete(101, kSession) ||
        !first.confirm_device(102, kSession) || first.state(102) != State::confirming ||
        !first.confirm_peer(103, kSession) || !first.ready_to_persist(103, kSession) ||
        !first.ready_to_persist(149, kSession) || first.ready_to_persist(150, kSession) ||
        first.state(150) != State::failed) {
        return false;
    }
    PairingConfirmation second;
    return second.start(0, 10) && second.handshake_complete(1, kSession) &&
        second.confirm_peer(2, kSession) && second.state(2) == State::confirming &&
        second.confirm_device(3, kSession) && second.ready_to_persist(3, kSession);
}

constexpr bool invalid_order_and_duplicates_fail_closed()
{
    PairingConfirmation session;
    if (session.start(0, 0) || session.state(0) != State::idle ||
        !session.start(0, 10) || session.confirm_peer(1, kSession) ||
        session.state(1) != State::failed || session.handshake_complete(2, kSession)) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || session.confirm_device(3, kSession) ||
        session.state(3) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_peer(2, kSession) || session.confirm_peer(3, kSession) ||
        session.state(3) != State::failed) return false;
    session.reset();
    return session.start(0, 10) && !session.start(1, 10) && session.state(1) == State::failed;
}

constexpr bool interruptions_and_clock_errors_fail_closed()
{
    PairingConfirmation session;
    if (!session.start(100, 10) || !session.handshake_complete(101, kSession) ||
        !session.confirm_device(102, kSession)) return false;
    session.cancel();
    if (session.confirm_peer(103, kSession) || session.state(103) != State::failed) return false;
    session.reset();
    if (!session.start(100, 10) || !session.handshake_complete(105, kSession) ||
        session.confirm_peer(104, kSession) || session.state(104) != State::failed) return false;
    session.reset();
    return session.start(100, 10) && !session.handshake_complete(110, kSession) &&
        session.state(110) == State::failed;
}

constexpr bool state_read_rejects_expired_or_backwards_clock()
{
    PairingConfirmation session;
    if (!session.start(100, 10) || !session.handshake_complete(101, kSession) ||
        !session.confirm_peer(102, kSession) || !session.confirm_device(103, kSession) ||
        session.state(110) != State::failed) return false;
    session.reset();
    return session.start(100, 10) && session.handshake_complete(105, kSession) &&
        session.state(104) == State::failed;
}

constexpr bool session_mismatch_fails_closed()
{
    PairingConfirmation session;
    if (!session.start(0, 10) || session.handshake_complete(1, SessionId{}) ||
        session.state(1) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        session.confirm_device(2, kOtherSession) || session.state(2) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || session.confirm_peer(3, kOtherSession) ||
        session.state(3) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        session.ready_to_persist(4, kOtherSession) || session.state(4) != State::failed) return false;
    session.reset();
    return session.start(0, 10) && session.handshake_complete(1, kOtherSession) &&
        !session.confirm_peer(2, kSession) && session.state(2) == State::failed;
}

constexpr bool persistence_is_single_use_and_bounded()
{
    PairingConfirmation session;
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        session.begin_persistence(2, kSession) || session.state(2) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        session.finish_persistence(4, kSession, true) ||
        session.state(4) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession) ||
        session.begin_persistence(5, kSession) || session.state(5) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession) ||
        session.finish_persistence(5, kSession, false) || session.state(5) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession) ||
        session.finish_persistence(10, kSession, true) || session.state(10) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession) ||
        session.finish_persistence(5, kOtherSession, true) || session.state(5) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession)) return false;
    session.cancel();
    if (session.finish_persistence(5, kSession, true) || session.state(5) != State::failed) return false;
    session.reset();
    if (!session.start(0, 10) || !session.handshake_complete(1, kSession) ||
        !session.confirm_device(2, kSession) || !session.confirm_peer(3, kSession) ||
        !session.begin_persistence(4, kSession) ||
        !session.finish_persistence(5, kSession, true) ||
        session.state(50) != State::persisted_locally || session.begin_persistence(50, kSession)) return false;
    session.cancel();
    return session.state(50) == State::persisted_locally;
}

static_assert(both_confirmation_orders());
static_assert(invalid_order_and_duplicates_fail_closed());
static_assert(interruptions_and_clock_errors_fail_closed());
static_assert(state_read_rejects_expired_or_backwards_clock());
static_assert(session_mismatch_fails_closed());
static_assert(persistence_is_single_use_and_bounded());
