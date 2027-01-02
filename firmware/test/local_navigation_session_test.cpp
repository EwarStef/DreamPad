#define DREAMPAD_EXPERIMENTAL_LOCAL_CACHE 1
#include "../src/local_navigation_session.hpp"

constexpr bool local_navigation_confirmation()
{
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view source = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view next = "aaaaaaaaaaaaaaaa0000000000000001";
    constexpr std::string_view next2 = "aaaaaaaaaaaaaaaa0000000000000002";
    constexpr std::string_view source_key = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    constexpr std::string_view target_key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    LocalNavigationSession session_state;
    if (session_state.arm("00000000000000000000000000000000", source, source_key) ||
        !session_state.arm(session, source, source_key) ||
        !session_state.arm(session, source, source_key) ||
        session_state.begin(source, target_key, next, target_key, "next", "-") ||
        session_state.begin(source, source_key, next2, target_key, "next", "-") ||
        session_state.begin(source, source_key, next, target_key, "footer0", "-") ||
        !session_state.begin(source, source_key, next, target_key, "next", "-")) return false;
    if (session_state.state() != LocalNavigationSession::State::pending || session_state.disarm() ||
        session_state.begin(source, source_key, next2, target_key, "previous", "-") ||
        session_state.confirm(session, 1, next, source_key) ||
        session_state.confirm(session, 2, next, target_key) ||
        session_state.state() != LocalNavigationSession::State::pending) return false;
    constexpr std::string_view ack =
        "DREAMPAD/1 LOCAL_CACHE_ACK ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 1 aaaaaaaaaaaaaaaa0000000000000001 "
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::string_view noncanonical_ack =
        "DREAMPAD/1 LOCAL_CACHE_ACK ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 01 aaaaaaaaaaaaaaaa0000000000000001 "
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    if (session_state.acknowledge(noncanonical_ack, "ffffffffffffffffffffffffffffffff") ||
        session_state.acknowledge(ack, source) ||
        session_state.state() != LocalNavigationSession::State::pending ||
        !session_state.acknowledge(ack, "ffffffffffffffffffffffffffffffff") ||
        !session_state.acknowledge(ack, "ffffffffffffffffffffffffffffffff") ||
        session_state.begin(source, source_key, next2, source_key, "previous", "-") ||
        !session_state.begin(next, target_key, next2, source_key, "previous", "-")) return false;
    constexpr std::string_view reject =
        "DREAMPAD/1 LOCAL_CACHE_REJECT ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2 aaaaaaaaaaaaaaaa0000000000000002";
    constexpr std::string_view bad_reject =
        "DREAMPAD/1 LOCAL_CACHE_REJECT ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 02 aaaaaaaaaaaaaaaa0000000000000002";
    if (session_state.confirm(session, 1, next, target_key) ||
        session_state.reject_frame(bad_reject, "ffffffffffffffffffffffffffffffff") ||
        session_state.reject_frame(reject, source) ||
        !session_state.reject_frame(reject, "ffffffffffffffffffffffffffffffff") ||
        !session_state.reject_frame(reject, "ffffffffffffffffffffffffffffffff") ||
        session_state.state() != LocalNavigationSession::State::resync ||
        session_state.confirm(session, 2, next2, source_key) ||
        session_state.begin(next, target_key, next2, source_key, "previous", "-")) return false;
    constexpr std::string_view restored = "11111111111111111111111111111111";
    constexpr std::string_view resync_ack =
        "DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2 11111111111111111111111111111111 "
        "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    constexpr std::string_view wrong_resync_key =
        "DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2 11111111111111111111111111111111 "
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    if (session_state.disarm() ||
        session_state.acknowledge_resync(resync_ack, "ffffffffffffffffffffffffffffffff") ||
        !session_state.resync_presented(restored, source_key) ||
        session_state.acknowledge_resync(wrong_resync_key, "ffffffffffffffffffffffffffffffff") ||
        !session_state.resync_started() ||
        session_state.acknowledge_resync(resync_ack, "ffffffffffffffffffffffffffffffff") ||
        !session_state.resync_presented(restored, source_key) ||
        session_state.acknowledge_resync(resync_ack, source) ||
        !session_state.acknowledge_resync(resync_ack, "ffffffffffffffffffffffffffffffff") ||
        !session_state.acknowledge_resync(resync_ack, "ffffffffffffffffffffffffffffffff")) return false;
    return !session_state.arm(session, source, source_key) &&
        session_state.arm("eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", source, source_key);
}

static_assert(local_navigation_confirmation());

constexpr bool local_navigation_rejects_reused_transfer()
{
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view transfer = "aaaaaaaaaaaaaaaa0000000000000001";
    constexpr std::string_view key = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    LocalNavigationSession state;
    return state.arm(session, transfer, key) && !state.begin(transfer, key, transfer, key, "next", "-");
}

static_assert(local_navigation_rejects_reused_transfer());

constexpr bool local_navigation_event_format()
{
    constexpr std::string_view session = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view source = "cccccccccccccccccccccccccccccccc";
    constexpr std::string_view source_key = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::string_view target_key = "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee";
    constexpr std::string_view nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view expected =
        "DREAMPAD/1 LOCAL_CACHE_PAGE aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa "
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 1 cccccccccccccccccccccccccccccccc "
        "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd next - "
        "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee "
        "bbbbbbbbbbbbbbbb0000000000000001\n";
    LocalNavigationSession state;
    std::array<char, 33> transfer{};
    std::array<char, 512> frame{};
    if (!state.arm(session, source, source_key) || !state.next_transfer(transfer) ||
        !state.begin(source, source_key, transfer.data(), target_key, "next", "-")) return false;
    const auto length = state.event(nonce, frame);
    return length == expected.size() && std::string_view(frame.data(), length) == expected &&
        state.event("bad", frame) == 0;
}

static_assert(local_navigation_event_format());

constexpr bool local_disarm_is_idempotent_and_cannot_cancel_pending()
{
    constexpr std::string_view nonce = "ffffffffffffffffffffffffffffffff";
    constexpr std::string_view session = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    constexpr std::string_view source = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    constexpr std::string_view key = "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc";
    constexpr std::string_view target = "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd";
    constexpr std::string_view frame =
        "DREAMPAD/1 LOCAL_CACHE_DISARM ffffffffffffffffffffffffffffffff "
        "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    LocalNavigationSession state;
    std::array<char, 33> transfer{};
    if (!state.arm(session, source, key) ||
        state.disarm_frame(frame, nonce, true) != LocalNavigationSession::DisarmResult::busy ||
        !state.next_transfer(transfer) ||
        !state.begin(source, key, transfer.data(), target, "next", "-") ||
        state.disarm_frame(frame, nonce) != LocalNavigationSession::DisarmResult::busy ||
        state.disarm_frame(frame, source) != LocalNavigationSession::DisarmResult::invalid) return false;
    if (!state.confirm(session, 1, transfer.data(), target) ||
        state.disarm_frame(frame, nonce) != LocalNavigationSession::DisarmResult::done ||
        state.disarm_frame(frame, nonce) != LocalNavigationSession::DisarmResult::done) return false;
    return state.state() == LocalNavigationSession::State::inactive;
}

static_assert(local_disarm_is_idempotent_and_cannot_cancel_pending());
