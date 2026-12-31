"""Explicitly selected integration scripts with bounded JSON request/response."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from .scripts import script_command

MAX_MESSAGE_BYTES = 64 * 1024
MAX_STORE_BYTES = 4 * 1024 * 1024
BADGES = ("EMPTY", "READY", "ERROR")
MAX_DISPLAY_TEXT_BYTES = 64


def _validate_display_text(text: object) -> bool:
    if not isinstance(text, str) or any(ord(char) < 32 or ord(char) == 127 for char in text):
        return False
    try:
        return len(text.encode("utf-8")) <= MAX_DISPLAY_TEXT_BYTES
    except UnicodeEncodeError:
        return False


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        if path.stat().st_size > MAX_STORE_BYTES:
            raise ValueError("Integration state file is too large.")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read integration states: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("buttons"), dict):
        raise ValueError("Invalid integration state file.")
    return data["buttons"]


def load_state(path: Path, profile_id: str, button_id: str) -> tuple[dict, str]:
    profiles = _read(path)
    profile = profiles.get(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid integration profile state.")
    value = profile.get(button_id)
    if value is None:
        return {}, "EMPTY"
    if (not isinstance(value, dict) or not isinstance(value.get("state"), dict)
            or value.get("badge") not in BADGES or not isinstance(value.get("icon", ""), str)
            or not _validate_display_text(value.get("text", ""))):
        raise ValueError("Invalid integration button state.")
    return value["state"], value["badge"]


def load_icon(path: Path, profile_id: str, button_id: str) -> str:
    profiles = _read(path)
    profile = profiles.get(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid integration profile state.")
    value = profile.get(button_id)
    if value is None:
        return ""
    if not isinstance(value, dict) or not isinstance(value.get("icon", ""), str):
        raise ValueError("Invalid integration icon state.")
    return value.get("icon", "")


def load_text(path: Path, profile_id: str, button_id: str) -> str:
    profiles = _read(path)
    profile = profiles.get(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid integration profile state.")
    value = profile.get(button_id)
    if value is None:
        return ""
    if not isinstance(value, dict) or not _validate_display_text(value.get("text", "")):
        raise ValueError("Invalid integration display text state.")
    return value.get("text", "")


def save_state(path: Path, profile_id: str, button_id: str, state: dict, badge: str,
               icon: str | None = None, text: str | None = None) -> None:
    if (not isinstance(state, dict) or badge not in BADGES
            or (icon is not None and not isinstance(icon, str))
            or (text is not None and not _validate_display_text(text))):
        raise ValueError("Invalid integration response state or badge.")
    try:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError(f"Integration state is not valid JSON: {exc}") from exc
    if len(encoded) > MAX_MESSAGE_BYTES:
        raise ValueError("Integration state exceeds 64 KiB.")
    profiles = _read(path)
    profile = profiles.setdefault(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid integration profile state.")
    previous = profile.get(button_id, {})
    if (not isinstance(previous, dict) or not isinstance(previous.get("icon", ""), str)
            or not _validate_display_text(previous.get("text", ""))):
        raise ValueError("Invalid integration button state.")
    if icon is None and text is None:
        icon = previous.get("icon", "")
        text = previous.get("text", "")
    else:
        icon = icon or ""
        text = text or ""
    profile[button_id] = {"state": state, "badge": badge, "icon": icon, "text": text}
    contents = json.dumps({"version": 1, "buttons": profiles}, ensure_ascii=False, indent=2)
    if len(contents.encode("utf-8")) > MAX_STORE_BYTES:
        raise ValueError("Integration state file exceeds 4 MiB.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(contents + "\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class IntegrationJob(QObject):
    finished = Signal(object, str)

    def __init__(self, path: str, base: Path, event: str, state: dict, parent: QObject | None = None) -> None:
        super().__init__(parent)
        if event not in ("press", "long_press"):
            raise ValueError("Unsupported integration event.")
        command, directory = script_command(path, base)
        self.script_path = path
        self.request = json.dumps({"version": 1, "event": event, "state": state,
                                   "session_storage_supported": True},
                                  ensure_ascii=False, allow_nan=False).encode("utf-8") + b"\n"
        if len(self.request) > MAX_MESSAGE_BYTES:
            raise ValueError("Integration request exceeds 64 KiB.")
        self.process = QProcess(self)
        self.process.setProgram(command[0])
        self.process.setArguments(command[1:])
        self.process.setWorkingDirectory(str(directory))
        self.process.started.connect(self._started)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.errorOccurred.connect(self._process_error)
        self.process.finished.connect(self._finished)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.failure = ""
        self.done = False

    def start(self) -> None:
        self.timer.start(30000)
        self.process.start()

    def _started(self) -> None:
        if self.process.write(self.request) != len(self.request):
            self.failure = "Could not send integration request."
            self.process.kill()
        self.process.closeWriteChannel()

    def _read_stdout(self) -> None:
        self.stdout.extend(bytes(self.process.readAllStandardOutput()))
        if len(self.stdout) > MAX_MESSAGE_BYTES:
            self.failure = "Integration response exceeds 64 KiB."
            self.process.kill()

    def _read_stderr(self) -> None:
        data = bytes(self.process.readAllStandardError())
        remaining = MAX_MESSAGE_BYTES - len(self.stderr)
        self.stderr.extend(data[:remaining])
        if len(data) > remaining:
            self.failure = "Integration error output exceeds 64 KiB."
            self.process.kill()

    def _process_error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self._complete(None, f"Could not start integration: {self.process.errorString()}")

    def _timeout(self) -> None:
        self.failure = "Integration timed out after 30 seconds."
        self.process.kill()

    def _finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self._read_stdout()
        self._read_stderr()
        if self.failure:
            self._complete(None, self.failure)
            return
        if exit_status != QProcess.ExitStatus.NormalExit or exit_code != 0:
            details = self.stderr.decode("utf-8", errors="replace").strip()
            self._complete(None, f"Integration exited with code {exit_code}: {details[:500]}")
            return
        try:
            response = json.loads(bytes(self.stdout).decode("utf-8"))
            if (not isinstance(response, dict) or not isinstance(response.get("state"), dict)
                    or response.get("badge") not in BADGES
                    or response.get("state_storage", "persistent") not in ("persistent", "session")
                    or not isinstance(response.get("message", ""), str)
                    or not isinstance(response.get("icon", ""), str)
                    or len(response.get("message", "")) > 500
                    or ("text" in response and not _validate_display_text(response["text"]))):
                raise ValueError("Expected state object, badge and optional message, icon path and display text.")
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
            self._complete(None, f"Invalid integration response: {exc}")
            return
        self._complete(response, "")

    def _complete(self, response: object, error: str) -> None:
        if self.done:
            return
        self.done = True
        self.timer.stop()
        self.finished.emit(response, error)
