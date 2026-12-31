from __future__ import annotations

import argparse
import re
import socket
import ssl
import time
from pathlib import Path


ROOT = Path(__file__).parent
SERVER_CREDENTIALS = ROOT.parent / "tls_qemu" / "src" / "test_server_credentials.hpp"
TEST_CREDENTIALS = ROOT / ".pio" / "test-credentials"
REQUEST = b"DP TLS TEST PING\n"
RESPONSE = b"DP TLS TEST PONG\n"
FAILURE = re.compile(rb"TLS_QEMU_FAIL stage=([a-z_]+) error=(-?[0-9]+)\r?\n")


class ServerRefusal(Exception):
    def __init__(self, stage: str, code: int) -> None:
        super().__init__(f"{stage}: {code}")
        self.stage = stage
        self.code = code


def trusted_server_certificate() -> str:
    source = SERVER_CREDENTIALS.read_text(encoding="ascii")
    match = re.search(
        r'kTestServerCertificatePem\[\]\s*=\s*R"PEM\((.*?)\)PEM";', source, re.DOTALL
    )
    if match is None:
        raise RuntimeError("Missing test server certificate")
    return match.group(1).lstrip("\r\n")


def wait_until_ready(sock: socket.socket) -> None:
    line = bytearray()
    for _ in range(16384):
        byte = sock.recv(1)
        if not byte:
            raise RuntimeError("QEMU closed before TLS readiness")
        line.extend(byte)
        if byte == b"\n":
            if b"TLS_QEMU_FAIL" in line:
                raise RuntimeError("QEMU TLS server failed during startup")
            if line.rstrip(b"\r\n") == b"TLS_QEMU_READY":
                return
            line.clear()
    raise RuntimeError("QEMU readiness marker not found")


def refusal(data: bytes | bytearray) -> tuple[str, int] | None:
    match = FAILURE.search(data)
    return (match.group(1).decode("ascii"), int(match.group(2))) if match else None


def read_server(sock: socket.socket, incoming: ssl.MemoryBIO, raw: bytearray) -> None:
    data = sock.recv(16384)
    if not data:
        raise RuntimeError("QEMU closed without an explicit TLS test result")
    raw.extend(data)
    result = refusal(raw)
    if result is not None:
        raise ServerRefusal(*result)
    incoming.write(data)


def flush(sock: socket.socket, outgoing: ssl.MemoryBIO) -> None:
    while outgoing.pending:
        sock.sendall(outgoing.read())


def run(host: str, port: int, case: str) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=trusted_server_certificate())
    if case != "missing":
        credential = "expired" if case == "expired_rejected" else (
            "approved" if case == "rng_failure" else case
        )
        context.load_cert_chain(
            TEST_CREDENTIALS / f"{credential}-cert.pem",
            TEST_CREDENTIALS / f"{credential}-key.pem",
        )
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(incoming, outgoing, server_hostname="dreampad-test")
    raw = bytearray()

    with socket.create_connection((host, port), timeout=30) as sock:
        sock.settimeout(30)
        wait_until_ready(sock)
        try:
            while True:
                try:
                    tls.do_handshake()
                    flush(sock, outgoing)
                    break
                except ssl.SSLWantReadError:
                    flush(sock, outgoing)
                    read_server(sock, incoming, raw)
                except ssl.SSLWantWriteError:
                    flush(sock, outgoing)
            if tls.version() != "TLSv1.2":
                raise RuntimeError("Unexpected TLS version")
            offset = 0
            while offset < len(REQUEST):
                try:
                    offset += tls.write(REQUEST[offset:])
                    flush(sock, outgoing)
                except ssl.SSLWantReadError:
                    flush(sock, outgoing)
                    read_server(sock, incoming, raw)
                except ssl.SSLWantWriteError:
                    flush(sock, outgoing)
            response = bytearray()
            while len(response) < len(RESPONSE):
                try:
                    response.extend(tls.read(len(RESPONSE) - len(response)))
                except ssl.SSLWantReadError:
                    flush(sock, outgoing)
                    read_server(sock, incoming, raw)
                except ssl.SSLWantWriteError:
                    flush(sock, outgoing)
            if case not in {"approved", "expired"} or bytes(response) != RESPONSE:
                raise RuntimeError("Unapproved client received a response or response was invalid")
        except ssl.SSLError as error:
            # A test server failure is emitted as a plain UART marker, not a TLS alert.
            sock.settimeout(0.5)
            deadline = time.monotonic() + 2
            while refusal(raw) is None and time.monotonic() < deadline:
                try:
                    more = sock.recv(16384)
                except socket.timeout:
                    continue
                if not more:
                    break
                raw.extend(more)
            result = refusal(raw)
            if result is None:
                raise RuntimeError("TLS failed without a QEMU refusal marker") from error
            raise ServerRefusal(*result) from error


def main() -> None:
    parser = argparse.ArgumentParser(description="Test-only mutual TLS over QEMU UART")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--case", choices=("approved", "unknown", "untrusted", "missing", "expired", "expired_rejected", "rng_failure"), required=True)
    args = parser.parse_args()
    expected = {
        "unknown": ("client_identity", 0),
        "untrusted": ("tls_handshake", -0x2700),
        "missing": ("tls_handshake", -0x7480),
        "expired_rejected": ("expired_certificate", -0x2700),
        "rng_failure": ("tls_handshake", -0x0034),
    }
    try:
        run(args.host, args.port, args.case)
    except ServerRefusal as error:
        if expected.get(args.case) != (error.stage, error.code):
            raise RuntimeError(f"Unexpected server refusal: {error}") from error
    else:
        if args.case not in {"approved", "expired"}:
            raise RuntimeError("Unapproved client was not refused")
    if args.case == "expired":
        print("TLS MUTUAL QEMU OBSERVED: expired test certificate accepted; do not use in production")
    else:
        print(f"TLS MUTUAL QEMU PASS: {args.case}")


if __name__ == "__main__":
    main()
