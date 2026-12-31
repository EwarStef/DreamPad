"""Bounded marketplace requests with same-origin package downloads."""

from dataclasses import dataclass
import ipaddress
import json
import re
from urllib.parse import urljoin, urlsplit

from PySide6.QtCore import QObject, QRunnable, Signal

from .plugin_package import MAX_PACKAGE_BYTES, read_package
from .website import _read_url, validate_url

MAX_CATALOG_BYTES = 1024 * 1024
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")


def version_key(version: str) -> tuple[int, int, int]:
    if not isinstance(version, str) or not _VERSION.fullmatch(version):
        raise ValueError("Invalid marketplace extension version.")
    major, minor, patch = (int(part) for part in version.split("."))
    return major, minor, patch


@dataclass(frozen=True)
class CatalogEntry:
    identifier: str
    version: str
    name: str
    author: str
    description: str
    license: str
    package_url: str


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(validate_url(url))
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme == "http":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if not loopback:
            raise ValueError("Marketplace requires HTTPS, except for local testing.")
    return scheme, host, parts.port or (443 if scheme == "https" else 80)


def read_catalog(url: str) -> list[CatalogEntry]:
    origin = _origin(url)
    current_url = url
    visited: set[str] = set()
    entries: list[CatalogEntry] = []
    seen: set[tuple[str, str]] = set()
    for _ in range(20):
        if current_url in visited or _origin(current_url) != origin:
            raise ValueError("Invalid marketplace pagination.")
        visited.add(current_url)
        data, final_url = _read_url(current_url, MAX_CATALOG_BYTES)
        if _origin(final_url) != origin:
            raise ValueError("Marketplace redirected to another origin.")
        try:
            content = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError(f"Invalid marketplace catalog: {exc}") from exc
        if (not isinstance(content, dict) or type(content.get("schema_version")) is not int
                or content["schema_version"] != 1 or not isinstance(content.get("plugins"), list)
                or len(entries) + len(content["plugins"]) > 1000):
            raise ValueError("Invalid or oversized marketplace catalog.")
        for item in content["plugins"]:
            if not isinstance(item, dict):
                raise ValueError("Invalid marketplace entry.")
            values = [item.get(key) for key in ("id", "version", "name", "author", "description", "license", "package")]
            if not all(isinstance(value, str) and value.strip() for value in values):
                raise ValueError("Invalid marketplace entry.")
            if any(len(value) > limit for value, limit in zip(values, (100, 40, 100, 100, 1000, 200, 2048))):
                raise ValueError("Marketplace entry exceeds the size limit.")
            version_key(values[1])
            package_url = urljoin(final_url, values[6])
            if _origin(package_url) != origin:
                raise ValueError("Extension package is hosted on another origin.")
            entry = CatalogEntry(*values[:6], package_url)
            key = (entry.identifier, entry.version)
            if key in seen:
                raise ValueError("Duplicate marketplace entry.")
            seen.add(key)
            entries.append(entry)
        next_page = content.get("next")
        if next_page is None:
            return entries
        if not isinstance(next_page, str) or not next_page or len(next_page) > 2048:
            raise ValueError("Invalid marketplace pagination.")
        current_url = urljoin(final_url, next_page)
    raise ValueError("Marketplace catalog has too many pages.")


def download_package(catalog_url: str, entry: CatalogEntry) -> bytes:
    origin = _origin(catalog_url)
    if _origin(entry.package_url) != origin:
        raise ValueError("Extension package is hosted on another origin.")
    data, final_url = _read_url(entry.package_url, MAX_PACKAGE_BYTES)
    if _origin(final_url) != origin:
        raise ValueError("Extension package redirected to another origin.")
    package = read_package(data)
    if (package.identifier, package.version, package.name, package.author, package.description, package.license) != (
        entry.identifier, entry.version, entry.name, entry.author, entry.description, entry.license,
    ):
        raise ValueError("Extension package does not match the catalog.")
    return data


class MarketplaceSignals(QObject):
    finished = Signal(int, str, object, str)


class MarketplaceFetch(QRunnable):
    def __init__(self, request_id: int, url: str, signals: MarketplaceSignals,
                 entry: CatalogEntry | None = None) -> None:
        super().__init__()
        self.request_id = request_id
        self.url = url
        self.signals = signals
        self.entry = entry

    def run(self) -> None:
        kind = "package" if self.entry is not None else "catalog"
        try:
            result = download_package(self.url, self.entry) if self.entry is not None else read_catalog(self.url)
        except (OSError, ValueError) as exc:
            self.signals.finished.emit(self.request_id, kind, None, str(exc))
        else:
            self.signals.finished.emit(self.request_id, kind, result, "")
