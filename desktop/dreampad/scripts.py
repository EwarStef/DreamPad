"""Build explicit commands for user-selected local script files."""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys


def local_file(text: str, profile_directory: Path, kind: str) -> Path:
    if sys.platform != "win32":
        raise OSError(f"Running {kind} requires Windows.")
    if not text.strip():
        raise ValueError(f"Select a local {kind} file.")
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = profile_directory / path
    if PureWindowsPath(str(path)).drive.startswith("\\\\"):
        raise ValueError(f"UNC {kind} paths are not supported.")
    path = path.resolve(strict=True)
    if PureWindowsPath(str(path)).drive.startswith("\\\\") or not path.is_file():
        raise ValueError(f"The {kind} must be a file, and UNC paths are not supported.")
    return path


def application_command(text: str, profile_directory: Path) -> tuple[list[str], Path]:
    path = local_file(text, profile_directory, "application")
    if path.suffix.casefold() != ".exe":
        raise ValueError("Select an application .exe file.")
    return [str(path)], path.parent


def script_command(text: str, profile_directory: Path) -> tuple[list[str], Path]:
    path = local_file(text, profile_directory, "script")
    suffix = path.suffix.casefold()
    if suffix == ".py":
        if getattr(sys, "frozen", False):
            launcher = shutil.which("py.exe")
            if launcher:
                return [launcher, "-3.12", str(path)], path.parent
            interpreter = shutil.which("python.exe")
            if interpreter:
                return [interpreter, str(path)], path.parent
            raise OSError("Python scripts require a separately installed Python interpreter.")
        return [sys.executable, str(path)], path.parent
    if suffix == ".ahk":
        interpreter = shutil.which("AutoHotkey.exe")
        if interpreter is None:
            raise OSError("AutoHotkey.exe was not found on PATH.")
        return [interpreter, str(path)], path.parent
    if suffix in (".ps1", ".cmd", ".bat"):
        root = os.environ.get("SystemRoot")
        if not root:
            raise OSError("SystemRoot is not set; the Windows script interpreter cannot be located.")
        system = Path(root) / "System32"
        if suffix == ".ps1":
            return [str(system / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile", "-File", str(path)], path.parent
        if re.search(r'[&|<>^()%!"\r\n]', str(path)):
            raise ValueError("CMD script paths cannot contain shell metacharacters.")
        return [str(system / "cmd.exe"), "/d", "/c", str(path)], path.parent
    raise ValueError("Use a .py, .ps1, .cmd, .bat or .ahk script file.")
