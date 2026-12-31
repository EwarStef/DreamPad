"""Example DreamPad integration: tap to count, long-press to reset."""

import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
from uuid import uuid4
import zlib


DIGITS = {
    "0": ("01110", "10001", "10011", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "10000", "11110", "00001", "00001", "11110"),
    "6": ("01110", "10000", "10000", "11110", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00001", "01110"),
}
SIZE = 256


def counter_png(count: int) -> bytes:
    text = str(count)
    if len(text) > 40:
        raise ValueError("Counter value is too large to display.")
    scale = min(23, 240 // (6 * len(text) - 1))
    width = (6 * len(text) - 1) * scale
    left = (SIZE - width) // 2
    top = (SIZE - 7 * scale) // 2
    rows = [bytearray(b"\x19\x36\x6b" * SIZE) for _ in range(SIZE)]
    for index, digit in enumerate(text):
        for y, line in enumerate(DIGITS[digit]):
            for x, pixel in enumerate(line):
                if pixel == "1":
                    start = (left + (index * 6 + x) * scale) * 3
                    for row in rows[top + y * scale:top + (y + 1) * scale]:
                        row[start:start + scale * 3] = b"\xff\xff\xff" * scale
    raw = b"".join(b"\0" + row for row in rows)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def main() -> None:
    request = json.load(sys.stdin)
    state = request["state"]
    count = state.get("count", 0)
    if type(count) is not int or count < 0:
        raise ValueError("Invalid saved counter.")
    icon_id = state.get("icon_id")
    if icon_id is None:
        icon_id = uuid4().hex
    elif not isinstance(icon_id, str) or not re.fullmatch(r"[0-9a-f]{32}", icon_id):
        raise ValueError("Invalid saved counter icon ID.")
    if request["event"] == "press":
        count += 1
    elif request["event"] == "long_press":
        count = 0
    else:
        raise ValueError("Unsupported event.")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is required for counter icons.")
    directory = Path(local_app_data) / "DreamPad" / "Counter"
    directory.mkdir(parents=True, exist_ok=True)
    icon = directory / f"{icon_id}.png"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
            temporary = Path(file.name)
            file.write(counter_png(count))
        os.replace(temporary, icon)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(json.dumps({"state": {"count": count, "icon_id": icon_id}, "badge": "READY",
                      "message": f"Count: {count}", "icon": str(icon)}))


if __name__ == "__main__":
    main()
