import os
import subprocess

import pytest

from dreampad.experimental_pin_frames import encode_pin_frames


def test_pin_frames_are_ordered_and_bounded():
    nonce, transfer, displayed = "a" * 32, "b" * 32, "c" * 32
    keys = ["0" * 64, "f" * 64]
    frames = encode_pin_frames(nonce, transfer, displayed, 7, keys)
    assert frames == (
        f"DREAMPAD/1 CACHE_PIN_BEGIN {nonce} {transfer} {displayed} 7 2\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_KEY {nonce} {transfer} 0 {keys[0]}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_KEY {nonce} {transfer} 1 {keys[1]}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_COMMIT {nonce} {transfer} 7\n".encode(),
    )
    assert all(len(frame) < 256 for frame in frames)


def test_pin_frames_include_revision_bound_navigation_hints():
    nonce, transfer, displayed = "a" * 32, "b" * 32, "c" * 32
    source, target = "0" * 64, "f" * 64
    routes = (("next", "-", target), ("footer0", "d" * 32, target))
    frames = encode_pin_frames(nonce, transfer, displayed, 8, [source, target], routes, source_key=source)
    assert frames == (
        f"DREAMPAD/1 CACHE_PIN_BEGIN {nonce} {transfer} {displayed} 8 2 2 {source}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_KEY {nonce} {transfer} 0 {source}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_KEY {nonce} {transfer} 1 {target}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_ROUTE {nonce} {transfer} 2 next - {target}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_ROUTE {nonce} {transfer} 3 footer0 {'d' * 32} {target}\n".encode(),
        f"DREAMPAD/1 CACHE_PIN_COMMIT {nonce} {transfer} 8\n".encode(),
    )
    assert all(len(frame) < 256 for frame in frames)


def test_extended_routes_require_explicit_negotiation():
    nonce, transfer, displayed, key = "a" * 32, "b" * 32, "c" * 32, "d" * 64
    routes = (("tile19", "-", key), ("page9999", "e" * 32, key))
    with pytest.raises(ValueError):
        encode_pin_frames(nonce, transfer, displayed, 1, [key], routes, source_key=key)
    frames = encode_pin_frames(
        nonce, transfer, displayed, 1, [key], routes, source_key=key, extended_routes=True,
    )
    assert f"tile19 - {key}".encode() in frames[2]
    assert f"page9999 {'e' * 32} {key}".encode() in frames[3]
    with pytest.raises(ValueError):
        encode_pin_frames(
            nonce, transfer, displayed, 1, [key], (("page1", "-", key),),
            source_key=key, extended_routes=True,
        )
    for action in ("tile20", "tile00", "page10000", "page01", "page"):
        revision = "e" * 32 if action.startswith("page") else "-"
        with pytest.raises(ValueError):
            encode_pin_frames(
                nonce, transfer, displayed, 1, [key], ((action, revision, key),),
                source_key=key, extended_routes=True,
            )


def test_extended_route_count_is_bounded():
    nonce, transfer, displayed, key = "a" * 32, "b" * 32, "c" * 32, "d" * 64
    routes = tuple((f"page{i}", "e" * 32, key) for i in range(37))
    frames = encode_pin_frames(
        nonce, transfer, displayed, 1, [key], routes, source_key=key, extended_routes=True,
    )
    assert len(frames) == 40
    with pytest.raises(ValueError):
        encode_pin_frames(
            nonce, transfer, displayed, 1, [key], routes + (("page37", "e" * 32, key),),
            source_key=key, extended_routes=True,
        )


@pytest.mark.parametrize(
    ("nonce", "revision", "keys"),
    [
        ("bad", 1, []),
        ("a" * 32, 0, []),
        ("a" * 32, 0x100000000, []),
        ("a" * 32, 1.5, []),
        ("a" * 32, True, []),
        ("a" * 32, 1, ["x" * 64]),
        ("a" * 32, 1, ["0" * 64] * 2),
        ("a" * 32, 1, [f"{i:064x}" for i in range(13)]),
    ],
)
def test_pin_frames_reject_invalid_transactions(nonce, revision, keys):
    with pytest.raises(ValueError):
        encode_pin_frames(nonce, "b" * 32, "c" * 32, revision, keys)


def test_pin_frames_interoperate_with_native_protocol():
    executable = os.environ.get("DREAMPAD_PIN_PROTOCOL_EXE")
    if not executable:
        pytest.skip("Native protocol test executable was not supplied")
    frames = encode_pin_frames("a" * 32, "b" * 32, "c" * 32, 7, ["0" * 64, "f" * 64])
    result = subprocess.run([executable], input=b"".join(frames), capture_output=True, check=True)
    assert result.stdout == b"NNNC"


@pytest.mark.parametrize(
    ("keys", "routes", "source_key"),
    [
        (["0" * 64], (("next", "-", "f" * 64),), "0" * 64),
        (["0" * 64], (("footer0", "-", "0" * 64),), "0" * 64),
        (["0" * 64], (("next", "a" * 32, "0" * 64),), "0" * 64),
        (["0" * 64], (("next", "-", "0" * 64), ("next", "-", "0" * 64)), "0" * 64),
        (["0" * 64], (), "f" * 64),
    ],
)
def test_pin_frames_reject_invalid_navigation_hints(keys, routes, source_key):
    with pytest.raises(ValueError):
        encode_pin_frames("a" * 32, "b" * 32, "c" * 32, 1, keys, routes, source_key=source_key)
