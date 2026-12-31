"""Stop-and-wait receiver for a bounded diagnostic snapshot."""

from __future__ import annotations

import re
import math
from typing import Literal

from .diagnostic_dump_codec import DumpEnd, DumpError, DumpMeta, DumpPart, parse_dump_frame


class DiagnosticDumpSession:
    def __init__(self, transfer: str, *, timeout: float = 2.0) -> None:
        if not re.fullmatch(r"[0-9a-f]{32}", transfer):
            raise ValueError("Invalid diagnostic transfer identifier")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Diagnostic timeout must be positive")
        self.transfer = transfer
        self.timeout = timeout
        self.status: Literal["idle", "receiving", "complete", "incomplete"] = "idle"
        self.error = ""
        self.records: list[bytes] = []
        self._record_count: int | None = None
        self._part_count: int | None = None
        self._parts: list[bytes] = []
        self._pending = b""
        self._deadline = 0.0
        self._retries = 0

    @property
    def partial_record(self) -> bytes:
        return b"".join(self._parts)

    def _request(self, command: str, now: float) -> bytes:
        self._pending = f"DREAMPAD/1 {command}\n".encode("ascii")
        self._deadline = now + self.timeout
        self._retries = 0
        return self._pending

    def start(self, now: float) -> bytes:
        if self.status != "idle":
            raise RuntimeError("Diagnostic dump session already started")
        self.status = "receiving"
        return self._request(f"DUMP_OPEN {self.transfer}", now)

    def accept(self, line: bytes, now: float) -> bytes | None:
        if self.status != "receiving":
            return None
        try:
            frame = parse_dump_frame(line)
        except ValueError:
            return None
        if frame.transfer != self.transfer:
            return None
        if isinstance(frame, DumpError):
            expected = (
                "open" if self._record_count is None else
                "finish" if len(self.records) == self._record_count else
                f"get-{len(self.records)}-{len(self._parts)}"
            )
            if frame.request == expected:
                self.fail(f"Device rejected diagnostic dump: {frame.reason}")
            return None
        if isinstance(frame, DumpMeta):
            if self._record_count is not None:
                return None
            self._record_count = frame.records
            return self._request(f"DUMP_GET {self.transfer} 0 0", now)
        if isinstance(frame, DumpEnd):
            if self._record_count is not None and len(self.records) == self._record_count:
                self.status = "complete"
                self._pending = b""
            return None
        if not isinstance(frame, DumpPart) or self._record_count is None:
            return None
        if len(self.records) >= self._record_count or frame.record != len(self.records):
            return None
        if frame.part != len(self._parts) or (
            self._part_count is not None and frame.parts != self._part_count
        ):
            return None
        self._part_count = frame.parts
        self._parts.append(frame.payload)
        if len(self._parts) == self._part_count:
            self.records.append(self.partial_record)
            self._parts.clear()
            self._part_count = None
        if len(self.records) == self._record_count:
            return self._request(f"DUMP_FINISH {self.transfer}", now)
        return self._request(f"DUMP_GET {self.transfer} {len(self.records)} {len(self._parts)}", now)

    def tick(self, now: float) -> bytes | None:
        if self.status != "receiving" or now < self._deadline:
            return None
        if self._retries == 3:
            self.fail("Diagnostic dump retry limit exceeded")
            return None
        self._retries += 1
        self._deadline = now + self.timeout
        return self._pending

    def sent(self, now: float) -> None:
        if self.status != "receiving":
            raise RuntimeError("Diagnostic dump is not receiving")
        self._deadline = now + self.timeout

    def fail(self, reason: str) -> None:
        if self.status == "receiving":
            self.status = "incomplete"
            self.error = reason
            self._pending = b""

    def disconnect(self) -> None:
        self.fail("Device disconnected during diagnostic dump")
