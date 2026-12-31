import json
import os
from pathlib import Path
import subprocess

import pytest

from dreampad.local_navigation_protocol import LocalNavigationSession, Receipt, Route
from dreampad.experimental_pin_frames import encode_pin_frames


def test_host_frames_are_accepted_by_firmware_session(tmp_path):
    compiler = os.environ.get("DREAMPAD_FIRMWARE_CXX")
    source = os.environ.get("DREAMPAD_FIRMWARE_SRC")
    if not compiler or not source:
        pytest.skip("Set DREAMPAD_FIRMWARE_CXX and DREAMPAD_FIRMWARE_SRC for firmware interoperability")
    nonce, session_id, transfer = "a" * 32, "b" * 32, "c" * 32
    source_key, target_key = "d" * 64, "e" * 64
    target_transfer = session_id[:16] + "0000000000000001"
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {nonce} {session_id} 1 {transfer} {source_key} "
            f"next - {target_key} {target_transfer}").encode()
    session = LocalNavigationSession(session_id, transfer, source_key)
    session.publish((Route("next", "-", target_key),))
    _, event = session.receive(line, nonce)
    session.confirm(event)
    ack = session.acknowledgement(event, nonce).decode().rstrip("\n")
    disarm = session.disarm_request(nonce).decode().rstrip("\n")
    rejected = LocalNavigationSession(session_id, transfer, source_key)
    rejected.publish((Route("next", "-", target_key),))
    _, rejected_event = rejected.receive(line, nonce)
    rejected.reject(rejected_event)
    reject = rejected.rejection(rejected_event, nonce).decode().rstrip("\n")
    restored, restored_key = "1" * 32, "2" * 64
    resync = rejected.resync_acknowledgement(rejected_event, nonce, restored, restored_key).decode().rstrip("\n")
    quoted = lambda value: json.dumps(value, ensure_ascii=True)
    code = f"""
#define DREAMPAD_EXPERIMENTAL_LOCAL_CACHE 1
#include "local_navigation_session.hpp"
constexpr bool interop() {{
    constexpr auto nonce = {quoted(nonce)};
    constexpr auto session = {quoted(session_id)};
    constexpr auto source = {quoted(transfer)};
    constexpr auto source_key = {quoted(source_key)};
    constexpr auto target_key = {quoted(target_key)};
    constexpr auto target = {quoted(target_transfer)};
    LocalNavigationSession first;
    std::array<char, 512> frame{{}};
    if (!first.arm(session, source, source_key) ||
        !first.begin(source, source_key, target, target_key, "next", "-")) return false;
    const auto length = first.event(nonce, frame);
    if (std::string_view(frame.data(), length) != {quoted(line.decode() + chr(10))} ||
        !first.acknowledge({quoted(ack)}, nonce) ||
        first.disarm_frame({quoted(disarm)}, nonce) != LocalNavigationSession::DisarmResult::done)
        return false;
    LocalNavigationSession second;
    return second.arm(session, source, source_key) &&
        second.begin(source, source_key, target, target_key, "next", "-") &&
        second.reject_frame({quoted(reject)}, nonce) &&
        second.resync_presented({quoted(restored)}, {quoted(restored_key)}) &&
        second.acknowledge_resync({quoted(resync)}, nonce);
}}
static_assert(interop());
"""
    path = tmp_path / "interop.cpp"
    path.write_text(code, encoding="utf-8")
    result = subprocess.run(
        [compiler, "-std=gnu++20", "-Wall", "-Wextra", "-Werror", "-fsyntax-only",
         "-I", str(Path(source)), str(path)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="module")
def firmware_runner(tmp_path_factory):
    compiler = os.environ.get("DREAMPAD_NATIVE_CXX")
    source = os.environ.get("DREAMPAD_FIRMWARE_SRC")
    if not compiler or not source:
        pytest.skip("Set DREAMPAD_NATIVE_CXX and DREAMPAD_FIRMWARE_SRC for runtime interoperability")
    executable = tmp_path_factory.mktemp("local-nav-runner") / "runner.exe"
    runner_source = Path(source).parent / "test" / "local_navigation_interop_runner.cpp"
    result = subprocess.run(
        [compiler, "c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
         str(runner_source), "-o", str(executable)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return executable


@pytest.mark.parametrize("action", ["next", "previous", "home", "footer0", "tile0", "page2", "prof1"])
@pytest.mark.parametrize("reject", [False, True])
def test_host_and_firmware_exchange_frames_at_runtime(firmware_runner, action, reject):
    nonce, session_id, transfer = "a" * 32, "b" * 32, "c" * 32
    source_key, target_key = "d" * 64, "e" * 64
    session = LocalNavigationSession(session_id, transfer, source_key)
    context = "f" * 32 if action.startswith(("footer", "page", "prof")) else "-"
    session.publish((Route(action, context, target_key),))
    with subprocess.Popen(
        [str(firmware_runner)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as process:
        def exchange(frame):
            process.stdin.write(frame + (b"" if frame.endswith(b"\n") else b"\n"))
            process.stdin.flush()
            return process.stdout.readline().rstrip(b"\r\n")

        pin_id = "f" * 32
        frames = encode_pin_frames(
            nonce, pin_id, transfer, 1, (source_key, target_key),
            ((action, context, target_key),), source_key=source_key, extended_routes=True,
        )
        for sequence, frame in enumerate(frames[:-1]):
            assert exchange(frame) == f"DREAMPAD/1 CACHE_PIN_NEXT {nonce} {pin_id} {sequence}".encode()
        assert exchange(frames[-1]) == f"DREAMPAD/1 CACHE_PIN_OK {nonce} {pin_id} 3".encode()
        session.arm_reply(exchange(session.arm_request(nonce)), nonce)
        line = exchange(f"TEST_CLICK {transfer} {source_key} {action} {context} {target_key}".encode())
        receipt, event = session.receive(line, nonce)
        assert receipt is Receipt.NEW
        assert session.disarm_reply(exchange(session.disarm_request(nonce)), nonce) is False
        assert session.receive(exchange(b"TEST_RETRY"), nonce)[0] is Receipt.PENDING_RETRY
        if reject:
            session.reject(event)
            session.rejection_reply(exchange(session.rejection(event, nonce)), nonce)
            session.rejection_reply(exchange(session.rejection(event, nonce)), nonce)
            assert session.disarm_reply(exchange(session.disarm_request(nonce)), nonce) is False
            restored, restored_key = "1" * 32, "2" * 64
            assert exchange(f"TEST_PRESENT {restored} {restored_key}".encode()) == b"PRESENT_OK"
            resync = session.resync_acknowledgement(event, nonce, restored, restored_key)
            session.confirm_resync(exchange(resync), nonce, restored, restored_key)
            session.confirm_resync(exchange(resync), nonce, restored, restored_key)
        else:
            session.confirm(event)
            ack = session.acknowledgement(event, nonce)
            assert exchange(ack) == b"ACK_OK"
            assert exchange(ack) == b"ACK_OK"
        assert session.disarm_reply(exchange(session.disarm_request(nonce)), nonce)
        assert session.disarm_reply(exchange(session.disarm_request(nonce)), nonce)
        process.stdin.close()
        assert process.wait(timeout=10) == 0, process.stderr.read().decode(errors="replace")
