import os
from pathlib import Path
import subprocess
import sys

import pytest

from dreampad.secure_storage import load_pairing_secret, save_pairing_secret


pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows DPAPI is required")


def test_pairing_secret_roundtrip_and_atomic_replacement(tmp_path):
    path = tmp_path / "pairing" / "secret.bin"
    first = os.urandom(32)
    second = os.urandom(32)
    save_pairing_secret(path, first)
    assert first not in path.read_bytes()
    assert load_pairing_secret(path) == first
    save_pairing_secret(path, second)
    assert second not in path.read_bytes()
    assert load_pairing_secret(path) == second


def test_corrupt_or_missing_pairing_secret_is_reported(tmp_path):
    path = tmp_path / "secret.bin"
    with pytest.raises(FileNotFoundError):
        load_pairing_secret(path)
    save_pairing_secret(path, b"secret")
    protected = bytearray(path.read_bytes())
    protected[-1] ^= 0x80
    path.write_bytes(protected)
    with pytest.raises((OSError, ValueError)):
        load_pairing_secret(path)


def test_pairing_secret_survives_process_restart(tmp_path):
    path = tmp_path / "secret.bin"
    save_pairing_secret(path, b"example credential")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "desktop")
    subprocess.run(
        [
            sys.executable, "-c",
            "from pathlib import Path; import sys; "
            "from dreampad.secure_storage import load_pairing_secret; "
            "assert load_pairing_secret(Path(sys.argv[1])) == b'example credential'",
            str(path),
        ],
        env=env, check=True, capture_output=True,
    )


def test_unexpected_decrypted_payload_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "secret.bin"
    path.write_bytes(b"protected data")
    monkeypatch.setattr("dreampad.secure_storage._dpapi", lambda *_args, **_kwargs: b"unexpected")
    with pytest.raises(ValueError, match="Invalid pairing secret data"):
        load_pairing_secret(path)


def test_failed_replacement_preserves_pairing_secret(tmp_path, monkeypatch):
    path = tmp_path / "secret.bin"
    save_pairing_secret(path, b"original")
    before = path.read_bytes()

    def fail_replace(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.secure_storage.os.replace", fail_replace)
    with pytest.raises(OSError, match="disk full"):
        save_pairing_secret(path, b"replacement")
    assert path.read_bytes() == before
    assert list(tmp_path.iterdir()) == [path]
    assert load_pairing_secret(path) == b"original"


@pytest.mark.parametrize("secret", [b"", b"x" * 4097])
def test_invalid_pairing_secret_does_not_replace_existing_file(tmp_path, secret):
    path = tmp_path / "secret.bin"
    save_pairing_secret(path, b"original")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        save_pairing_secret(path, secret)
    assert path.read_bytes() == before


def test_oversized_protected_file_is_rejected(tmp_path):
    path = tmp_path / "secret.bin"
    path.write_bytes(b"x" * 16385)
    with pytest.raises(ValueError, match="size"):
        load_pairing_secret(path)
