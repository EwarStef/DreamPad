"""Validation of portable, user-approved profile extension packages."""

from dataclasses import dataclass
from io import BytesIO
import json
import re
import stat
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .profiles import LABELLED_ICONS, Button, Profile, decode
from .shortcuts import parse_macro, parse_shortcut


MAX_PACKAGE_BYTES = 16 * 1024 * 1024
MAX_CONTENT_BYTES = 24 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 512
_IDENTIFIER = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)+\Z")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\Z")
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                       *(f"lpt{i}" for i in range(1, 10))})
_SCRIPT_EXTENSIONS = (".py", ".ps1", ".cmd", ".bat", ".ahk")


@dataclass(frozen=True)
class PluginPackage:
    identifier: str
    version: str
    name: str
    author: str
    description: str
    license: str
    profile: Profile | None
    files: dict[str, bytes]
    kind: str = "profile"
    actions: tuple["PluginAction", ...] = ()


@dataclass(frozen=True)
class PluginAction:
    identifier: str
    category: str
    button: Button


def _safe_file_name(name: str) -> bool:
    if not _NAME.fullmatch(name) or name.endswith((".", " ")):
        return False
    return name.split(".", 1)[0].casefold() not in _RESERVED


def _metadata_text(manifest: dict, key: str, limit: int) -> str:
    value = manifest.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Invalid extension {key}.")
    if key in ("name", "author") and any(ord(char) < 32 or char in "<>" for char in value):
        raise ValueError(f"Invalid extension {key}.")
    return value.strip()


def _check_profile(profile: Profile, files: dict[str, bytes]) -> None:
    if profile.name.strip().casefold() == "home" or any(page.kind != "buttons" for page in profile.pages):
        raise ValueError("An extension cannot create a Home or health page.")
    for button in profile.buttons:
        if button.action_type not in ("shortcut", "macro", "integration", "clock", "system", "website"):
            raise ValueError(f"Unsupported extension action: {button.action_type}.")
        if button.shortcut and button.action_type == "shortcut":
            parse_shortcut(button.shortcut)
        if button.shortcut and button.action_type == "macro":
            parse_macro(button.shortcut)
        if button.icon and button.icon not in LABELLED_ICONS:
            if not button.icon.startswith("assets/") or button.icon not in files or not button.icon.lower().endswith(".png"):
                raise ValueError("Extension icons must refer to a PNG in assets.")
        if button.action_type == "integration":
            path = button.script_path
            if not path.startswith("assets/") or path not in files or not path.lower().endswith(_SCRIPT_EXTENSIONS):
                raise ValueError("Integration scripts must refer to a supported file in assets.")
        elif button.script_path:
            raise ValueError("Only integration actions may refer to a script.")
        if button.application_path or button.folder_path or button.target_profile_id or button.target_page_id:
            raise ValueError("An extension contains unsupported action paths.")


def _read_actions(raw: bytes, files: dict[str, bytes]) -> tuple[PluginAction, ...]:
    try:
        content = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Invalid extension actions: {exc}") from exc
    if (not isinstance(content, dict) or type(content.get("schema_version")) is not int
            or content["schema_version"] != 1 or not isinstance(content.get("actions"), list)
            or not 1 <= len(content["actions"]) <= 100):
        raise ValueError("Invalid extension actions.")
    actions: list[PluginAction] = []
    seen: set[str] = set()
    for item in content["actions"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid extension action.")
        identifier = _metadata_text(item, "id", 100)
        name = _metadata_text(item, "name", 100)
        category = _metadata_text(item, "category", 100)
        description = item.get("description", "")
        icon = item.get("icon", "")
        script = item.get("script_path")
        if (not _NAME.fullmatch(identifier) or identifier.casefold() in seen
                or any(ord(char) < 32 or char in "<>" for char in category)
                or not isinstance(description, str) or len(description) > 500
                or not isinstance(icon, str) or not isinstance(script, str)):
            raise ValueError("Invalid extension action.")
        seen.add(identifier.casefold())
        button = Button(identifier, name, description=description, icon=icon,
                        action_type="integration", script_path=script)
        _check_profile(Profile("action", "Action", (), (button,)), files)
        actions.append(PluginAction(identifier, category, button))
    return tuple(actions)


def read_package(data: bytes) -> PluginPackage:
    """Validate a package without extracting or executing any of its contents."""
    if not isinstance(data, bytes) or len(data) > MAX_PACKAGE_BYTES:
        raise ValueError("Extension package exceeds the size limit.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= MAX_FILES:
                raise ValueError("Invalid number of files in extension package.")
            if sum(entry.file_size for entry in entries) > MAX_CONTENT_BYTES:
                raise ValueError("Unpacked extension exceeds the size limit.")
            files: dict[str, bytes] = {}
            seen: set[str] = set()
            for entry in entries:
                name = entry.orig_filename
                folded = name.casefold()
                parts = name.split("/")
                if (name != entry.filename or folded in seen or entry.flag_bits & 1
                        or stat.S_ISLNK(entry.external_attr >> 16)
                        or entry.file_size > MAX_FILE_BYTES):
                    raise ValueError("Invalid or duplicate file in extension package.")
                if entry.is_dir():
                    if name not in ("assets/", "licenses/", "source/") or entry.file_size != 0:
                        raise ValueError("Unsupported extension package directory.")
                    seen.add(folded)
                    continue
                if name not in ("manifest.json", "profile.json", "actions.json", "NOTICE.txt", "sources.txt",
                                "LICENSE-LGPL-2.1.txt", "LICENSE-CC-BY-SA-4.0.txt") and (
                    len(parts) != 2 or parts[0] not in ("assets", "licenses", "source") or not _safe_file_name(parts[1])
                ):
                    raise ValueError("Unsupported extension package file path.")
                seen.add(folded)
                files[name] = archive.read(entry)
    except (BadZipFile, OSError, RuntimeError, NotImplementedError, ZlibError) as exc:
        raise ValueError(f"Cannot read extension package: {exc}") from exc

    try:
        manifest = json.loads(files.pop("manifest.json").decode("utf-8"))
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Invalid extension metadata: {exc}") from exc
    if not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("Unsupported extension package version.")
    kind = manifest.get("kind")
    if kind not in ("profile", "action") or manifest.get("price") != "free":
        raise ValueError("Only free profile and action extensions are currently supported.")
    identifier = _metadata_text(manifest, "id", 100)
    version = _metadata_text(manifest, "version", 40)
    if not _IDENTIFIER.fullmatch(identifier) or not _VERSION.fullmatch(version):
        raise ValueError("Invalid extension ID or version.")
    profile = None
    actions: tuple[PluginAction, ...] = ()
    try:
        if kind == "profile":
            if "actions.json" in files:
                raise ValueError("A profile extension cannot contain actions.json.")
            raw_profile = files.pop("profile.json").decode("utf-8")
            profile_data = json.loads(raw_profile)
            if not isinstance(profile_data, dict) or profile_data.get("schema_version") != 18:
                raise ValueError("An extension must use profile schema version 18.")
            profiles = decode(raw_profile)
            if len(profiles) != 1:
                raise ValueError("An extension must contain exactly one profile.")
            profile = profiles[0]
            _check_profile(profile, files)
        else:
            if "profile.json" in files:
                raise ValueError("An action extension cannot contain profile.json.")
            actions = _read_actions(files.pop("actions.json"), files)
    except (KeyError, UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"Invalid extension contents: {exc}") from exc
    return PluginPackage(
        identifier, version, _metadata_text(manifest, "name", 100),
        _metadata_text(manifest, "author", 100), _metadata_text(manifest, "description", 1000),
        _metadata_text(manifest, "license", 200), profile, files, kind, actions,
    )
