import pytest

from dreampad.local_navigation_protocol import (
    LocalNavigationSession, Receipt, Route, StaleTransport, parse_local_page,
)

NONCE = "a" * 32
SESSION = "b" * 32
SOURCE = "c" * 32
SOURCE_KEY = "d" * 64
TARGET_KEY = "e" * 64
TRANSFER = SESSION[:16] + "0000000000000001"
ROUTE = Route("next", "-", TARGET_KEY)


def frame(*, nonce=NONCE, session=SESSION, sequence=1, source=SOURCE, source_key=SOURCE_KEY,
          action="next", context="-", key=TARGET_KEY, transfer=TRANSFER):
    return (f"DREAMPAD/1 LOCAL_CACHE_PAGE {nonce} {session} {sequence} {source} {source_key} "
            f"{action} {context} {key} {transfer}").encode("ascii")


def test_confirmation_is_single_application_and_retries_survive_nonce_rotation():
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    state.publish((ROUTE,))
    result, event = state.receive(frame(), NONCE)
    assert result is Receipt.NEW
    with pytest.raises(ValueError, match="unconfirmed"):
        state.acknowledgement(event, NONCE)
    assert state.receive(frame(), NONCE)[0] is Receipt.PENDING_RETRY
    state.confirm(event)
    assert state.acknowledgement(event, NONCE) == (
        f"DREAMPAD/1 LOCAL_CACHE_ACK {NONCE} {SESSION} 1 {TRANSFER} {TARGET_KEY}\n".encode()
    )
    assert state.receive(frame(nonce="f" * 32), "f" * 32)[0] is Receipt.CONFIRMED_RETRY
    assert state.source_transfer == TRANSFER and state.source_key == TARGET_KEY and not state.routes
    with pytest.raises(ValueError):
        state.confirm(event)


@pytest.mark.parametrize("line", [
    frame(sequence=2),
    frame(source="f" * 32),
    frame(source_key="f" * 64),
    frame(key="f" * 64),
    frame(action="previous"),
    frame(transfer="f" * 32),
    frame(source=TRANSFER),
])
def test_unexpected_or_unauthorized_event_is_rejected(line):
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    state.publish((ROUTE,))
    with pytest.raises(ValueError):
        state.receive(line, NONCE)
    assert state.pending is None


def test_failed_transition_requires_resynchronization():
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    state.publish((ROUTE,))
    _, event = state.receive(frame(), NONCE)
    with pytest.raises(RuntimeError):
        state.publish((ROUTE,))
    with pytest.raises(ValueError):
        state.rejection(event, NONCE)
    state.reject(event)
    assert state.rejection(event, NONCE) == (
        f"DREAMPAD/1 LOCAL_CACHE_REJECT {NONCE} {SESSION} 1 {TRANSFER}\n".encode()
    )
    state.rejection_reply(
        f"DREAMPAD/1 LOCAL_CACHE_REJECT_OK {NONCE} {SESSION} 1 {TRANSFER}".encode(), NONCE,
    )
    with pytest.raises(ValueError):
        state.rejection_reply(
            f"DREAMPAD/1 LOCAL_CACHE_REJECT_OK {NONCE} {SESSION} 2 {TRANSFER}".encode(), NONCE,
        )
    assert state.rejection(event, "f" * 32).startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT " + b"f" * 32)
    with pytest.raises(ValueError):
        state.rejection(event, "bad")
    with pytest.raises(RuntimeError):
        state.receive(frame(), NONCE)
    with pytest.raises(RuntimeError):
        state.publish((ROUTE,))


def test_unexpected_route_can_only_reject_the_current_session_and_source():
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    state.publish((ROUTE,))
    for line in (frame(session="f" * 32, transfer="f" * 16 + "0000000000000001"),
                 frame(source="f" * 32), frame(sequence=2, transfer=SESSION[:16] + "0000000000000002")):
        with pytest.raises(ValueError):
            state.reject_unexpected(line, NONCE)
    event = state.reject_unexpected(frame(action="previous"), NONCE)
    assert state.reject_unexpected(frame(action="previous", nonce="f" * 32), "f" * 32) == event
    with pytest.raises(ValueError):
        state.reject_unexpected(frame(action="next"), NONCE)
    restored, key = "1" * 32, "2" * 64
    assert state.resync_acknowledgement(event, NONCE, restored, key) == (
        f"DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK {NONCE} {SESSION} 1 {restored} {key}\n".encode()
    )
    reply = f"DREAMPAD/1 LOCAL_CACHE_RESYNC_OK {NONCE} {SESSION} 1 {restored} {key}".encode()
    state.confirm_resync(reply, NONCE, restored, key)
    state.confirm_resync(reply, NONCE, restored, key)
    with pytest.raises(ValueError):
        state.confirm_resync(reply, NONCE, "3" * 32, key)
    with pytest.raises(ValueError):
        state.resync_acknowledgement(event, NONCE, "invalid", key)


def test_next_transition_requires_new_routes_and_the_confirmed_source():
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    state.publish((ROUTE,))
    _, first = state.receive(frame(), NONCE)
    state.confirm(first)
    next_transfer = SESSION[:16] + "0000000000000002"
    line = frame(sequence=2, source=TRANSFER, source_key=TARGET_KEY, action="previous",
                 key=SOURCE_KEY, transfer=next_transfer)
    with pytest.raises(ValueError):
        state.receive(line, NONCE)
    state.publish((Route("previous", "-", SOURCE_KEY),))
    result, second = state.receive(line, NONCE)
    assert result is Receipt.NEW
    with pytest.raises(ValueError):
        state.receive(frame(sequence=2, source=TRANSFER, source_key=TARGET_KEY, action="next",
                            transfer=next_transfer), NONCE)
    state.confirm(second)
    assert state.sequence == 2 and state.source_transfer == next_transfer


def test_stale_nonce_and_route_context_are_checked():
    with pytest.raises(StaleTransport):
        parse_local_page(frame(), "f" * 32)
    assert Route("footer0", "f" * 32, TARGET_KEY).context == "f" * 32
    for action, context in (("footer0", "-"), ("page1", "-"), ("tile20", "-"), ("page01", "f" * 32)):
        with pytest.raises(ValueError):
            Route(action, context, TARGET_KEY)


def test_disarm_frames_are_bound_to_current_nonce_and_session():
    state = LocalNavigationSession(SESSION, SOURCE, SOURCE_KEY)
    assert state.arm_request(NONCE) == (
        f"DREAMPAD/1 LOCAL_CACHE_ARM {NONCE} {SESSION} {SOURCE} {SOURCE_KEY}\n".encode()
    )
    state.arm_reply(f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {NONCE} {SESSION}".encode(), NONCE)
    with pytest.raises(ValueError):
        state.arm_reply(f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {NONCE} {'f' * 32}".encode(), NONCE)
    assert state.disarm_request(NONCE) == f"DREAMPAD/1 LOCAL_CACHE_DISARM {NONCE} {SESSION}\n".encode()
    assert state.disarm_reply(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {NONCE} {SESSION}".encode(), NONCE)
    assert not state.disarm_reply(f"DREAMPAD/1 LOCAL_CACHE_DISARM_BUSY {NONCE} {SESSION}".encode(), NONCE)
    with pytest.raises(ValueError):
        state.disarm_reply(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {'f' * 32} {SESSION}".encode(), NONCE)
    with pytest.raises(ValueError):
        state.disarm_reply(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {NONCE} {'f' * 32}".encode(), NONCE)
