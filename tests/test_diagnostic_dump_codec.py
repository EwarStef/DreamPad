import zlib

import pytest

from dreampad.diagnostic_dump_codec import DumpEnd, DumpError, DumpMeta, DumpPart, parse_dump_frame


TOKEN = b"a" * 32


def frame(kind: bytes, fields: bytes, payload: bytes = b"") -> bytes:
    canonical = kind + b" " + fields
    if kind == b"PART":
        canonical += b" " + payload
    checksum = f"{zlib.crc32(canonical):08X}".encode("ascii")
    suffix = b" " + payload.hex().encode("ascii") if kind == b"PART" else b""
    return b"DREAMPAD/1 DUMP_" + kind + b" " + fields + b" " + checksum + suffix


def test_meta_and_binary_part_round_trip():
    assert parse_dump_frame(frame(b"META", TOKEN + b" 23")) == DumpMeta(TOKEN.decode(), 23)
    data = b"NAV_TIMING index=0 \x00"
    assert parse_dump_frame(frame(b"PART", TOKEN + b" 7 0 2", data)) == DumpPart(
        TOKEN.decode(), 7, 0, 2, data
    )


def test_firmware_wire_fixture():
    assert parse_dump_frame(
        b"DREAMPAD/1 DUMP_META aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 23 03F41D8B"
    ) == DumpMeta(TOKEN.decode(), 23)
    assert parse_dump_frame(
        b"DREAMPAD/1 DUMP_PART aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 7 0 2 "
        b"92ABA0FE 4e41565f54494d494e4720696e6465783d302000"
    ) == DumpPart(TOKEN.decode(), 7, 0, 2, b"NAV_TIMING index=0 \x00")
    assert parse_dump_frame(
        b"DREAMPAD/1 DUMP_END aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa A9F61695"
    ) == DumpEnd(TOKEN.decode())
    assert parse_dump_frame(
        b"DREAMPAD/1 DUMP_ERROR aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa open no-memory 868EDC28"
    ) == DumpError(TOKEN.decode(), "open", "no-memory")
    assert parse_dump_frame(
        b"DREAMPAD/1 DUMP_ERROR aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa get-1-1 expired 42B1CE3E"
    ) == DumpError(TOKEN.decode(), "get-1-1", "expired")


def test_maximum_frame_fits_line_limit():
    payload = bytes(range(256))
    line = frame(b"PART", TOKEN + b" 511 7 8", payload)
    assert len(line) < 1024
    assert parse_dump_frame(line) == DumpPart(TOKEN.decode(), 511, 7, 8, payload)


@pytest.mark.parametrize("line", [
    frame(b"META", TOKEN + b" 0"),
    frame(b"META", TOKEN + b" 513"),
    frame(b"META", b"z" * 32 + b" 1"),
    frame(b"META", TOKEN + b" 01"),
    frame(b"PART", TOKEN + b" 512 0 1", b"x"),
    frame(b"PART", TOKEN + b" 0 1 1", b"x"),
    frame(b"PART", TOKEN + b" 0 0 9", b"x"),
    frame(b"PART", TOKEN + b" 0 0 1", b""),
    frame(b"PART", TOKEN + b" 0 0 1", b"x" * 257),
    frame(b"PART", TOKEN + b" 0 0 1", b"x")[:-1] + b"9",
    frame(b"META", TOKEN + b" 1") + b" unexpected",
    b"x" * 1025,
])
def test_invalid_or_corrupted_frames_are_rejected(line):
    with pytest.raises(ValueError):
        parse_dump_frame(line)
