from __future__ import annotations

import argparse
import hashlib
import re
import socket
import ssl
from pathlib import Path


READY_MARKER = b"TLS_QEMU_READY"
FAIL_MARKER = b"TLS_QEMU_FAIL"
REQUEST = b"DP TLS TEST PING\n"
RESPONSE = b"DP TLS TEST PONG\n"
CREDENTIALS = Path(__file__).parent / "src" / "test_server_credentials.hpp"


def read_until_ready(sock: socket.socket) -> bytes:
    buffered = bytearray()
    while READY_MARKER not in buffered:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError(f"QEMU closed before TLS server ready: {buffered!r}")
        buffered.extend(chunk)
        if FAIL_MARKER in buffered:
            raise RuntimeError(f"QEMU startup failed: {buffered.decode(errors='replace')}")
    marker_end = buffered.index(READY_MARKER) + len(READY_MARKER)
    remainder = bytearray(buffered[marker_end:])
    while not remainder or remainder == b"\r":
        chunk = sock.recv(2 - len(remainder))
        if not chunk:
            raise RuntimeError("QEMU closed before completing the ready marker")
        remainder.extend(chunk)
    if remainder.startswith(b"\r\n"):
        return bytes(remainder[2:])
    if remainder.startswith(b"\n"):
        return bytes(remainder[1:])
    return bytes(remainder)


def flush_outgoing(sock: socket.socket, outgoing: ssl.MemoryBIO) -> None:
    while outgoing.pending:
        sock.sendall(outgoing.read())


def feed_incoming(
    sock: socket.socket,
    incoming: ssl.MemoryBIO,
    buffered: bytearray,
    received_data: bytearray,
) -> None:
    if buffered:
        data = bytes(buffered)
        received_data.extend(data)
        incoming.write(data)
        buffered.clear()
        return
    data = sock.recv(16384)
    if not data:
        raise RuntimeError("QEMU closed the serial transport")
    received_data.extend(data)
    incoming.write(data)


def main() -> None:
    parser = argparse.ArgumentParser(description="TLS 1.2 QEMU serial prototype")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5566)
    parser.add_argument("--server-name", default="dreampad-test")
    args = parser.parse_args()

    credentials = CREDENTIALS.read_text(encoding="ascii")
    certificate_match = re.search(
        r'kTestServerCertificatePem\[\]\s*=\s*R"PEM\((.*?)\)PEM";',
        credentials,
        re.DOTALL,
    )
    if certificate_match is None:
        raise RuntimeError("Test certificate is missing from the QEMU credentials header")
    certificate_pem = certificate_match.group(1).lstrip("\r\n")
    expected_certificate = ssl.PEM_cert_to_DER_cert(certificate_pem)
    expected_fingerprint = hashlib.sha256(expected_certificate).digest()

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=certificate_pem)
    incoming = ssl.MemoryBIO()
    outgoing = ssl.MemoryBIO()
    received_data = bytearray()
    tls = context.wrap_bio(
        incoming, outgoing, server_side=False, server_hostname=args.server_name
    )

    with socket.create_connection((args.host, args.port), timeout=30) as sock:
        sock.settimeout(30)
        buffered = bytearray(read_until_ready(sock))

        while True:
            try:
                tls.do_handshake()
                flush_outgoing(sock, outgoing)
                break
            except ssl.SSLWantReadError:
                flush_outgoing(sock, outgoing)
                feed_incoming(sock, incoming, buffered, received_data)
            except ssl.SSLWantWriteError:
                flush_outgoing(sock, outgoing)
            except ssl.SSLError as error:
                raise RuntimeError(
                    f"TLS handshake failed; raw UART tail: "
                    f"{bytes(received_data[-128:])!r}"
                ) from error

        if tls.version() != "TLSv1.2":
            raise RuntimeError(f"Expected TLSv1.2, got {tls.version()!r}")
        peer_certificate = tls.getpeercert(binary_form=True)
        if peer_certificate is None:
            raise RuntimeError("TLS peer did not present a certificate")
        if hashlib.sha256(peer_certificate).digest() != expected_fingerprint:
            raise RuntimeError("QEMU server certificate fingerprint mismatch")

        written = 0
        while written < len(REQUEST):
            try:
                written += tls.write(REQUEST[written:])
                flush_outgoing(sock, outgoing)
            except ssl.SSLWantReadError:
                flush_outgoing(sock, outgoing)
                feed_incoming(sock, incoming, buffered, received_data)
            except ssl.SSLWantWriteError:
                flush_outgoing(sock, outgoing)

        response = bytearray()
        while len(response) < len(RESPONSE):
            try:
                response.extend(tls.read(len(RESPONSE) - len(response)))
            except ssl.SSLWantReadError:
                flush_outgoing(sock, outgoing)
                feed_incoming(sock, incoming, buffered, received_data)
            except ssl.SSLWantWriteError:
                flush_outgoing(sock, outgoing)

        if bytes(response) != RESPONSE:
            raise RuntimeError(f"Unexpected TLS response: {bytes(response)!r}")

        print(
            "TLS QEMU TEST PASS: TLSv1.2, verified and pinned test certificate, "
            "encrypted PING/PONG over the serial byte stream"
        )


if __name__ == "__main__":
    main()
