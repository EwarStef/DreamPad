"""Decode bounded diagnostic dump frames with transport integrity checks."""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass


MAX_RECORDS = 512
MAX_PARTS = 8
MAX_PART_BYTES = 256
_TOKEN = re.compile(rb"[0-9a-f]{32}")
_NUMBER = re.compile(rb"0|[1-9][0-9]{0,2}")
_CHECKSUM = re.compile(rb"[0-9A-F]{8}")
_HEX = re.compile(rb"[0-9a-f]+")
_ERRORS = frozenset({b"busy", b"no-memory", b"expired", b"invalid-request", b"serialization"})


@dataclass(frozen=True)
class DumpMeta:
    transfer: str
    records: int


@dataclass(frozen=True)
class DumpPart:
    transfer: str
    record: int
    part: int
    parts: int
    payload: bytes


@dataclass(frozen=True)
class DumpEnd:
    transfer: str


@dataclass(frozen=True)
class DumpError:
    transfer: str
    request: str
    reason: str


def _number(value: bytes, limit: int) -> int:
    if not _NUMBER.fullmatch(value):
        raise ValueError("Invalid diagnostic dump number")
    number = int(value)
    if number >= limit:
        raise ValueError("Diagnostic dump number exceeds its limit")
    return number


def parse_dump_frame(line: bytes) -> DumpMeta | DumpPart | DumpEnd | DumpError:
    if len(line) > 1024:
        raise ValueError("Diagnostic dump frame exceeds the line limit")
    fields = line.split(b" ")
    if len(fields) not in (4, 5, 6, 8) or fields[0] != b"DREAMPAD/1" or not _TOKEN.fullmatch(fields[2]):
        raise ValueError("Invalid diagnostic dump frame")
    transfer = fields[2]
    if fields[1] == b"DUMP_META" and len(fields) == 5:
        count = _number(fields[3], MAX_RECORDS + 1)
        if not count:
            raise ValueError("Diagnostic dump has no records")
        canonical = b"META " + transfer + b" " + fields[3]
        result: DumpMeta | DumpPart | DumpEnd | DumpError = DumpMeta(transfer.decode("ascii"), count)
        checksum = fields[4]
    elif fields[1] == b"DUMP_ERROR" and len(fields) == 6 and fields[4] in _ERRORS:
        request = fields[3]
        if request not in (b"open", b"finish"):
            pieces = request.split(b"-")
            if len(pieces) != 3 or pieces[0] != b"get":
                raise ValueError("Invalid diagnostic dump error request")
            _number(pieces[1], MAX_RECORDS)
            _number(pieces[2], MAX_PARTS)
        canonical = b"ERROR " + transfer + b" " + request + b" " + fields[4]
        result = DumpError(transfer.decode("ascii"), request.decode("ascii"), fields[4].decode("ascii"))
        checksum = fields[5]
    elif fields[1] == b"DUMP_END" and len(fields) == 4:
        canonical = b"END " + transfer
        result = DumpEnd(transfer.decode("ascii"))
        checksum = fields[3]
    elif fields[1] == b"DUMP_PART" and len(fields) == 8:
        record = _number(fields[3], MAX_RECORDS)
        part = _number(fields[4], MAX_PARTS)
        parts = _number(fields[5], MAX_PARTS + 1)
        checksum, encoded = fields[6], fields[7]
        if not parts or part >= parts or not _HEX.fullmatch(encoded) or len(encoded) > MAX_PART_BYTES * 2:
            raise ValueError("Invalid diagnostic dump part")
        try:
            payload = bytes.fromhex(encoded.decode("ascii"))
        except ValueError as exc:
            raise ValueError("Invalid diagnostic dump payload") from exc
        canonical = b"PART " + transfer + b" " + b" ".join(fields[3:6]) + b" " + payload
        result = DumpPart(transfer.decode("ascii"), record, part, parts, payload)
    else:
        raise ValueError("Unknown diagnostic dump frame")
    if not _CHECKSUM.fullmatch(checksum) or int(checksum, 16) != zlib.crc32(canonical):
        raise ValueError("Diagnostic dump checksum mismatch")
    return result
