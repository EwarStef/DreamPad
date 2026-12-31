"""Host-side state for one cache-pin transaction."""

from dataclasses import dataclass
import re
from collections.abc import Sequence

from .experimental_pin_frames import encode_pin_frames


@dataclass(frozen=True)
class PinProgress:
    complete: bool
    next_frame: bytes | None


class PinTransaction:
    def __init__(
        self, nonce: str, transfer: str, displayed: str, revision: int, keys: Sequence[str],
        routes: Sequence[tuple[str, str, str]] | None = None, *, source_key: str | None = None,
        extended_routes: bool = False,
    ) -> None:
        self.frames = encode_pin_frames(
            nonce, transfer, displayed, revision, keys, routes, source_key=source_key,
            extended_routes=extended_routes,
        )
        self.nonce = nonce.encode("ascii")
        self.transfer = transfer.encode("ascii")
        self._position = 0
        self._active = True

    @property
    def first_frame(self) -> bytes:
        return self.frames[0]

    @property
    def active(self) -> bool:
        return self._active

    def cancel(self) -> None:
        self._active = False

    def accept(self, line: bytes) -> PinProgress | None:
        if not self._active:
            return None
        parts = line.split(b" ")
        if len(parts) < 3 or parts[0] != b"DREAMPAD/1" or parts[2] != self.nonce:
            return None
        if parts[1] == b"CACHE_PIN_ERROR":
            self._active = False
            raise RuntimeError("Device rejected the cache pin transaction.")
        if parts[1] not in (b"CACHE_PIN_NEXT", b"CACHE_PIN_OK") or len(parts) < 4:
            return None
        if parts[3] != self.transfer:
            return None
        if len(parts) != 5 or not re.fullmatch(rb"[0-9]{1,10}", parts[4]):
            self._active = False
            raise ValueError("Invalid cache pin acknowledgement.")
        sequence = int(parts[4])
        commit = self._position == len(self.frames) - 1
        expected = len(self.frames) - 2 if commit else self._position
        if parts[1] == b"CACHE_PIN_NEXT" and (sequence < expected or (commit and sequence == expected)):
            return None
        if sequence != expected or (parts[1] == b"CACHE_PIN_OK") != commit:
            self._active = False
            raise ValueError("Out-of-order cache pin acknowledgement.")
        if commit:
            self._active = False
            return PinProgress(True, None)
        self._position += 1
        return PinProgress(False, self.frames[self._position])
