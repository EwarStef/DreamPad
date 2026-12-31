import os
import struct
import subprocess

import pytest

from dreampad.adaptive_cache import PageRef
from dreampad.experimental_snapshot_manifest import ManifestPage, encode_manifest


def page(profile, identifier, index, count, key="1" * 64):
    return ManifestPage(PageRef(profile, identifier), index, count, key)


def validate(data):
    executable = os.environ.get("DREAMPAD_MANIFEST_PROTOCOL_EXE")
    if not executable:
        pytest.skip("Native manifest validator executable was not supplied")
    result = subprocess.run([executable], input=data, capture_output=True, check=True)
    return result.stdout


def test_manifest_is_canonical_and_preserves_arbitrary_utf8_identifiers():
    pages = [page("CAD", "second", 1, 2), page("CAD", "first", 0, 2),
             page("ą", "strona", 0, 1)]
    first = encode_manifest("a" * 32, pages)
    assert first == encode_manifest("a" * 32, reversed(pages))
    assert validate(first) == b"V"
    assert validate(encode_manifest("b" * 32, [])) == b"V"


def test_manifest_rejects_duplicate_indexes_incomplete_profiles_and_bad_ids():
    with pytest.raises(ValueError, match="Duplicate"):
        encode_manifest("a" * 32, [page("p", "one", 0, 2), page("p", "two", 0, 2)])
    with pytest.raises(ValueError, match="incomplete"):
        encode_manifest("a" * 32, [page("p", "one", 0, 2)])
    with pytest.raises(ValueError, match="metadata"):
        encode_manifest("a" * 32, [page("x" * 257, "one", 0, 1)])
    with pytest.raises(ValueError, match="revision"):
        encode_manifest("0" * 32, [])


def test_native_manifest_validator_rejects_corruption_and_inconsistent_indexes():
    manifest = encode_manifest("a" * 32, [page("p", "one", 0, 2), page("p", "two", 1, 2)])
    assert validate(manifest[:-1]) == b"I"
    assert validate(manifest + b"x") == b"I"
    assert validate(b"DPMAN002" + manifest[8:]) == b"I"
    second_record = 28 + 8 + len(b"p") + len(b"one") + 32
    duplicate_index = bytearray(manifest)
    struct.pack_into("<H", duplicate_index, second_record + 4, 0)
    assert validate(duplicate_index) == b"I"


def test_native_manifest_propagates_missing_and_unreadable_dependencies():
    assert validate(encode_manifest("a" * 32, [page("p", "one", 0, 1, "ff" * 32)])) == b"I"
    assert validate(encode_manifest("a" * 32, [page("p", "one", 0, 1, "ee" * 32)])) == b"E"


def test_native_manifest_accepts_maximum_page_count_near_byte_limit():
    pages = [page(f"{index:04d}" + "p" * 59, "i" * 24, 0, 1) for index in range(4096)]
    manifest = encode_manifest("a" * 32, pages)
    assert 500_000 < len(manifest) <= 512 * 1024
    assert validate(manifest) == b"V"
    assert validate(manifest + b"x") == b"I"
