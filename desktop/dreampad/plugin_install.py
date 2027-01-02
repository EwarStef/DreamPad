"""Install validated profile extensions without executing their scripts."""

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

from .plugin_package import MAX_PACKAGE_BYTES, PluginAction, PluginPackage, read_package
from .profiles import Profile, encode, save, validate, validate_reserved_cache_pages


@dataclass(frozen=True)
class InstalledPlugin:
    identifier: str
    version: str
    name: str
    profile_id: str
    asset_directory: str
    kind: str = "profile"


def _registry_path(profile_path: Path) -> Path:
    return profile_path.parent / "plugins.json"


def _icon_root(identifier: str, directory: str) -> Path:
    program = identifier.rsplit(".", 1)[-1]
    reserved = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                *(f"lpt{i}" for i in range(1, 10))}
    if program in reserved:
        program = f"{program}-plugin"
    return Path(__file__).resolve().parent / "assets" / program / directory


def _is_icon(name: str) -> bool:
    return name.startswith("assets/") and name.lower().endswith(".png")


def _write_package_files(package: PluginPackage, root: Path, icon_root: Path) -> None:
    for name, content in package.files.items():
        target = icon_root / name[7:] if _is_icon(name) else root.joinpath(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as file:
            file.write(content)


def installed_plugins(profile_path: Path) -> list[InstalledPlugin]:
    path = _registry_path(profile_path)
    if not path.exists():
        return []
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read installed extensions: {exc}") from exc
    if not isinstance(content, dict) or content.get("schema_version") != 1 or not isinstance(content.get("plugins"), list):
        raise ValueError("Invalid installed extensions file.")
    records: list[InstalledPlugin] = []
    for item in content["plugins"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid installed extension entry.")
        identifier, version, name = item.get("identifier"), item.get("version"), item.get("name")
        profile_id, asset_directory = item.get("profile_id"), item.get("asset_directory")
        if (not isinstance(identifier, str) or not identifier or not isinstance(version, str) or not version
                or not isinstance(name, str) or not name or not isinstance(profile_id, str) or not profile_id
                or not isinstance(asset_directory, str) or not asset_directory):
            raise ValueError("Invalid installed extension entry.")
        if len(asset_directory) != 32 or any(ch not in "0123456789abcdef" for ch in asset_directory):
            raise ValueError("Invalid installed extension asset directory.")
        kind = item.get("kind", "profile")
        if kind not in ("profile", "action"):
            raise ValueError("Invalid installed extension kind.")
        records.append(InstalledPlugin(identifier, version, name, profile_id, asset_directory, kind=kind))
    if len({item.identifier for item in records}) != len(records):
        raise ValueError("Duplicate installed extension ID.")
    return records


def _save_registry(profile_path: Path, records: list[InstalledPlugin]) -> None:
    path = _registry_path(profile_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = {
        "schema_version": 1,
        "plugins": [
            {"identifier": p.identifier, "version": p.version, "name": p.name,
             "profile_id": p.profile_id, "asset_directory": p.asset_directory, "kind": p.kind}
            for p in records
        ],
    }
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(content, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _create_profile(package: PluginPackage, asset_root: Path, icon_root: Path) -> Profile:
    template = package.profile
    if template is None:
        raise ValueError("The extension does not contain a profile.")
    button_ids = {button.id: uuid4().hex for button in template.buttons}
    buttons = tuple(replace(
        button,
        id=button_ids[button.id],
        icon=str(icon_root / button.icon[7:])
        if button.icon.startswith("assets/") else button.icon,
        script_path=str(asset_root / button.script_path) if button.script_path else "",
    ) for button in template.buttons)
    pages = tuple(replace(
        page, id=uuid4().hex,
        slots=tuple(button_ids[identifier] if identifier is not None else None for identifier in page.slots),
    ) for page in template.pages)
    return replace(template, id=uuid4().hex, buttons=buttons, pages=pages)


def installed_actions(profile_path: Path) -> list[PluginAction]:
    actions: list[PluginAction] = []
    for record in installed_plugins(profile_path):
        if record.kind != "action":
            continue
        root = profile_path.parent / "plugin-assets" / record.asset_directory
        try:
            with (root / "package.zip").open("rb") as file:
                data = file.read(MAX_PACKAGE_BYTES + 1)
        except OSError as exc:
            raise ValueError(f"Cannot read installed action extension {record.name}: {exc}") from exc
        package = read_package(data)
        if (package.kind, package.identifier, package.version) != (record.kind, record.identifier, record.version):
            raise ValueError(f"Installed action extension {record.name} does not match its registry.")
        for action in package.actions:
            button = action.button
            icon_root = _icon_root(record.identifier, record.asset_directory)
            legacy_icon = root / button.icon
            actions.append(replace(
                action,
                identifier=f"{record.identifier}:{action.identifier}",
                button=replace(button,
                               icon=str(legacy_icon if legacy_icon.is_file() else icon_root / button.icon[7:])
                               if button.icon.startswith("assets/") else button.icon,
                               script_path=str(root / button.script_path)),
            ))
    return actions


def install_package(
    data: bytes, profiles: list[Profile], profile_path: Path, *, transfer_executables: bool = False,
) -> list[Profile]:
    package = read_package(data)
    records = installed_plugins(profile_path)
    if any(record.identifier == package.identifier for record in records):
        raise ValueError("This extension is already installed.")
    if package.kind == "action":
        directory = uuid4().hex
        root = profile_path.parent / "plugin-assets" / directory
        icon_root = _icon_root(package.identifier, directory)
        root.mkdir(parents=True, exist_ok=False)
        try:
            _write_package_files(package, root, icon_root)
            (root / "package.zip").write_bytes(data)
            record = InstalledPlugin(package.identifier, package.version, package.name, "action", directory, "action")
            _save_registry(profile_path, [*records, record])
        except (OSError, ValueError):
            shutil.rmtree(root)
            if icon_root.exists():
                shutil.rmtree(icon_root)
            raise
        return profiles
    if package.profile is None:
        raise ValueError("The extension does not contain a profile.")
    if any(profile.name.casefold() == package.profile.name.casefold() for profile in profiles):
        raise ValueError("A profile with the extension's name already exists.")
    executable_names = {name.casefold() for name in package.profile.executables}
    conflicts = any(executable.casefold() in executable_names for profile in profiles for executable in profile.executables)
    if conflicts and not transfer_executables:
        raise ValueError("An executable is already assigned to another profile.")

    directory = uuid4().hex
    root = profile_path.parent / "plugin-assets" / directory
    icon_root = _icon_root(package.identifier, directory)
    new_profile = _create_profile(package, root, icon_root)
    updated = [
        replace(profile, executables=tuple(name for name in profile.executables if name.casefold() not in executable_names))
        if transfer_executables else profile for profile in profiles
    ] + [new_profile]
    encode(updated)
    root.mkdir(parents=True, exist_ok=False)
    try:
        _write_package_files(package, root, icon_root)
        save(profile_path, updated)
    except (OSError, ValueError):
        shutil.rmtree(root)
        if icon_root.exists():
            shutil.rmtree(icon_root)
        raise
    record = InstalledPlugin(package.identifier, package.version, package.name, new_profile.id, directory)
    try:
        _save_registry(profile_path, [*records, record])
    except (OSError, ValueError) as exc:
        try:
            save(profile_path, profiles)
        except (OSError, ValueError) as rollback_exc:
            raise OSError(f"Cannot save extension registry ({exc}); profile rollback failed: {rollback_exc}") from rollback_exc
        shutil.rmtree(root)
        if icon_root.exists():
            shutil.rmtree(icon_root)
        raise OSError(f"Cannot save extension registry: {exc}") from exc
    return updated


def update_package(
    data: bytes, profiles: list[Profile], profile_path: Path, *, protect_cache_pages: bool = True,
) -> list[Profile]:
    package = read_package(data)
    records = installed_plugins(profile_path)
    matches = [record for record in records if record.identifier == package.identifier]
    if not matches:
        raise ValueError("This extension is not installed.")
    record = matches[0]
    if package.kind != record.kind:
        raise ValueError("The extension update cannot change its kind.")
    try:
        old_version = tuple(int(part) for part in record.version.split("."))
        if len(old_version) != 3 or any(part < 0 for part in old_version):
            raise ValueError
    except ValueError as exc:
        raise ValueError("Invalid installed extension version.") from exc
    if tuple(int(part) for part in package.version.split(".")) <= old_version:
        raise ValueError("The extension update must have a newer version.")
    if record.kind == "profile" and not any(profile.id == record.profile_id for profile in profiles):
        raise ValueError("The installed extension profile no longer exists.")

    old_root = (profile_path.parent / "plugin-assets" / record.asset_directory).absolute()
    directory = uuid4().hex
    new_root = (profile_path.parent / "plugin-assets" / directory).absolute()
    old_icon_root = _icon_root(record.identifier, record.asset_directory).absolute()
    icon_root = _icon_root(package.identifier, directory).absolute()

    def update_reference(value: str) -> str:
        if not value or not Path(value).is_absolute():
            return value
        try:
            relative = Path(value).relative_to(old_root)
        except ValueError:
            try:
                relative = Path(value).relative_to(old_icon_root)
            except ValueError:
                return value
            name = f"assets/{relative.as_posix()}"
        else:
            name = relative.as_posix()
        if name not in package.files:
            raise ValueError(f"The update is missing a referenced extension file: {name}")
        return str(icon_root / name[7:] if _is_icon(name) else new_root.joinpath(*name.split("/")))

    updated = [
        replace(profile, buttons=tuple(
            replace(button, icon=update_reference(button.icon), script_path=update_reference(button.script_path))
            for button in profile.buttons
        ))
        for profile in profiles
    ]
    if protect_cache_pages:
        validate_reserved_cache_pages(profiles, updated)
    encode(updated)
    new_root.mkdir(parents=True, exist_ok=False)
    try:
        _write_package_files(package, new_root, icon_root)
        if package.kind == "action":
            (new_root / "package.zip").write_bytes(data)
        save(profile_path, updated)
    except (OSError, ValueError):
        shutil.rmtree(new_root)
        if icon_root.exists():
            shutil.rmtree(icon_root)
        raise
    replacement = InstalledPlugin(package.identifier, package.version, package.name, record.profile_id, directory, record.kind)
    try:
        _save_registry(profile_path, [replacement if item.identifier == package.identifier else item for item in records])
    except (OSError, ValueError) as exc:
        try:
            save(profile_path, profiles)
        except (OSError, ValueError) as rollback_exc:
            raise OSError(f"Cannot save extension registry ({exc}); profile rollback failed: {rollback_exc}") from rollback_exc
        shutil.rmtree(new_root)
        if icon_root.exists():
            shutil.rmtree(icon_root)
        raise OSError(f"Cannot save extension registry: {exc}") from exc
    return updated


def uninstall_package(
    identifier: str, profiles: list[Profile], profile_path: Path, *, remove_profile: bool,
    protect_cache_pages: bool = True,
) -> list[Profile]:
    records = installed_plugins(profile_path)
    matches = [record for record in records if record.identifier == identifier]
    if not matches:
        raise ValueError("This extension is not installed.")
    record = matches[0]
    updated = [profile for profile in profiles if record.kind != "profile" or not remove_profile or profile.id != record.profile_id]
    if protect_cache_pages:
        validate_reserved_cache_pages(profiles, updated)
    validate(updated)
    save(profile_path, updated)
    try:
        _save_registry(profile_path, [item for item in records if item.identifier != identifier])
    except (OSError, ValueError) as exc:
        try:
            save(profile_path, profiles)
        except (OSError, ValueError) as rollback_exc:
            raise OSError(f"Cannot save extension registry ({exc}); profile rollback failed: {rollback_exc}") from rollback_exc
        raise OSError(f"Cannot save extension registry: {exc}") from exc
    return updated
