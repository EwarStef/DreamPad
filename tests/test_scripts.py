import sys
import subprocess

import pytest

from dreampad import scripts


def test_python_script_command_uses_file_and_profile_directory(tmp_path, monkeypatch):
    script = tmp_path / "run.py"
    script.write_text("pass", encoding="utf-8")
    monkeypatch.setattr(scripts.sys, "platform", "win32")
    command, directory = scripts.script_command("run.py", tmp_path)
    assert command == [sys.executable, str(script)]
    assert directory == tmp_path


def test_packaged_python_script_uses_external_interpreter(tmp_path, monkeypatch):
    script = tmp_path / "run.py"
    script.touch()
    monkeypatch.setattr(scripts.sys, "platform", "win32")
    monkeypatch.setattr(scripts.sys, "frozen", True, raising=False)
    monkeypatch.setattr(scripts.shutil, "which", lambda name: r"C:\Python\py.exe" if name == "py.exe" else None)
    assert scripts.script_command(str(script), tmp_path) == ([r"C:\Python\py.exe", "-3.12", str(script)], tmp_path)
    monkeypatch.setattr(scripts.shutil, "which", lambda name: r"C:\Python\python.exe" if name == "python.exe" else None)
    assert scripts.script_command(str(script), tmp_path) == ([r"C:\Python\python.exe", str(script)], tmp_path)
    monkeypatch.setattr(scripts.shutil, "which", lambda name: None)
    with pytest.raises(OSError, match="separately installed Python"):
        scripts.script_command(str(script), tmp_path)


def test_application_command_resolves_exe_and_rejects_other_paths(tmp_path, monkeypatch):
    executable = tmp_path / "My Application.exe"
    executable.touch()
    monkeypatch.setattr(scripts.sys, "platform", "win32")
    assert scripts.application_command(executable.name, tmp_path) == ([str(executable)], tmp_path)
    with pytest.raises(OSError):
        scripts.application_command("missing.exe", tmp_path)
    other = tmp_path / "other.bat"
    other.touch()
    with pytest.raises(ValueError, match=".exe"):
        scripts.application_command(str(other), tmp_path)
    with pytest.raises(ValueError, match="UNC"):
        scripts.application_command(r"\\server\share\app.exe", tmp_path)


def test_script_rejects_missing_or_unsupported_file(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts.sys, "platform", "win32")
    with pytest.raises(OSError):
        scripts.script_command("missing.py", tmp_path)
    other = tmp_path / "file.exe"
    other.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="Use a"):
        scripts.script_command(str(other), tmp_path)


def test_cmd_script_rejects_shell_metacharacters(tmp_path, monkeypatch):
    script = tmp_path / "bad&name.cmd"
    script.write_text("", encoding="utf-8")
    monkeypatch.setattr(scripts.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    with pytest.raises(ValueError, match="metacharacters"):
        scripts.script_command(str(script), tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows script integration")
@pytest.mark.parametrize(("filename", "content"), [
    ("test script.py", "from pathlib import Path\nPath('result.txt').write_text('ok')\n"),
    ("test script.cmd", "@echo off\r\necho ok>result.txt\r\n"),
])
def test_generated_scripts_launch_with_expected_working_directory(tmp_path, filename, content):
    script = tmp_path / filename
    script.write_text(content, encoding="utf-8")
    command, directory = scripts.script_command(str(script), tmp_path)
    subprocess.run(command, cwd=directory, stdin=subprocess.DEVNULL, shell=False, check=True, timeout=15)
    assert (tmp_path / "result.txt").read_text(encoding="utf-8").strip() == "ok"
