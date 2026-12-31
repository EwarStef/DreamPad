"""Canonical bounded manifest for an isolated local-page snapshot."""

from dataclasses import dataclass
import re
import struct
from typing import Iterable

from dreampad.adaptive_cache import PageRef

MAGIC = b"DPMAN001"
MAX_MANIFEST_BYTES = 512 * 1024
MAX_PAGES = 4096
MAX_ID_BYTES = 256
MAX_PROFILE_PAGES = 10000


@dataclass(frozen=True)
class ManifestPage:
    reference: PageRef
    index: int
    count: int
    key: str


def encode_manifest(revision: str, pages: Iterable[ManifestPage]) -> bytes:
    if not re.fullmatch(r"[0-9a-f]{32}", revision) or revision == "0" * 32:
        raise ValueError("Invalid snapshot revision identifier")
    records = []
    for page in pages:
        profile_id = page.reference.profile_id.encode("utf-8")
        page_id = page.reference.page_id.encode("utf-8")
        if (not 1 <= len(profile_id) <= MAX_ID_BYTES or not 1 <= len(page_id) <= MAX_ID_BYTES
                or type(page.index) is not int or type(page.count) is not int
                or not 0 <= page.index < page.count <= MAX_PROFILE_PAGES
                or not re.fullmatch(r"[0-9a-f]{64}", page.key)):
            raise ValueError("Invalid snapshot page metadata")
        records.append((profile_id, page_id, page))
        if len(records) > MAX_PAGES:
            raise ValueError("Snapshot has too many pages")
    records.sort(key=lambda item: (item[0], item[1]))
    previous_profile = None
    previous_page = None
    expected_count = 0
    indexes: set[int] = set()
    parts = [MAGIC, bytes.fromhex(revision), struct.pack("<I", len(records))]
    for profile_id, page_id, page in records:
        if profile_id != previous_profile:
            if previous_profile is not None and len(indexes) != expected_count:
                raise ValueError("Snapshot profile pages are incomplete")
            previous_profile, previous_page = profile_id, None
            expected_count = page.count
            indexes.clear()
        if (page_id == previous_page or page.count != expected_count or page.index in indexes):
            raise ValueError("Duplicate or inconsistent snapshot page")
        previous_page = page_id
        indexes.add(page.index)
        parts.extend((struct.pack("<HHHH", len(profile_id), len(page_id), page.index, page.count),
                      profile_id, page_id, bytes.fromhex(page.key)))
    if previous_profile is not None and len(indexes) != expected_count:
        raise ValueError("Snapshot profile pages are incomplete")
    data = b"".join(parts)
    if len(data) > MAX_MANIFEST_BYTES:
        raise ValueError("Snapshot manifest exceeds its size limit")
    return data
