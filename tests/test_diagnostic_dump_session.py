import zlib

from dreampad.diagnostic_dump_session import DiagnosticDumpSession


TOKEN = "a" * 32
OTHER = "b" * 32


def reply(kind, fields, payload=None):
    canonical = kind.encode() + b" " + fields.encode()
    if payload is not None:
        canonical += b" " + payload
    crc = f"{zlib.crc32(canonical):08X}"
    suffix = f" {payload.hex()}" if payload is not None else ""
    return f"DREAMPAD/1 DUMP_{kind} {fields} {crc}{suffix}".encode()


def test_complete_dump_requires_all_parts_and_final_confirmation():
    session = DiagnosticDumpSession(TOKEN)
    assert session.start(0) == f"DREAMPAD/1 DUMP_OPEN {TOKEN}\n".encode()
    assert session.accept(reply("META", f"{TOKEN} 2"), 0.1) == (
        f"DREAMPAD/1 DUMP_GET {TOKEN} 0 0\n".encode()
    )
    assert session.accept(reply("PART", f"{TOKEN} 0 0 2", b"first "), 0.2) == (
        f"DREAMPAD/1 DUMP_GET {TOKEN} 0 1\n".encode()
    )
    assert session.accept(reply("PART", f"{TOKEN} 0 1 2", b"record"), 0.3) == (
        f"DREAMPAD/1 DUMP_GET {TOKEN} 1 0\n".encode()
    )
    assert session.records == [b"first record"]
    assert session.accept(reply("PART", f"{TOKEN} 1 0 1", b"second"), 0.4) == (
        f"DREAMPAD/1 DUMP_FINISH {TOKEN}\n".encode()
    )
    assert session.status == "receiving"
    assert session.accept(reply("END", TOKEN), 0.5) is None
    assert session.status == "complete"
    assert session.records == [b"first record", b"second"]


def test_timeout_retries_three_times_and_preserves_partial_data():
    session = DiagnosticDumpSession(TOKEN, timeout=1)
    session.start(0)
    session.accept(reply("META", f"{TOKEN} 1"), 0.1)
    session.accept(reply("PART", f"{TOKEN} 0 0 2", b"fragment"), 0.2)
    pending = f"DREAMPAD/1 DUMP_GET {TOKEN} 0 1\n".encode()
    assert session.tick(1.19) is None
    assert [session.tick(t) for t in (1.2, 2.2, 3.2)] == [pending] * 3
    assert session.tick(4.2) is None
    assert session.status == "incomplete"
    assert session.partial_record == b"fragment"
    assert "retry" in session.error


def test_corrupt_late_foreign_or_duplicate_frames_do_not_advance():
    session = DiagnosticDumpSession(TOKEN, timeout=1)
    session.start(0)
    assert session.accept(reply("META", f"{OTHER} 1"), 0.1) is None
    assert session.accept(reply("META", f"{TOKEN} 1")[:-1] + b"0", 0.2) is None
    assert session.tick(1) == f"DREAMPAD/1 DUMP_OPEN {TOKEN}\n".encode()
    session.accept(reply("META", f"{TOKEN} 1"), 1.1)
    first = reply("PART", f"{TOKEN} 0 0 2", b"part")
    session.accept(first, 1.2)
    assert session.accept(first, 1.3) is None
    assert session.accept(reply("PART", f"{TOKEN} 0 1 1", b"bad"), 1.4) is None
    assert session.accept(reply("PART", f"{OTHER} 0 1 2", b"bad"), 1.5) is None
    assert session.records == []
    assert session.partial_record == b"part"
    assert session.tick(2.2) == f"DREAMPAD/1 DUMP_GET {TOKEN} 0 1\n".encode()
    session.accept(reply("PART", f"{TOKEN} 0 1 2", b"end"), 2.3)
    assert session.records == [b"partend"]


def test_lost_final_confirmation_and_disconnect_are_incomplete():
    session = DiagnosticDumpSession(TOKEN, timeout=1)
    session.start(0)
    session.accept(reply("META", f"{TOKEN} 1"), 0.1)
    session.accept(reply("PART", f"{TOKEN} 0 0 1", b"data"), 0.2)
    assert session.tick(1.2) == f"DREAMPAD/1 DUMP_FINISH {TOKEN}\n".encode()
    session.disconnect()
    assert session.status == "incomplete"
    assert session.records == [b"data"]
    assert "disconnect" in session.error
    assert session.accept(reply("END", TOKEN), 1.3) is None
    assert session.status == "incomplete"


def test_firmware_error_ends_transfer_and_retains_records():
    session = DiagnosticDumpSession(TOKEN)
    session.start(0)
    session.accept(reply("META", f"{TOKEN} 2"), 0.1)
    session.accept(reply("PART", f"{TOKEN} 0 0 1", b"saved"), 0.2)
    assert session.accept(reply("ERROR", f"{TOKEN} get-0-0 no-memory"), 0.3) is None
    assert session.status == "receiving"
    assert session.accept(reply("ERROR", f"{TOKEN} get-1-0 no-memory"), 0.4) is None
    assert session.status == "incomplete"
    assert "no-memory" in session.error
    assert session.records == [b"saved"]
