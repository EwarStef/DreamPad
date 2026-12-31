"""Prepare immutable page frames for the isolated synchronization experiment."""

from dataclasses import dataclass
from pathlib import Path
import re

from dreampad.device_probe import encode_page_frames, page_cache_key
from dreampad.profiles import Button, Page

_PLACEHOLDER = "0" * 32


@dataclass(frozen=True)
class PageEncoding:
    page: Page
    index: int
    count: int
    buttons: tuple[Button, ...]
    icon_base: Path | None
    fast_icons: bool
    cache_icons: bool
    fast_reference: bool
    clock_supported: bool
    home: bool
    icon_background: str | None


@dataclass(frozen=True)
class PreparedPage:
    key: str
    frames: tuple[bytes, ...]
    encoding: PageEncoding | None = None

    def bind(self, nonce: str, transfer: str) -> list[bytes]:
        if not re.fullmatch(r"[0-9a-f]{32}", nonce) or not re.fullmatch(r"[0-9a-f]{32}", transfer):
            raise ValueError("Invalid USB transfer token.")
        bound = []
        for frame in self.frames:
            header, separator, payload = frame.partition(b"\n")
            fields = header.split(b" ")
            if (not separator or len(fields) < 4 or fields[0] != b"DREAMPAD/1"
                    or fields[2:4] != [_PLACEHOLDER.encode(), _PLACEHOLDER.encode()]):
                raise ValueError("Invalid prepared page frame.")
            fields[2:4] = [nonce.encode(), transfer.encode()]
            bound.append(b" ".join(fields) + separator + payload)
        if page_cache_key(bound) != self.key:
            raise ValueError("Prepared page no longer matches its cache key.")
        return bound


def prepare_page(
    page: Page, index: int, count: int, buttons: tuple[Button, ...], *,
    icon_base: Path, fast_icons: bool, cache_icons: bool, fast_reference: bool,
    clock_supported: bool, home: bool, icon_background: str | None,
) -> PreparedPage:
    frames = encode_page_frames(
        _PLACEHOLDER, _PLACEHOLDER, index, count, page, buttons, icon_base=icon_base,
        fast_icons=fast_icons, cache_icons=cache_icons, fast_reference=fast_reference,
        clock_supported=clock_supported, home=home, icon_background=icon_background,
    )
    encoding = PageEncoding(page, index, count, buttons, icon_base, fast_icons, cache_icons,
                            fast_reference, clock_supported, home, icon_background)
    return PreparedPage(page_cache_key(frames), tuple(frames), encoding)
