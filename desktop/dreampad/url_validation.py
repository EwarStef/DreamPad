"""Website address validation shared by desktop and marketplace services."""

from urllib.parse import urlsplit


def validate_url(value: str) -> str:
    url = value.strip()
    if not url or any(ord(char) < 33 or ord(char) == 127 for char in url):
        raise ValueError("Enter an HTTP or HTTPS website address without spaces.")
    try:
        parts = urlsplit(url)
        if parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError("Enter an HTTP or HTTPS website address without credentials.")
        _ = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid website address: {exc}") from exc
    return url
