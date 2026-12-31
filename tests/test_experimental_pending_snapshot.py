import os
import struct
import subprocess

import pytest

from dreampad.experimental_pending_snapshot import encode_pending
from dreampad.experimental_snapshot_bundle import SnapshotBundle
from dreampad.experimental_snapshot_manifest import encode_manifest


def native(data):
    executable = os.environ.get("DREAMPAD_PENDING_MANIFEST_EXE")
    if not executable:
        pytest.skip("native pending manifest validator not supplied")
    return subprocess.run([executable], input=data, capture_output=True, check=True, timeout=10).stdout


def test_pending_manifest_is_sorted_and_interoperable():
    bundle = SnapshotBundle(encode_manifest("a" * 32, []),
                            (("f" * 64, b"a"), ("0" * 64, b"b")), (("1" * 64, b"c"),))
    data = encode_pending(bundle)
    assert data == encode_pending(SnapshotBundle(bundle.manifest, tuple(reversed(bundle.icons)), bundle.pages))
    assert native(data) == b"V"
    assert data[28:29] == b"I" and data[61:62] == b"I" and data[94:95] == b"P"


def test_pending_manifest_rejects_bad_records():
    bundle = SnapshotBundle(encode_manifest("a" * 32, []), (("f" * 64, b"a"),), ())
    good = encode_pending(bundle)
    assert native(good[:-1]) == b"I"
    assert native(good + b"x") == b"I"
    assert native(good[:28] + b"X" + good[29:]) == b"I"
    assert native(good[:8] + bytes(16) + good[24:]) == b"I"
    duplicate = good[:24] + struct.pack("<I", 2) + good[28:] * 2
    assert native(duplicate) == b"I"
    with pytest.raises(ValueError, match="Duplicate"):
        encode_pending(SnapshotBundle(bundle.manifest, bundle.icons * 2, ()))


def test_pending_journal_persists_pins_and_requires_explicit_release(tmp_path):
    executable = os.environ.get("DREAMPAD_PENDING_JOURNAL_EXE")
    if not executable:
        pytest.skip("native pending journal executable not supplied")

    def command(action, data):
        return subprocess.run([executable, str(tmp_path), action], input=data, capture_output=True,
                              check=True, timeout=10).stdout.split()

    first = SnapshotBundle(encode_manifest("a" * 32, []), (("f" * 64, b"a"),), (("1" * 64, b"b"),))
    second = SnapshotBundle(encode_manifest("b" * 32, []), (("0" * 64, b"a"),), ())
    query = b"I" + bytes.fromhex("f" * 64) + b"P" + bytes.fromhex("1" * 64)
    assert command("mark", query)[0] != b"0"
    assert command("load", b"")[0] != b"0"
    assert command("begin", encode_pending(first)) == [b"0", b"1"]
    assert command("load", b"") == [b"0", b"1", str(len(encode_pending(first))).encode()]
    assert command("begin", encode_pending(first)) == [b"0", b"1"]
    assert command("mark", query) == [b"0", b"11"]
    assert command("begin", encode_pending(second))[0] != b"0"
    assert command("release", bytes.fromhex("b" * 32))[0] != b"0"
    assert command("mark", query) == [b"0", b"11"]
    assert command("release", bytes.fromhex("a" * 32)) == [b"0", b"2"]
    assert command("load", b"") == [b"0", b"0", b"28"]
    assert command("mark", query) == [b"0", b"00"]
    assert command("begin", encode_pending(second)) == [b"0", b"3"]
    assert command("mark", b"I" + bytes.fromhex("0" * 64)) == [b"0", b"1"]
    (tmp_path / "pending1").write_bytes(b"interrupted")
    assert command("mark", query)[0] != b"0"
    assert command("load", b"")[0] != b"0"
