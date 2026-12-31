from __future__ import annotations

import argparse
import hashlib
import hmac
import re
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from OpenSSL import SSL, crypto


LABEL = b"EXPERIMENTAL-DreamPad-QEMU-only"
REQUEST = b"DP TLS TEST PING\n"
RESPONSE = b"DP TLS TEST PONG\n"
CREDENTIALS = Path(__file__).parent.parent / "tls_qemu" / "src" / "test_server_credentials.hpp"


def certificate_pem() -> bytes:
    credentials = CREDENTIALS.read_text(encoding="ascii")
    match = re.search(
        r'kTestServerCertificatePem\[\]\s*=\s*R"PEM\((.*?)\)PEM";',
        credentials,
        re.DOTALL,
    )
    if match is None:
        raise RuntimeError("Test certificate is missing")
    return match.group(1).lstrip("\r\n").encode("ascii")


def wait_for_server(sock: socket.socket) -> None:
    line = bytearray()
    total = 0
    while total < 16384:
        byte = sock.recv(1)
        if not byte:
            raise RuntimeError("QEMU closed before TLS readiness")
        total += 1
        line.extend(byte)
        if byte == b"\n":
            if b"TLS_QEMU_FAIL" in line:
                raise RuntimeError("QEMU TLS server failed during startup")
            if line.rstrip(b"\r\n") == b"TLS_QEMU_READY":
                return
            line.clear()
    raise RuntimeError("QEMU readiness marker not found")


def flush(sock: socket.socket, connection: SSL.Connection) -> None:
    while True:
        try:
            data = connection.bio_read(16384)
        except SSL.WantReadError:
            return
        sock.sendall(data)


def receive(sock: socket.socket, connection: SSL.Connection) -> None:
    data = sock.recv(16384)
    if not data:
        raise RuntimeError("QEMU closed the serial transport")
    connection.bio_write(data)


def exchange(host: str, port: int, label: bytes, context_value: bytes | None) -> bytes:
    pem = certificate_pem()
    certificate = x509.load_pem_x509_certificate(pem)
    expected_der = certificate.public_bytes(serialization.Encoding.DER)
    context = SSL.Context(SSL.TLS_CLIENT_METHOD)
    context.set_min_proto_version(SSL.TLS1_2_VERSION)
    context.set_max_proto_version(SSL.TLS1_2_VERSION)
    context.set_verify(SSL.VERIFY_PEER)
    context.get_cert_store().add_cert(crypto.X509.from_cryptography(certificate))
    connection = SSL.Connection(context, None)
    connection.set_connect_state()
    connection.set_tlsext_host_name(b"dreampad-test")

    with socket.create_connection((host, port), timeout=30) as sock:
        sock.settimeout(30)
        wait_for_server(sock)
        while True:
            try:
                connection.do_handshake()
                flush(sock, connection)
                break
            except SSL.WantReadError:
                flush(sock, connection)
                receive(sock, connection)
            except SSL.WantWriteError:
                flush(sock, connection)

        if connection.get_protocol_version_name() != "TLSv1.2":
            raise RuntimeError("Unexpected TLS version")
        peer = connection.get_peer_certificate()
        if peer is None:
            raise RuntimeError("QEMU server did not present a certificate")
        peer_der = peer.to_cryptography().public_bytes(serialization.Encoding.DER)
        if not hmac.compare_digest(hashlib.sha256(peer_der).digest(), hashlib.sha256(expected_der).digest()):
            raise RuntimeError("QEMU test certificate fingerprint mismatch")

        exported = connection.export_keying_material(label, 32, context_value)
        offset = 0
        while offset < len(REQUEST):
            try:
                offset += connection.send(REQUEST[offset:])
                flush(sock, connection)
            except SSL.WantReadError:
                flush(sock, connection)
                receive(sock, connection)
            except SSL.WantWriteError:
                flush(sock, connection)

        result = bytearray()
        expected_length = len(RESPONSE) + len(exported)
        while len(result) < expected_length:
            try:
                result.extend(connection.recv(expected_length - len(result)))
            except SSL.WantReadError:
                flush(sock, connection)
                receive(sock, connection)
            except SSL.WantWriteError:
                flush(sock, connection)

        if result[: len(RESPONSE)] != RESPONSE:
            raise RuntimeError("Unexpected TLS test response")
        if not hmac.compare_digest(result[len(RESPONSE) :], exported):
            raise RuntimeError("TLS exporter mismatch")
        return exported


def main() -> None:
    parser = argparse.ArgumentParser(description="Test-only TLS exporter over QEMU UART")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--ports", type=int, nargs="+", required=True)
    parser.add_argument("--wrong-label", action="store_true")
    parser.add_argument("--empty-context", action="store_true")
    args = parser.parse_args()
    label = b"EXPERIMENTAL-DreamPad-wrong-label" if args.wrong_label else LABEL
    context_value = b"" if args.empty_context else None
    values = [exchange(args.host, port, label, context_value) for port in args.ports]
    if len(set(values)) != len(values):
        raise RuntimeError("TLS exporter was repeated across test sessions")
    print(f"TLS EXPORTER QEMU PASS: {len(values)} session(s)")


if __name__ == "__main__":
    main()
