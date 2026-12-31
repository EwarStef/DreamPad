import importlib.util
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

from dreampad import __version__


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_installer", ROOT / "packaging" / "build_installer.py")
assert SPEC is not None and SPEC.loader is not None
build_installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_installer)


def test_project_version_matches_displayed_application_version():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    assert version == __version__


@pytest.mark.parametrize("fails", [False, True])
def test_installer_is_published_only_after_successful_compilation(tmp_path, monkeypatch, fails):
    output = tmp_path / "output"
    work = tmp_path / "work"
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    filename = f"DreamApp-Setup-{version}-x64.exe"
    final = output / filename
    monkeypatch.setattr(sys, "argv", ["build_installer.py", "--output-dir", str(output), "--work-dir", str(work)])

    def run(command, **_kwargs):
        if command[0] == "ISCC.exe":
            staging = Path(next(arg.removeprefix("/DOutputDir=") for arg in command if arg.startswith("/DOutputDir=")))
            assert not final.exists()
            (staging / filename).write_bytes(b"partial")
            if fails:
                raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(build_installer.subprocess, "run", run)
    if fails:
        with pytest.raises(subprocess.CalledProcessError):
            build_installer.main()
        assert not final.exists()
        assert not list(output.iterdir())
    else:
        build_installer.main()
        assert final.read_bytes() == b"partial"
        assert list(output.iterdir()) == [final]


def test_existing_installer_is_not_overwritten(tmp_path, monkeypatch):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    existing = tmp_path / f"DreamApp-Setup-{version}-x64.exe"
    existing.write_bytes(b"existing")
    monkeypatch.setattr(sys, "argv", ["build_installer.py", "--output-dir", str(tmp_path)])
    with pytest.raises(FileExistsError):
        build_installer.main()
    assert existing.read_bytes() == b"existing"
