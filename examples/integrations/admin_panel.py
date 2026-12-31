"""Open a private HTTPS admin page in a separate Edge profile."""

import http.client
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys


_HOST = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\Z")
_PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
))


def load_config(path):
    try:
        contents = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"Configuration not found: {path}. See NOTICE.txt in the extension package.") from exc
    data = json.loads(contents)
    if not isinstance(data, dict):
        raise ValueError("Admin panel configuration must be a JSON object.")
    host, address, port = (data.get(key) for key in ("host", "address", "port"))
    if not isinstance(host, str) or not _HOST.fullmatch(host):
        raise ValueError("Configure a lowercase DNS hostname for the admin panel.")
    try:
        ip = ipaddress.IPv4Address(address)
    except (ipaddress.AddressValueError, TypeError) as exc:
        raise ValueError("Configure a private IPv4 address for the admin panel.") from exc
    if not isinstance(address, str) or not any(ip in network for network in _PRIVATE_NETWORKS):
        raise ValueError("The admin panel address must be a private IPv4 address.")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Configure a valid admin panel port.")
    return host, str(ip), port


def verify_endpoint(host, address, port):
    context = ssl.create_default_context()
    with socket.create_connection((address, port), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname=host) as connection:
            connection.sendall(
                f"GET /admin/ HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            response = http.client.HTTPResponse(connection)
            response.begin()
            if response.status not in (200, 301, 302, 303, 307, 308):
                raise OSError(f"Admin panel returned HTTP {response.status}.")


def find_edge():
    for name in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        root = os.environ.get(name)
        if root:
            candidate = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if candidate.is_file():
                return candidate
    raise OSError("Microsoft Edge was not found in its standard installation directories.")


def main():
    request = json.load(sys.stdin)
    if not isinstance(request, dict) or request.get("version") != 1 or request.get("event") not in ("press", "long_press"):
        raise ValueError("Invalid integration request.")
    state = request.get("state")
    if not isinstance(state, dict):
        raise ValueError("Invalid integration state.")
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is not set.")
    root = Path(local_app_data) / "DreamPad" / "AdminPanel"
    host, address, port = load_config(root / "config.json")
    edge = find_edge()
    verify_endpoint(host, address, port)
    endpoint = f"{host}:{port}@{address}".encode("ascii")
    profile = root / "EdgeProfiles" / hashlib.sha256(endpoint).hexdigest()[:32]
    subprocess.Popen(
        [str(edge), f"--user-data-dir={profile}", f"--host-resolver-rules=MAP {host} {address}",
         f"https://{host}:{port}/admin/"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    print(json.dumps({"state": state, "badge": "READY", "message": "Opening admin panel in a separate Edge profile."}))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        print(f"Admin Panel: {exc}", file=sys.stderr)
        sys.exit(1)
