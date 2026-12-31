"""Build a deduplicated snapshot from already prepared immutable pages."""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from dreampad.adaptive_cache import PageRef
from .experimental_prepared_page import PreparedPage, prepare_page
from .experimental_snapshot_manifest import ManifestPage, encode_manifest
from .experimental_snapshot_objects import snapshot_page
from .prefetch_scheduler import PrefetchTarget


@dataclass(frozen=True)
class SnapshotBundle:
    manifest: bytes
    icons: tuple[tuple[str, bytes], ...]
    pages: tuple[tuple[str, bytes], ...]


def build_snapshot(
    revision: str, pages: Iterable[tuple[PageRef, PreparedPage]], *, max_bytes: int | None = None,
) -> SnapshotBundle:
    records: list[ManifestPage] = []
    icons: dict[str, bytes] = {}
    descriptors: dict[str, bytes] = {}
    total = 0
    for reference, prepared in pages:
        encoding = prepared.encoding
        if encoding is None or encoding.page.id != reference.page_id:
            raise ValueError("Prepared page does not match its snapshot reference")
        stored = snapshot_page(prepared)
        if stored.key in descriptors and descriptors[stored.key] != stored.descriptor:
            raise ValueError("Conflicting snapshot page data")
        if stored.key not in descriptors:
            total += len(stored.descriptor)
        descriptors[stored.key] = stored.descriptor
        for key, pixels in stored.icons.items():
            if key in icons and icons[key] != pixels:
                raise ValueError("Conflicting snapshot icon data")
            if key not in icons:
                total += len(pixels)
            icons[key] = pixels
        if max_bytes is not None and total > max_bytes:
            raise ValueError("Snapshot exceeds the experimental memory budget")
        records.append(ManifestPage(reference, encoding.index, encoding.count, stored.key))
        if len(records) > 4096:
            raise ValueError("Snapshot exceeds the 4096-page manifest limit")
    manifest = encode_manifest(revision, records)
    if max_bytes is not None and total + len(manifest) > max_bytes:
        raise ValueError("Snapshot exceeds the experimental memory budget")
    return SnapshotBundle(manifest,
                          tuple(sorted(icons.items())), tuple(sorted(descriptors.items())))


def prepare_snapshot(
    revision: str,
    targets: Iterable[tuple[PageRef, PrefetchTarget]],
    *,
    icon_base: Path,
    clock_supported: bool,
    icon_background: str | None,
    max_bytes: int | None = None,
) -> SnapshotBundle:
    def prepared_pages() -> Iterable[tuple[PageRef, PreparedPage]]:
        for reference, target in targets:
            yield reference, prepare_page(
                target.page, target.index, target.count, target.buttons, icon_base=icon_base,
                fast_icons=True, cache_icons=True, fast_reference=True, clock_supported=clock_supported,
                home=target.home, icon_background=icon_background,
            )

    return build_snapshot(revision, prepared_pages(), max_bytes=max_bytes)
