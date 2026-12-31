"""Website actions and bounded retrieval of a site's own icon."""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, QSize, Qt, Signal
from PySide6.QtGui import QDesktopServices, QImage, QImageReader
from PySide6.QtCore import QUrl

from .url_validation import validate_url

MAX_PAGE_BYTES = 512 * 1024
MAX_ICON_BYTES = 2 * 1024 * 1024


def open_website(value: str) -> None:
    url = validate_url(value)
    if not QDesktopServices.openUrl(QUrl(url)):
        raise OSError("Windows could not open the website in a browser.")


class _IconLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "link":
            return
        fields = dict(attrs)
        rel = (fields.get("rel") or "").lower().split()
        href = fields.get("href")
        if "icon" in rel and href and len(self.links) < 3:
            self.links.append(href)


def _same_site(first: str, second: str) -> bool:
    a, b = urlsplit(validate_url(first)), urlsplit(validate_url(second))
    host_a = (a.hostname or "").lower()
    host_b = (b.hostname or "").lower()
    if host_a != host_b or (a.scheme.lower() == "https" and b.scheme.lower() != "https"):
        return False
    return a.port == b.port or (a.port is None and b.port is None)


class _SafeRedirect(HTTPRedirectHandler):
    def __init__(self, origin: str) -> None:
        super().__init__()
        self.origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _same_site(self.origin, newurl):
            raise ValueError("Website redirects to another site or downgrades HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_url(url: str, limit: int) -> tuple[bytes, str]:
    request = Request(validate_url(url), headers={"User-Agent": "DreamPad/0.1"})
    try:
        with build_opener(_SafeRedirect(url)).open(request, timeout=5) as response:
            final_url = validate_url(response.geturl())
            data = response.read(limit + 1)
    except (OSError, URLError, HTTPError) as exc:
        raise OSError(f"Could not download website data: {exc}") from exc
    if len(data) > limit:
        raise ValueError("Website data exceeds the allowed size.")
    return data, final_url


def _decode_icon(data: bytes) -> QImage:
    buffer = QBuffer()
    buffer.setData(data)
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        raise ValueError("Cannot read the website icon.")
    reader = QImageReader(buffer)
    reader.setDecideFormatFromContent(True)
    dimensions = reader.size()
    if not dimensions.isValid() or dimensions.width() > 4096 or dimensions.height() > 4096:
        raise ValueError("Website icon has invalid or excessive dimensions.")
    reader.setScaledSize(dimensions.scaled(QSize(256, 256), Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    if image.isNull():
        raise ValueError(f"Cannot decode website icon: {reader.errorString()}")
    return image


def fetch_website_icon(value: str) -> QImage:
    url = validate_url(value)
    page, final_url = _read_url(url, MAX_PAGE_BYTES)
    parser = _IconLinks()
    parser.feed(page.decode("utf-8", errors="replace"))
    candidates = [urljoin(final_url, href) for href in parser.links]
    candidates.append(urljoin(final_url, "/favicon.ico"))
    errors = []
    for candidate in dict.fromkeys(candidates):
        try:
            if not _same_site(final_url, candidate):
                raise ValueError("Cross-site website icons are not downloaded automatically.")
            data, _ = _read_url(candidate, MAX_ICON_BYTES)
            return _decode_icon(data)
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    raise OSError(f"Could not retrieve a usable website icon: {'; '.join(errors)}")


class IconFetchSignals(QObject):
    finished = Signal(int, object, str)


class IconFetch(QRunnable):
    def __init__(self, request_id: int, url: str, signals: IconFetchSignals) -> None:
        super().__init__()
        self.request_id = request_id
        self.url = url
        self.signals = signals

    def run(self) -> None:
        try:
            image = fetch_website_icon(self.url)
        except (OSError, ValueError) as exc:
            self.signals.finished.emit(self.request_id, None, str(exc))
        else:
            self.signals.finished.emit(self.request_id, image, "")
