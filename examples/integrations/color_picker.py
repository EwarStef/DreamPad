"""Sample the screen pixel under the cursor and display its color."""

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import zlib

_COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")


def color_png(rgb: tuple[int, int, int]) -> bytes:
    width, height = 256, 140
    color = "{:02X}{:02X}{:02X}".format(*rgb)
    channels = [component / 255 for component in rgb]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
              for value in channels]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    foreground = 0x000000 if luminance > 0.179 else 0xFFFFFF
    pixels = render_color_text(color, rgb, foreground, width, height)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\0" + pixels[y * width * 3:(y + 1) * width * 3] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def render_color_text(text: str, rgb: tuple[int, int, int], foreground: int, width: int, height: int) -> bytes:
    if os.name != "nt":
        raise OSError("Color picker text rendering requires Windows.")

    class BitmapInfoHeader(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG),
                    ("planes", wintypes.WORD), ("bit_count", wintypes.WORD), ("compression", wintypes.DWORD),
                    ("image_size", wintypes.DWORD), ("x_pixels", wintypes.LONG), ("y_pixels", wintypes.LONG),
                    ("colors_used", wintypes.DWORD), ("colors_important", wintypes.DWORD)]

    class BitmapInfo(ctypes.Structure):
        _fields_ = [("header", BitmapInfoHeader), ("colors", wintypes.DWORD * 3)]

    class TextMetric(ctypes.Structure):
        _fields_ = [(name, wintypes.LONG) for name in (
            "height", "ascent", "descent", "internal_leading", "external_leading", "average_width",
            "max_width", "weight", "overhang", "aspect_x", "aspect_y",
        )] + [(name, wintypes.WCHAR) for name in ("first", "last", "default", "break_char")] + [
            (name, wintypes.BYTE) for name in ("italic", "underlined", "struck_out", "pitch", "charset")
        ]

    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi32.AddFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    gdi32.AddFontResourceExW.restype = ctypes.c_int
    gdi32.RemoveFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    gdi32.RemoveFontResourceExW.restype = wintypes.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BitmapInfo), wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wintypes.DWORD] * 8 + [wintypes.LPCWSTR]
    gdi32.CreateFontW.restype = wintypes.HANDLE
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HANDLE]
    gdi32.SelectObject.restype = wintypes.HANDLE
    gdi32.DeleteObject.argtypes = [wintypes.HANDLE]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.GetTextExtentPoint32W.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int,
                                            ctypes.POINTER(wintypes.SIZE)]
    gdi32.GetTextExtentPoint32W.restype = wintypes.BOOL
    gdi32.GetTextFaceW.argtypes = [wintypes.HDC, ctypes.c_int, wintypes.LPWSTR]
    gdi32.GetTextFaceW.restype = ctypes.c_int
    gdi32.GetTextMetricsW.argtypes = [wintypes.HDC, ctypes.POINTER(TextMetric)]
    gdi32.GetTextMetricsW.restype = wintypes.BOOL
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.SetTextColor.restype = wintypes.COLORREF
    gdi32.GdiFlush.restype = wintypes.BOOL
    gdi32.TextOutW.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.LPCWSTR, ctypes.c_int]
    gdi32.TextOutW.restype = wintypes.BOOL

    font_path = str(Path(__file__).with_name("Montserrat-Bold.ttf"))
    if not gdi32.AddFontResourceExW(font_path, 0x10, None):
        raise OSError(f"Cannot load the bundled Montserrat Bold font: {font_path}")
    dc = bitmap = old_bitmap = font = old_font = None
    try:
        dc = gdi32.CreateCompatibleDC(None)
        if not dc:
            raise ctypes.WinError(ctypes.get_last_error())
        canvas_width, canvas_height = width * 4, height * 2
        info = BitmapInfo()
        info.header.size = ctypes.sizeof(BitmapInfoHeader)
        info.header.width, info.header.height = canvas_width, -canvas_height
        info.header.planes, info.header.bit_count = 1, 32
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
        if not bitmap or not bits.value:
            raise ctypes.WinError(ctypes.get_last_error())
        old_bitmap = gdi32.SelectObject(dc, bitmap)
        if not old_bitmap or old_bitmap == ctypes.c_void_p(-1).value:
            raise OSError("Cannot select the color picker bitmap.")
        if not gdi32.SetBkMode(dc, 1) or gdi32.SetTextColor(dc, foreground) == 0xFFFFFFFF:
            raise OSError("Cannot set the color picker text style.")
        background_pixel = bytes((rgb[2], rgb[1], rgb[0], 0))
        background = background_pixel * (canvas_width * canvas_height)

        def draw_at_size(size: int) -> tuple[bytes, tuple[int, int, int, int]]:
            nonlocal font, old_font
            candidate = gdi32.CreateFontW(-size, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Montserrat")
            if not candidate:
                raise ctypes.WinError(ctypes.get_last_error())
            previous = gdi32.SelectObject(dc, candidate)
            if not previous or previous == ctypes.c_void_p(-1).value:
                gdi32.DeleteObject(candidate)
                raise OSError("Cannot select the Montserrat Bold font.")
            if font:
                gdi32.DeleteObject(font)
            else:
                old_font = previous
            font = candidate
            extent = wintypes.SIZE()
            if not gdi32.GetTextExtentPoint32W(dc, text, len(text), ctypes.byref(extent)):
                raise ctypes.WinError(ctypes.get_last_error())
            if extent.cx + 20 >= canvas_width or extent.cy + 20 >= canvas_height:
                raise OSError("Color picker text exceeds the rendering canvas.")
            face = ctypes.create_unicode_buffer(64)
            metrics = TextMetric()
            if (not gdi32.GetTextFaceW(dc, len(face), face) or face.value != "Montserrat"
                    or not gdi32.GetTextMetricsW(dc, ctypes.byref(metrics)) or metrics.weight < 700):
                raise OSError("The bundled Montserrat Bold font was not selected.")
            ctypes.memmove(bits, background, len(background))
            if not gdi32.TextOutW(dc, 10, 10, text, len(text)) or not gdi32.GdiFlush():
                raise OSError("Cannot draw the color picker text.")
            bgra = ctypes.string_at(bits, len(background))
            positions = [(x, y) for y in range(extent.cy + 20) for x in range(extent.cx + 20)
                         if bgra[(y * canvas_width + x) * 4:(y * canvas_width + x + 1) * 4]
                         != background_pixel]
            if not positions:
                raise OSError("Color picker text is empty.")
            return bgra, (min(x for x, _ in positions), min(y for _, y in positions),
                          max(x for x, _ in positions) + 1, max(y for _, y in positions) + 1)

        size = 100
        pixels, bounds = draw_at_size(size)
        ink_width, ink_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        size = max(1, int(size * min((width - 8) / ink_width, (height - 8) / ink_height)))
        while True:
            pixels, bounds = draw_at_size(size)
            ink_width, ink_height = bounds[2] - bounds[0], bounds[3] - bounds[1]
            if ink_width <= width - 8 and ink_height <= height - 8:
                break
            size -= 1
            if size < 1:
                raise OSError("Cannot fit the color text in the icon.")

        left, top = (width - ink_width) // 2, (height - ink_height) // 2
        rows = [bytearray(bytes(rgb) * width) for _ in range(height)]
        for y in range(ink_height):
            start = ((bounds[1] + y) * canvas_width + bounds[0]) * 4
            source = pixels[start:start + ink_width * 4]
            row = bytearray(ink_width * 3)
            row[0::3], row[1::3], row[2::3] = source[2::4], source[1::4], source[0::4]
            rows[top + y][left * 3:(left + ink_width) * 3] = row
        return b"".join(rows)
    finally:
        if old_font:
            gdi32.SelectObject(dc, old_font)
        if font:
            gdi32.DeleteObject(font)
        if old_bitmap:
            gdi32.SelectObject(dc, old_bitmap)
        if bitmap:
            gdi32.DeleteObject(bitmap)
        if dc:
            gdi32.DeleteDC(dc)
        gdi32.RemoveFontResourceExW(font_path, 0x10, None)


def save_color_icon(rgb: tuple[int, int, int]) -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is required for color picker icons.")
    directory = Path(local_app_data) / "DreamPad" / "ColorPicker"
    directory.mkdir(parents=True, exist_ok=True)
    icon = directory / ("{:02X}{:02X}{:02X}.png".format(*rgb))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
            temporary = Path(file.name)
            file.write(color_png(rgb))
        os.replace(temporary, icon)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return icon


def sample_cursor_color() -> tuple[int, int, int]:
    if os.name != "nt":
        raise OSError("Screen color sampling requires Windows.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.GetPhysicalCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetPhysicalCursorPos.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    gdi32.GetPixel.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.GetPixel.restype = wintypes.COLORREF

    previous_context = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
    if not previous_context:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        point = wintypes.POINT()
        if not user32.GetPhysicalCursorPos(ctypes.byref(point)):
            raise ctypes.WinError(ctypes.get_last_error())
        dc = user32.GetDC(None)
        if not dc:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            colorref = int(gdi32.GetPixel(dc, point.x, point.y))
            if colorref == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error(), "Cannot sample the screen pixel under the cursor.")
            return colorref & 0xFF, (colorref >> 8) & 0xFF, (colorref >> 16) & 0xFF
        finally:
            user32.ReleaseDC(None, dc)
    finally:
        if not user32.SetThreadDpiAwarenessContext(previous_context):
            raise ctypes.WinError(ctypes.get_last_error())


def main() -> None:
    request = json.load(sys.stdin)
    if (not isinstance(request, dict) or request.get("version") != 1
            or request.get("event") not in ("press", "long_press")
            or not isinstance(request.get("state"), dict)):
        raise ValueError("Invalid color picker request.")
    rgb = sample_cursor_color()
    color = "#{:02X}{:02X}{:02X}".format(*rgb)
    if not _COLOR.fullmatch(color):
        raise ValueError("Invalid sampled screen color.")
    icon = save_color_icon(rgb)
    print(json.dumps({
        "state": {"color": color},
        "badge": "READY",
        "message": f"Sampled {color}. Press the button again to sample another color.",
        "icon": str(icon),
    }))


if __name__ == "__main__":
    main()
