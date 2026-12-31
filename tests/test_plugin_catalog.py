import json

import pytest

from dreampad.freecad_package import build_freecad_package
import dreampad.plugin_catalog as catalog
from dreampad.plugin_package import read_package


@pytest.fixture
def package():
    return build_freecad_package()


def catalog_data(package, package_url="packages/1/"):
    plugin = read_package(package)
    return json.dumps({"schema_version": 1, "plugins": [{
        "id": plugin.identifier, "version": plugin.version, "name": plugin.name, "author": plugin.author,
        "description": plugin.description, "license": plugin.license, "package": package_url,
    }]}).encode()


def test_catalog_and_package_use_same_origin_and_match_metadata(monkeypatch, package):
    base = "https://example.test/store/catalog.json"
    payload = catalog_data(package)
    monkeypatch.setattr(catalog, "_read_url", lambda url, limit: (payload if url == base else package, url))
    entry = catalog.read_catalog(base)[0]
    assert entry.package_url == "https://example.test/store/packages/1/"
    assert catalog.download_package(base, entry) == package


@pytest.mark.parametrize("url", ["http://example.test/catalog.json", "https://user:pass@example.test/catalog.json"])
def test_catalog_rejects_insecure_or_credentialed_url(url):
    with pytest.raises(ValueError):
        catalog.read_catalog(url)


def test_catalog_rejects_cross_origin_packages(monkeypatch, package):
    url = "https://example.test/catalog.json"
    monkeypatch.setattr(catalog, "_read_url", lambda address, limit: (
        catalog_data(package, "https://other.test/extension.zip"), address,
    ))
    with pytest.raises(ValueError, match="another origin"):
        catalog.read_catalog(url)


def test_package_metadata_must_match_catalog(monkeypatch, package):
    url = "https://example.test/catalog.json"
    payload = json.loads(catalog_data(package))
    payload["plugins"][0]["name"] = "Misleading title"
    monkeypatch.setattr(catalog, "_read_url", lambda address, limit: (
        json.dumps(payload).encode() if address == url else package, address,
    ))
    entry = catalog.read_catalog(url)[0]
    with pytest.raises(ValueError, match="does not match"):
        catalog.download_package(url, entry)


def test_catalog_follows_same_origin_pages_and_rejects_loops(monkeypatch, package):
    base = "https://example.test/store/catalog.json"
    first = json.loads(catalog_data(package))
    first["next"] = "?page=2"
    second = {"schema_version": 1, "plugins": [], "next": None}
    monkeypatch.setattr(catalog, "_read_url", lambda url, limit: (
        json.dumps(second if "?page=2" in url else first).encode(), url,
    ))
    assert len(catalog.read_catalog(base)) == 1
    second["next"] = "?page=2"
    with pytest.raises(ValueError, match="pagination"):
        catalog.read_catalog(base)


def test_catalog_versions_sort_numerically_and_reject_invalid_versions(monkeypatch):
    base = "https://example.test/catalog.json"
    payload = json.dumps({
        "schema_version": 1,
        "plugins": [{
            "id": "dreampad.demo", "version": version, "name": "Demo", "author": "DreamApp",
            "description": "A demo", "license": "MIT", "package": "demo.zip",
        } for version in ("1.2.0", "1.10.0", "1.0.0")],
    }).encode()
    monkeypatch.setattr(catalog, "_read_url", lambda url, _limit: (payload, url))
    entries = catalog.read_catalog(base)
    assert sorted((entry.version for entry in entries), key=catalog.version_key, reverse=True) == [
        "1.10.0", "1.2.0", "1.0.0",
    ]
    with pytest.raises(ValueError, match="version"):
        catalog.version_key("01.2.0")
