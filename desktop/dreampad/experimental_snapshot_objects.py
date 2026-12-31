"""Versioned page descriptors and deduplicated icon objects for the isolated experiment."""

from dataclasses import dataclass
import hashlib
import re
import struct
from typing import Mapping
import zlib

from dreampad.device_probe import GRID_ICON_SIZE, HOME_ICON_SIZE, ICON_BLOB_BYTES, page_cache_key
from .experimental_prepared_page import PreparedPage

_MAGIC = b"DPPAGE01"
_TOKEN = b"0" * 32
_DIGEST = re.compile(rb"[0-9a-f]{64}")
_CRC = re.compile(rb"[0-9A-F]{8}")
_MAX_HEADERS = 22


@dataclass(frozen=True)
class SnapshotPage:
    key: str
    descriptor: bytes
    icons: Mapping[str, bytes]


def _header(frame: bytes) -> tuple[list[bytes], bytes]:
    header, separator, payload = frame.partition(b"\n")
    fields = header.split(b" ")
    if (not separator or len(header) >= 256 or len(fields) < 4
            or fields[0] != b"DREAMPAD/1" or fields[2:4] != [_TOKEN, _TOKEN]):
        raise ValueError("Invalid snapshot page frame")
    return fields, payload


def _icon_fields(fields: list[bytes]) -> tuple[bytes, str, int]:
    if (len(fields) != 8 or not fields[4].isdigit() or int(fields[4]) >= 20
            or not re.fullmatch(rb"[0-9A-F]{6}", fields[5])
            or not _CRC.fullmatch(fields[6]) or not _DIGEST.fullmatch(fields[7])):
        raise ValueError("Invalid snapshot icon reference")
    return fields[4], fields[7].decode("ascii"), int(fields[6], 16)


def _validate_icon(pixels: bytes, digest: str, crc: int, expected_size: int) -> None:
    if (len(pixels) != expected_size or zlib.crc32(pixels) != crc
            or hashlib.sha256(pixels).hexdigest() != digest):
        raise ValueError("Snapshot icon data does not match its reference")


def snapshot_page(prepared: PreparedPage) -> SnapshotPage:
    if prepared.encoding is None or not (
        prepared.encoding.fast_icons and prepared.encoding.cache_icons and prepared.encoding.fast_reference
    ):
        raise ValueError("Snapshot requires a cache-enabled prepared page")
    frames = prepared.bind(_TOKEN.decode(), _TOKEN.decode())
    expected_size = (HOME_ICON_SIZE if prepared.encoding.home else GRID_ICON_SIZE)
    icon_bytes = expected_size.width() * expected_size.height() * 2
    headers: list[bytes] = []
    icons: dict[str, bytes] = {}
    position = 0
    while position < len(frames):
        frame = frames[position]
        fields, payload = _header(frame)
        if payload or fields[1] not in (b"PAGE_BEGIN", b"TILE", b"ICON_TILE", b"PAGE_COMMIT"):
            raise ValueError("Unsupported snapshot page frame")
        headers.append(frame)
        position += 1
        if fields[1] != b"ICON_TILE":
            continue
        slot, digest, crc = _icon_fields(fields)
        chunks = bytearray()
        while position < len(frames):
            blob_fields, data = _header(frames[position])
            if blob_fields[1] != b"ICON_BLOB":
                break
            expected = min(ICON_BLOB_BYTES, icon_bytes - len(chunks))
            if (len(blob_fields) != 7 or blob_fields[4] != slot
                    or not blob_fields[5].isdigit() or int(blob_fields[5]) != len(chunks)
                    or not blob_fields[6].isdigit() or int(blob_fields[6]) != len(data)
                    or len(data) != expected or not data):
                raise ValueError("Invalid snapshot icon chunk")
            chunks.extend(data)
            position += 1
        pixels = bytes(chunks)
        _validate_icon(pixels, digest, crc, icon_bytes)
        if digest in icons and icons[digest] != pixels:
            raise ValueError("Conflicting snapshot icon data")
        icons[digest] = pixels
    if not 2 <= len(headers) <= _MAX_HEADERS:
        raise ValueError("Invalid snapshot page header count")
    descriptor = _MAGIC + bytes([len(headers)]) + b"".join(
        struct.pack("<H", len(header)) + header for header in headers
    )
    restored = restore_page(prepared.key, descriptor, icons)
    if restored.frames != tuple(frames):
        raise ValueError("Snapshot page does not reproduce the prepared frames")
    return SnapshotPage(prepared.key, descriptor, icons)


def restore_page(key: str, descriptor: bytes, icons: Mapping[str, bytes]) -> PreparedPage:
    if not re.fullmatch(r"[0-9a-f]{64}", key) or len(descriptor) < 9 or descriptor[:8] != _MAGIC:
        raise ValueError("Unsupported or invalid snapshot page descriptor")
    count = descriptor[8]
    if not 2 <= count <= _MAX_HEADERS:
        raise ValueError("Invalid snapshot page header count")
    offset = 9
    headers = []
    for _ in range(count):
        if offset + 2 > len(descriptor):
            raise ValueError("Truncated snapshot page descriptor")
        size = struct.unpack_from("<H", descriptor, offset)[0]
        offset += 2
        if not size or offset + size > len(descriptor):
            raise ValueError("Truncated snapshot page header")
        headers.append(descriptor[offset:offset + size])
        offset += size
    if offset != len(descriptor):
        raise ValueError("Unexpected trailing snapshot page data")
    first, first_payload = _header(headers[0])
    last, last_payload = _header(headers[-1])
    if (len(first) != 8 or first[1] != b"PAGE_BEGIN" or first[7] not in (b"G", b"H", b"M")
            or len(last) != 4 or last[1] != b"PAGE_COMMIT" or first_payload or last_payload):
        raise ValueError("Invalid snapshot page boundaries")
    size = HOME_ICON_SIZE if first[7] == b"H" else GRID_ICON_SIZE
    expected_size = size.width() * size.height() * 2
    frames = [headers[0]]
    for header in headers[1:-1]:
        fields, payload = _header(header)
        if payload or fields[1] not in (b"TILE", b"ICON_TILE") or first[7] == b"M":
            raise ValueError("Invalid snapshot page content")
        frames.append(header)
        if fields[1] == b"ICON_TILE":
            slot, digest, crc = _icon_fields(fields)
            if first[7] == b"H" and int(slot) >= 10:
                raise ValueError("Invalid Home snapshot icon slot")
            if digest not in icons:
                raise ValueError(f"Missing snapshot icon {digest}")
            pixels = icons[digest]
            _validate_icon(pixels, digest, crc, expected_size)
            for position in range(0, len(pixels), ICON_BLOB_BYTES):
                chunk = pixels[position:position + ICON_BLOB_BYTES]
                blob = (b"DREAMPAD/1 ICON_BLOB " + _TOKEN + b" " + _TOKEN + b" " + slot + b" " +
                        str(position).encode() + b" " + str(len(chunk)).encode() + b"\n" + chunk)
                frames.append(blob)
    frames.append(headers[-1])
    if page_cache_key(frames) != key:
        raise ValueError("Snapshot page does not match its cache key")
    return PreparedPage(key, tuple(frames))
