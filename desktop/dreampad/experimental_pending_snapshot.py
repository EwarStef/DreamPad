"""Canonical list of objects that must remain pinned during a snapshot upload."""

import re
import struct

from .experimental_snapshot_bundle import SnapshotBundle

MAGIC = b"DPPEND01"
MAX_OBJECTS = 8192


def encode_pending(bundle: SnapshotBundle) -> bytes:
    if len(bundle.manifest) < 24 or bundle.manifest[:8] != b"DPMAN001":
        raise ValueError("Invalid snapshot manifest")
    revision = bundle.manifest[8:24]
    if not any(revision):
        raise ValueError("Invalid pending revision")
    keys: set[tuple[bytes, bytes]] = set()
    for kind, objects in ((b"I", bundle.icons), (b"P", bundle.pages)):
        for key, _data in objects:
            if not re.fullmatch(r"[0-9a-f]{64}", key):
                raise ValueError("Invalid pending object key")
            item = (kind, bytes.fromhex(key))
            if item in keys:
                raise ValueError("Duplicate pending object")
            keys.add(item)
            if len(keys) > MAX_OBJECTS:
                raise ValueError("Too many pending snapshot objects")
    return MAGIC + revision + struct.pack("<I", len(keys)) + b"".join(kind + key for kind, key in sorted(keys))
