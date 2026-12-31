"""Queue FreeCAD shortcut changes for the next launch without editing a live config."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import csv
import json
import locale
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
import xml.etree.ElementTree as ET


PROFILE_NAME = "FreeCAD - Workbenches"
FREECAD_VERSION = (1, 1)
APP_NAME = "FreeCAD.exe"
MAX_WAIT_SECONDS = 12 * 60 * 60
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
MODIFIERS = frozenset({"CTRL", "ALT", "SHIFT", "WIN"})
NAMED_KEYS = frozenset({
    "BACKSPACE", "TAB", "ENTER", "ESC", "SPACE", "PAGEUP", "PAGEDOWN", "END", "HOME",
    "LEFT", "UP", "RIGHT", "DOWN", "INSERT", "DELETE", "VOLUMEMUTE", "VOLUMEDOWN",
    "VOLUMEUP", "MEDIANEXT", "MEDIAPREVIOUS", "MEDIASTOP", "MEDIAPLAYPAUSE",
    "BROWSERBACK", "BROWSERFORWARD", "BROWSERREFRESH", "BROWSERSTOP", "BROWSERSEARCH",
    "BROWSERFAVORITES", "BROWSERHOME", "LAUNCHMAIL", "LAUNCHMEDIA", "LAUNCHAPP1",
    "LAUNCHAPP2", "PRINTSCREEN", "CAPSLOCK", "NUMLOCK", "SCROLLLOCK", "PAUSE", "APPS",
    "NUMMULTIPLY", "NUMADD", "NUMSUBTRACT", "NUMDECIMAL", "NUMDIVIDE",
})


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=True, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_json(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as file:
            value = json.load(file)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"Invalid JSON object in {path.name}.")
    return value


def _shortcut_map() -> dict[str, str]:
    path = Path(__file__).with_name("shortcut_map.json")
    value = _read_json(path)
    if not value or any(not isinstance(key, str) or not isinstance(shortcut, str) or not shortcut
                        for key, shortcut in value.items()):
        raise ValueError("The bundled FreeCAD shortcut map is invalid.")
    return value


def _validate_shortcut(value: str, command: str) -> None:
    parts = [part.strip().upper() for part in value.split("+")]
    if not value.strip() or any(not part for part in parts):
        raise ValueError(f"Invalid shortcut for FreeCAD command {command}.")
    modifiers = parts[:-1]
    key = parts[-1]
    if (any(part not in MODIFIERS for part in modifiers) or len(set(modifiers)) != len(modifiers)
            or not (re.fullmatch(r"[A-Z0-9]", key) or re.fullmatch(r"F(?:[1-9]|1[0-9]|2[0-4])", key)
                    or re.fullmatch(r"NUM[0-9]", key) or key in NAMED_KEYS)):
        raise ValueError(f"Invalid shortcut for FreeCAD command {command}: {value}.")


def _profile_shortcuts(profile_path: Path, shortcut_map: dict[str, str]) -> dict[str, str]:
    data = _read_json(profile_path)
    profiles = data.get("profiles")
    if not isinstance(profiles, list):
        raise ValueError("DreamApp profile file has no profiles list.")
    matches = [
        profile for profile in profiles
        if isinstance(profile, dict)
        and profile.get("name", "").casefold() == PROFILE_NAME.casefold()
        and any(str(exe).casefold() == "freecad.exe" for exe in profile.get("executables", []))
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected one installed '{PROFILE_NAME}' profile; found {len(matches)}.")

    result: dict[str, str] = {command: "" for command in shortcut_map}
    seen: dict[str, str] = {}
    found = 0
    for button in matches[0].get("buttons", []):
        if not isinstance(button, dict):
            continue
        icon = Path(button.get("icon", "")).stem
        if icon not in shortcut_map:
            continue
        found += 1
        shortcut = button.get("shortcut", "")
        if not isinstance(shortcut, str):
            raise ValueError(f"Invalid shortcut for FreeCAD command {icon}.")
        if shortcut:
            _validate_shortcut(shortcut, icon)
        if icon in seen and seen[icon] != shortcut:
            raise ValueError(f"The profile has conflicting shortcuts for {icon}.")
        seen[icon] = shortcut
        result[icon] = shortcut
    if not found:
        raise ValueError("No proposed FreeCAD shortcut buttons were found in the profile.")
    return result


def _process_executable(process_id: int) -> tuple[int, Path]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    )
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, process_id,
    )
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_unicode_buffer(32768)
    length = wintypes.DWORD(len(buffer))
    if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(length)):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise ctypes.WinError(error)
    return handle, Path(buffer.value)


def _foreground_freecad() -> tuple[int, Path]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    handle = user32.GetForegroundWindow()
    if not handle:
        raise OSError("Cannot identify the foreground application.")
    process_id = wintypes.DWORD()
    if not user32.GetWindowThreadProcessId(handle, ctypes.byref(process_id)):
        raise ctypes.WinError(ctypes.get_last_error())
    process_handle, executable = _process_executable(process_id.value)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.CloseHandle(process_handle)
    if executable.name.casefold() != APP_NAME.casefold():
        raise ValueError("Bring FreeCAD to the foreground before pressing this button.")
    return process_id.value, executable


def _config_path(executable: Path, appdata: Path) -> Path:
    install_directory = executable.parent.parent
    match = re.fullmatch(r"FreeCAD\s+(\d+)\.(\d+)", install_directory.name, re.IGNORECASE)
    if not match:
        raise ValueError(f"Cannot determine the FreeCAD version from {executable}.")
    version = (int(match.group(1)), int(match.group(2)))
    if version != FREECAD_VERSION:
        raise ValueError(f"This profile supports FreeCAD 1.1; detected {version[0]}.{version[1]}.")
    return appdata / "FreeCAD" / f"v{version[0]}-{version[1]}" / "user.cfg"


def _shortcut_group(root: ET.Element) -> ET.Element:
    node = root
    for name in ("Root", "BaseApp", "Preferences", "Shortcut"):
        node = next((child for child in node
                     if child.tag == "FCParamGroup" and child.get("Name") == name), None)
        if node is None:
            raise ValueError("FreeCAD user.cfg does not contain its Shortcut preference group.")
    return node


def _parse_config(path: Path) -> tuple[ET.ElementTree, ET.Element]:
    try:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        tree = ET.parse(path, parser=parser)
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"Cannot read FreeCAD preferences at {path}: {exc}") from exc
    return tree, _shortcut_group(tree.getroot())


def _canonical_shortcut(value: str) -> str:
    return "+".join(part.strip().casefold() for part in value.split("+"))


def _backup_path(config_path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"{config_path.name}.before-dreampad-{stamp}.bak"
    candidate = config_path.with_name(name)
    counter = 1
    while candidate.exists():
        candidate = config_path.with_name(f"{name[:-4]}-{counter}.bak")
        counter += 1
    return candidate


def _write_config(tree: ET.ElementTree, path: Path) -> None:
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n')
            tree.write(file, encoding="utf-8", xml_declaration=False)
            file.write(b"\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_sync_state(path: Path, config_path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    data = _read_json(path)
    configs = data.get("configs", {})
    if not isinstance(configs, dict):
        raise ValueError("Shortcut synchronization state is invalid.")
    result = configs.get(os.path.normcase(str(config_path)), {})
    if not isinstance(result, dict) or any(not isinstance(k, str) or not isinstance(v, str)
                                           for k, v in result.items()):
        raise ValueError("Shortcut synchronization state is invalid.")
    return result


def _save_sync_state(path: Path, config_path: Path, shortcuts: dict[str, str]) -> None:
    data = {"schema_version": 1, "configs": {}}
    if path.exists():
        existing = _read_json(path)
        if existing.get("schema_version") != 1 or not isinstance(existing.get("configs"), dict):
            raise ValueError("Shortcut synchronization state has an unsupported format.")
        data = existing
    data["configs"][os.path.normcase(str(config_path))] = shortcuts
    _atomic_json(path, data)


def _apply_shortcuts(
    config_path: Path, mappings: dict[str, str], state_path: Path,
) -> dict[str, object]:
    if not config_path.is_file():
        raise ValueError(f"FreeCAD preferences were not found: {config_path}")
    tree, group = _parse_config(config_path)
    previous = _read_sync_state(state_path, config_path)
    nodes: dict[str, ET.Element] = {}
    current: dict[str, str] = {}
    for child in group:
        if child.tag != "FCText":
            continue
        name = child.get("Name", "")
        if name in nodes:
            raise ValueError(f"Duplicate FreeCAD shortcut entry: {name}.")
        nodes[name] = child
        current[name] = (child.text or "").strip()

    eligible: dict[str, str] = {}
    next_state = dict(previous)
    custom = 0
    already = 0
    for command, shortcut in mappings.items():
        existing = current.get(command, "")
        if existing == shortcut:
            if shortcut:
                next_state[command] = shortcut
            else:
                next_state.pop(command, None)
            already += 1
        elif existing and existing != previous.get(command):
            custom += 1
        else:
            eligible[command] = shortcut

    occupied: dict[str, str] = {}
    for command, shortcut in current.items():
        if shortcut and command not in eligible:
            occupied.setdefault(_canonical_shortcut(shortcut), command)

    changes: dict[str, str] = {}
    clears: list[str] = []
    conflicts = 0
    for command, shortcut in eligible.items():
        if not shortcut:
            if current.get(command):
                clears.append(command)
            next_state.pop(command, None)
            continue
        key = _canonical_shortcut(shortcut)
        owner = occupied.get(key)
        if owner is not None and owner != command:
            conflicts += 1
            continue
        existing = current.get(command, "")
        if existing:
            old_key = _canonical_shortcut(existing)
            if occupied.get(old_key) == command:
                del occupied[old_key]
        occupied[key] = command
        changes[command] = shortcut
        next_state[command] = shortcut

    backup = ""
    if changes or clears:
        backup_path = _backup_path(config_path)
        shutil.copy2(config_path, backup_path)
        for command in clears:
            node = nodes.pop(command)
            group.remove(node)
            current.pop(command, None)
        for command, shortcut in changes.items():
            node = nodes.get(command)
            if node is None:
                node = ET.SubElement(group, "FCText", {"Name": command})
                nodes[command] = node
            node.text = shortcut
        _write_config(tree, config_path)
        backup = str(backup_path)

    _save_sync_state(state_path, config_path, next_state)
    return {
        "applied": len(changes),
        "cleared": len(clears),
        "already": already,
        "preserved": custom,
        "conflicts": conflicts,
        "backup": backup,
    }


def _freecad_running() -> bool:
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        raise OSError("SystemRoot is not set; cannot check whether FreeCAD is still running.")
    tasklist = Path(system_root) / "System32" / "tasklist.exe"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    completed = subprocess.run(
        [str(tasklist), "/FI", f"IMAGENAME eq {APP_NAME}", "/FO", "CSV", "/NH"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        check=False, creationflags=flags,
    )
    if completed.returncode:
        error = completed.stderr.decode(locale.getpreferredencoding(False), errors="replace").strip()
        raise OSError(f"Cannot check for FreeCAD processes: {error}")
    output = completed.stdout.decode(locale.getpreferredencoding(False), errors="replace")
    return any(row and row[0].casefold() == APP_NAME.casefold()
               for row in csv.reader(output.splitlines()))


def _wait_for_process_exit(process_id: int, executable: str) -> None:
    try:
        handle, current_executable = _process_executable(process_id)
    except OSError:
        handle = None
    if handle is not None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        try:
            if os.path.normcase(str(current_executable)) == os.path.normcase(executable):
                result = kernel32.WaitForSingleObject(handle, MAX_WAIT_SECONDS * 1000)
                if result == WAIT_TIMEOUT:
                    raise TimeoutError("FreeCAD remained open for 12 hours; shortcut sync was cancelled.")
                if result != WAIT_OBJECT_0:
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel32.CloseHandle(handle)

    started = time.monotonic()
    while _freecad_running():
        if time.monotonic() - started > MAX_WAIT_SECONDS:
            raise TimeoutError("FreeCAD remained open for 12 hours; shortcut sync was cancelled.")
        time.sleep(15)


def _worker(request_path: Path) -> None:
    local = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    status_path = local / "DreamPad" / "freecad-shortcut-sync" / "status" / f"{request_path.stem}.json"
    try:
        request = _read_json(request_path)
        process_id = request.get("process_id")
        executable = request.get("executable")
        config = request.get("config")
        mappings = request.get("mappings")
        if (type(process_id) is not int or not isinstance(executable, str) or not isinstance(config, str)
                or not isinstance(mappings, dict)):
            raise ValueError("Invalid pending shortcut synchronization request.")
        _wait_for_process_exit(process_id, executable)
        time.sleep(2)

        state_path = local / "DreamPad" / "freecad_shortcut_sync_state.json"
        result = _apply_shortcuts(Path(config), mappings, state_path)
        result["status"] = "complete"
    except (OSError, ValueError, TimeoutError) as exc:
        result = {"status": "failed", "error": str(exc)}
    _atomic_json(status_path, result)
    request_path.unlink(missing_ok=True)


def _response(state: dict, badge: str, message: str) -> None:
    print(json.dumps({"state": state, "badge": badge, "message": message[:500]},
                     ensure_ascii=True, allow_nan=False))


def _run_integration() -> None:
    try:
        request = json.load(sys.stdin)
        if (not isinstance(request, dict) or request.get("version") != 1
                or request.get("event") not in ("press", "long_press")
                or not isinstance(request.get("state"), dict)):
            raise ValueError("Invalid DreamApp integration request.")

        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "DreamPad"
        appdata_text = os.environ.get("APPDATA")
        if not appdata_text:
            raise ValueError("Windows APPDATA is not available.")
        process_id, executable = _foreground_freecad()
        config_path = _config_path(executable, Path(appdata_text))
        _parse_config(config_path)
        mappings = _profile_shortcuts(base / "profiles.json", _shortcut_map())

        job_id = uuid4().hex
        directory = base / "freecad-shortcut-sync"
        pending = directory / "pending" / f"{job_id}.json"
        status = directory / "status"
        _atomic_json(pending, {
            "request_id": job_id,
            "process_id": process_id,
            "executable": str(executable),
            "config": str(config_path),
            "mappings": mappings,
        })
        flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        try:
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--apply-after-exit", str(pending)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, creationflags=flags,
            )
        except OSError:
            pending.unlink(missing_ok=True)
            raise

        previous_id = request["state"].get("request_id")
        previous_message = ""
        if isinstance(previous_id, str) and re.fullmatch(r"[a-f0-9]{32}", previous_id):
            previous_path = status / f"{previous_id}.json"
            if previous_path.is_file():
                previous = _read_json(previous_path)
                if previous.get("status") == "complete":
                    previous_message = (
                        f" Poprzednio: zapisano {previous.get('applied', 0)}, "
                        f"usunięto {previous.get('cleared', 0)}, zachowano ręczne "
                        f"{previous.get('preserved', 0)}, pominięto konflikty {previous.get('conflicts', 0)}."
                    )
                elif previous.get("status") == "failed":
                    previous_message = f" Poprzednia synchronizacja nie powiodła się: {previous.get('error', '')}"
        _response(
            {"request_id": job_id}, "READY",
            "Synchronizacja zaplanowana. Zamknij wszystkie okna FreeCAD, odczekaj kilka "
            "sekund i uruchom go ponownie. Ręczne skróty i konflikty są pomijane."
            + previous_message,
        )
    except (OSError, ValueError, TimeoutError, json.JSONDecodeError) as exc:
        _response({}, "ERROR", str(exc)[:500])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--apply-after-exit":
        _worker(Path(sys.argv[2]))
    else:
        _run_integration()
