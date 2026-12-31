"""Generate disposable credentials for QEMU only, never for a real device."""

from __future__ import annotations

import datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


OUTPUT = Path(__file__).parent / ".pio" / "test-credentials"


def certificate(
    subject: x509.Name,
    public_key: ec.EllipticCurvePublicKey,
    issuer: x509.Name,
    signer: ec.EllipticCurvePrivateKey,
    *,
    ca: bool,
    expired: bool = False,
) -> x509.Certificate:
    start_year, end_year = (2000, 2001) if expired else (2020, 2040)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.datetime(start_year, 1, 1, tzinfo=datetime.timezone.utc))
        .not_valid_after(datetime.datetime(end_year, 1, 1, tzinfo=datetime.timezone.utc))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=ca,
                crl_sign=ca, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
    )
    if not ca:
        builder = builder.add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False
        )
    return builder.sign(signer, hashes.SHA256())


def name(value: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=False)
    issuer = name("DreamPad QEMU client test CA")
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = certificate(issuer, ca_key.public_key(), issuer, ca_key, ca=True)
    other_issuer = name("Untrusted QEMU client test CA")
    other_ca_key = ec.generate_private_key(ec.SECP256R1())
    digests: dict[str, bytes] = {}
    for label, signer_name, signer_key in (
        ("approved", issuer, ca_key),
        ("expired", issuer, ca_key),
        ("unknown", issuer, ca_key),
        ("untrusted", other_issuer, other_ca_key),
    ):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = certificate(name(f"QEMU test client {label}"), key.public_key(),
                           signer_name, signer_key, ca=False, expired=label == "expired")
        (OUTPUT / f"{label}-cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        (OUTPUT / f"{label}-key.pem").write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        digests[label] = cert.fingerprint(hashes.SHA256())
    approved_digest = ", ".join(f"0x{byte:02x}" for byte in digests["approved"])
    expired_digest = ", ".join(f"0x{byte:02x}" for byte in digests["expired"])
    ca_pem = ca.public_bytes(serialization.Encoding.PEM).decode("ascii")
    header = (
        "#pragma once\n\nnamespace tls_test {\n"
        "// Disposable QEMU test credentials, not a production trust anchor.\n"
        f'inline constexpr char kTestClientCaPem[] = R"PEM({ca_pem})PEM";\n'
        f"inline constexpr unsigned char kApprovedClientSha256[] = {{{approved_digest}}};\n"
        f"inline constexpr unsigned char kExpiredClientSha256[] = {{{expired_digest}}};\n"
        "}\n"
    )
    (OUTPUT / "test_client_credentials.hpp").write_text(header, encoding="ascii")
    print(f"Generated disposable QEMU-only credentials in {OUTPUT}")


if __name__ == "__main__":
    main()
