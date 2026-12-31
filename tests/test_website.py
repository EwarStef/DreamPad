import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage

from dreampad import website


@pytest.mark.parametrize("value", ["", "file:///test", "https://user:pass@example.com", "https://x:bad", "https://x/a b"])
def test_website_rejects_unsafe_or_invalid_urls(value):
    with pytest.raises(ValueError):
        website.validate_url(value)


def test_opens_valid_url_and_reports_launch_failure(monkeypatch):
    opened = []
    monkeypatch.setattr(website.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True)
    website.open_website(" https://example.com/path ")
    assert opened == ["https://example.com/path"]
    monkeypatch.setattr(website.QDesktopServices, "openUrl", lambda _url: False)
    with pytest.raises(OSError):
        website.open_website("https://example.com")


def test_fetches_declared_icon_and_falls_back_to_site_favicon(monkeypatch):
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    png = bytes(buffer.data())
    requested = []

    def read(url, limit):
        requested.append(url)
        if url == "https://example.com/page":
            return b'<link rel="shortcut icon" href="/missing.png">', url
        if url.endswith("/missing.png"):
            raise OSError("not found")
        return png, url

    monkeypatch.setattr(website, "_read_url", read)
    result = website.fetch_website_icon("https://example.com/page")
    assert not result.isNull() and result.pixelColor(0, 0) == QColor("blue")
    assert requested == ["https://example.com/page", "https://example.com/missing.png",
                         "https://example.com/favicon.ico"]


def test_favicon_failure_is_reported(monkeypatch):
    def read(url, limit):
        if url.endswith("/"):
            return b"<html></html>", url
        raise OSError("not found")

    monkeypatch.setattr(website, "_read_url", read)
    with pytest.raises(OSError, match="usable website icon"):
        website.fetch_website_icon("https://example.com/")


def test_fetches_icon_from_local_http_server():
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    png = bytes(buffer.data())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = png if self.path == "/icon.png" else b'<link rel="icon" href="/icon.png">'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        result = website.fetch_website_icon(f"http://127.0.0.1:{server.server_port}/")
        assert result.pixelColor(0, 0) == QColor("red")
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_icon_requests_do_not_follow_cross_host_references(monkeypatch):
    requested = []

    def read(url, limit):
        requested.append(url)
        if url == "https://example.com/":
            return b'<link rel="icon" href="http://127.0.0.1/private">', url
        raise OSError("no favicon")

    monkeypatch.setattr(website, "_read_url", read)
    with pytest.raises(OSError, match="Cross-site"):
        website.fetch_website_icon("https://example.com/")
    assert requested == ["https://example.com/", "https://example.com/favicon.ico"]
