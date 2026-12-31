"""Validated profile configuration and atomic local persistence."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
from uuid import uuid4

from .action_catalog import SYSTEM_KEY_ICONS
from .shortcuts import parse_shortcut

PAGE_SIZE = 20
LEGACY_PAGE_SIZE = 32
HOME_SIZE = 10
FOLDER_ICON = "dreampad:folder"
FOLDER_COLOR = "#30345D"
WINDOW_LAYOUT_ICON = "dreampad:window-layout"
APPLICATION_ICON = "dreampad:application"
DEFAULT_ACTION_ICONS = {
    "shortcut": "dreampad:shortcut",
    "macro": "dreampad:macro",
    "script": "dreampad:script",
    "integration": "dreampad:integration",
    "application": APPLICATION_ICON,
    "folder": FOLDER_ICON,
    "system": FOLDER_ICON,
    "window_layout": WINDOW_LAYOUT_ICON,
    "website": "dreampad:website",
    "navigate": "dreampad:navigate",
}
LIBRARY_ICON_NAMES = frozenset({
    "volume-up", "volume-down", "volume-mute", "volume-on", "play", "pause", "play-pause", "stop",
    "next-track", "previous-track", "copy", "paste", "cut", "undo", "redo",
    "save", "save-as", "print", "search", "select-all", "open", "new",
    "computer", "recycle-bin", "lock", "settings", "close", "refresh",
    "terminal", "download", "upload", "home", "back", "forward",
    "calendar", "mail", "camera", "microphone", "internet", "clock", "music",
    "power", "wifi", "bluetooth", "brightness-up", "brightness-down", "microphone-mute",
    "favorites", "new-project", "open-project", "import", "export", "save-all",
    "duplicate", "delete", "rename", "zoom-in", "zoom-out", "replace",
    "preferences", "tools", "properties", "filter", "help", "color-picker",
})
LABELLED_ICONS = frozenset(DEFAULT_ACTION_ICONS.values()) | frozenset(
    f"dreampad:{name}" for name in LIBRARY_ICON_NAMES
)

SHORTCUT_ICONS = {
    (0xAD,): "volume-mute", (0xAE,): "volume-down", (0xAF,): "volume-up",
    (0xB0,): "next-track", (0xB1,): "previous-track",
    (0xB2,): "stop", (0xB3,): "play-pause",
    (0x11, ord("C")): "copy", (0x11, ord("V")): "paste",
    (0x11, ord("X")): "cut", (0x11, ord("Z")): "undo",
    (0x11, ord("Y")): "redo", (0x11, ord("S")): "save",
    (0x10, 0x11, ord("S")): "save-as", (0x11, ord("P")): "print",
    (0x11, ord("F")): "search", (0x11, ord("A")): "select-all",
    (0x11, ord("O")): "open", (0x11, ord("N")): "new",
    (0x5B, ord("E")): "computer", (0x5B, ord("L")): "lock",
    (0x5B, ord("I")): "settings", (0x12, 0x73): "close",
    (0x74,): "refresh", (0x12, 0x25): "back", (0x12, 0x27): "forward",
    (0xA6,): "back", (0xA7,): "forward", (0xA8,): "refresh", (0xA9,): "stop",
    (0xAA,): "search", (0xAB,): "favorites", (0xAC,): "home",
    (0xB4,): "mail", (0xB5,): "music", (0xB6,): "application", (0xB7,): "application",
}


@dataclass(frozen=True)
class Button:
    id: str
    name: str
    description: str = ""
    color: str = "#0078D4"
    icon: str = ""
    shortcut: str = ""
    action_type: str = "shortcut"
    script_path: str = ""
    application_path: str = ""
    folder_path: str = ""
    url: str = ""
    target_profile_id: str = ""
    target_page_id: str = ""


def default_action_icon(button: Button) -> str:
    if button.action_type == "system":
        system_icon = {"this_pc": "computer", "downloads": "download"}.get(button.shortcut)
        if system_icon:
            return f"dreampad:{system_icon}"
    if button.action_type == "shortcut" and button.shortcut:
        system_icon = SYSTEM_KEY_ICONS.get(button.shortcut.strip().casefold())
        if system_icon:
            return f"dreampad:{system_icon}"
        try:
            keys = parse_shortcut(button.shortcut)
        except ValueError:
            pass
        else:
            canonical = (*sorted(keys[:-1]), keys[-1])
            if canonical in SHORTCUT_ICONS:
                return f"dreampad:{SHORTCUT_ICONS[canonical]}"
    return DEFAULT_ACTION_ICONS.get(button.action_type, "")


@dataclass(frozen=True)
class Page:
    name: str
    slots: tuple[str | None, ...]
    kind: str = "buttons"
    id: str = field(default_factory=lambda: uuid4().hex)


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    executables: tuple[str, ...]
    buttons: tuple[Button, ...] = ()
    pages: tuple[Page, ...] = ()
    selected_page_index: int = 0
    enabled: bool = True
    auto_switch: bool = True

    def __post_init__(self) -> None:
        if not self.pages:
            page_count = max(1, (len(self.buttons) + PAGE_SIZE - 1) // PAGE_SIZE)
            pages = []
            for index in range(page_count):
                ids = tuple(button.id for button in self.buttons[index * PAGE_SIZE:(index + 1) * PAGE_SIZE])
                pages.append(Page(f"Page {index + 1}", ids + (None,) * (PAGE_SIZE - len(ids))))
            object.__setattr__(self, "pages", tuple(pages))


def is_home_page(profile: Profile, page_index: int) -> bool:
    if profile.name.strip().casefold() != "home" or not 0 <= page_index < len(profile.pages):
        return False
    homes = [index for index, page in enumerate(profile.pages) if page.kind == "home"]
    return page_index == (homes[0] if homes else 0)


def is_health_page(profile: Profile, page_index: int) -> bool:
    return 0 <= page_index < len(profile.pages) and profile.pages[page_index].kind == "health"


def is_reserved_cache_page(profile: Profile, page_index: int) -> bool:
    return (profile.name.strip().casefold() == "home" and 0 <= page_index < len(profile.pages)
            and profile.pages[page_index].name.strip().casefold() in ("cache 1", "cache 2"))


def validate_reserved_cache_pages(before: list[Profile], after: list[Profile]) -> None:
    for candidate in after:
        if candidate.name.strip().casefold() != "home":
            continue
        previous = next((profile for profile in before if profile.id == candidate.id), None)
        for name in ("cache 1", "cache 2"):
            old_ids = {
                page.id for page in previous.pages
                if previous.name.strip().casefold() == "home" and page.name.strip().casefold() == name
            } if previous is not None else set()
            new_ids = {page.id for page in candidate.pages if page.name.strip().casefold() == name}
            if len(new_ids) > 1 and not new_ids.issubset(old_ids):
                raise ValueError("Cache 1 and Cache 2 must each have a unique page name.")
    for profile in before:
        reserved = [page for index, page in enumerate(profile.pages) if is_reserved_cache_page(profile, index)]
        if not reserved:
            continue
        candidate = next((item for item in after if item.id == profile.id), None)
        if candidate is None or candidate.name.strip().casefold() != "home":
            raise ValueError("Cache 1 and Cache 2 are protected and cannot be changed or deleted.")
        old_buttons = {button.id: button for button in profile.buttons}
        new_buttons = {button.id: button for button in candidate.buttons}
        for page in reserved:
            current = next((item for item in candidate.pages if item.id == page.id), None)
            if current != page or any(
                old_buttons.get(identifier) != new_buttons.get(identifier)
                for identifier in page.slots if identifier is not None
            ):
                raise ValueError("Cache 1 and Cache 2 are protected and cannot be changed or deleted.")


def arrange_buttons(
    profile: Profile, buttons: tuple[Button, ...], preferred_page: int, *, protect_cache_pages: bool = True,
) -> Profile:
    if not 0 <= preferred_page < len(profile.pages):
        raise ValueError("Selected page is out of range.")
    by_id = {button.id: button for button in buttons}
    if len(by_id) != len(buttons):
        raise ValueError("Button IDs must be unique within a profile.")
    slots = [[identifier if identifier in by_id else None for identifier in page.slots] for page in profile.pages]
    assigned = {identifier for page in slots for identifier in page if identifier is not None}
    page_order = list(range(preferred_page, len(slots))) + list(range(preferred_page))
    free = deque((page, slot) for page in page_order for slot, value in enumerate(slots[page])
                 if value is None and not is_health_page(profile, page)
                 and not (protect_cache_pages and is_reserved_cache_page(profile, page))
                 and (not is_home_page(profile, page) or slot < HOME_SIZE))
    names = [page.name for page in profile.pages]
    kinds = [page.kind for page in profile.pages]
    for button in buttons:
        if button.id in assigned:
            continue
        if not free:
            slots.append([None] * PAGE_SIZE)
            names.append(f"Page {len(slots)}")
            kinds.append("buttons")
            free.extend((len(slots) - 1, index) for index in range(PAGE_SIZE))
        page, slot = free.popleft()
        slots[page][slot] = button.id
        assigned.add(button.id)
    pages = tuple(
        replace(profile.pages[index], name=name, slots=tuple(page), kind=kind)
        if index < len(profile.pages) else Page(name, tuple(page), kind)
        for index, (name, page, kind) in enumerate(zip(names, slots, kinds))
    )
    ordered = tuple(by_id[identifier] for page in pages for identifier in page.slots if identifier is not None)
    return replace(profile, buttons=ordered, pages=pages)


def move_button(profile: Profile, button_id: str, destination: int) -> Profile:
    slots = [identifier for page in profile.pages for identifier in page.slots]
    if not 0 <= destination < len(slots):
        raise ValueError("Button destination is out of range.")
    if is_health_page(profile, destination // PAGE_SIZE):
        raise ValueError("The computer health page cannot contain buttons.")
    if is_home_page(profile, destination // PAGE_SIZE) and destination % PAGE_SIZE >= HOME_SIZE:
        raise ValueError("Home has only ten button positions.")
    try:
        current = slots.index(button_id)
    except ValueError as exc:
        raise ValueError("Button is not assigned to a page.") from exc
    slots[current], slots[destination] = slots[destination], slots[current]
    pages = tuple(
        replace(page, slots=tuple(slots[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]))
        for index, page in enumerate(profile.pages)
    )
    by_id = {button.id: button for button in profile.buttons}
    ordered = tuple(by_id[identifier] for identifier in slots if identifier is not None)
    return replace(profile, buttons=ordered, pages=pages)


def copy_button(profile: Profile, button_id: str, destination: int) -> Profile:
    slots = [identifier for page in profile.pages for identifier in page.slots]
    if not 0 <= destination < len(slots):
        raise ValueError("Button destination is out of range.")
    if slots[destination] is not None:
        raise ValueError("Button destination is occupied.")
    page_index = destination // PAGE_SIZE
    if is_health_page(profile, page_index):
        raise ValueError("The computer health page cannot contain buttons.")
    if is_home_page(profile, page_index) and destination % PAGE_SIZE >= HOME_SIZE:
        raise ValueError("Home has only ten button positions.")
    by_id = {button.id: button for button in profile.buttons}
    try:
        button = by_id[button_id]
        if button_id not in slots:
            raise KeyError(button_id)
    except KeyError as exc:
        raise ValueError("Button is not assigned to a page.") from exc
    identifier = uuid4().hex
    while identifier in by_id:
        identifier = uuid4().hex
    by_id[identifier] = replace(button, id=identifier)
    slots[destination] = identifier
    pages = tuple(
        replace(page, slots=tuple(slots[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]))
        for index, page in enumerate(profile.pages)
    )
    ordered = tuple(by_id[value] for value in slots if value is not None)
    return replace(profile, buttons=ordered, pages=pages)


def copy_button_between_profiles(
    source: Profile, button_id: str, destination: Profile, destination_page_id: str,
) -> tuple[Profile, str]:
    source_slots = tuple(identifier for page in source.pages for identifier in page.slots)
    if button_id not in source_slots:
        raise ValueError("Button is not assigned to a page.")
    source_button = next((button for button in source.buttons if button.id == button_id), None)
    if source_button is None:
        raise ValueError("Button is not assigned to a page.")
    page_index = next(
        (index for index, page in enumerate(destination.pages) if page.id == destination_page_id), -1,
    )
    if page_index < 0:
        raise ValueError("The selected page no longer exists.")
    if is_health_page(destination, page_index):
        raise ValueError("The computer health page cannot contain buttons.")
    page = destination.pages[page_index]
    limit = HOME_SIZE if is_home_page(destination, page_index) else PAGE_SIZE
    try:
        slot = page.slots[:limit].index(None)
    except ValueError as exc:
        raise ValueError("The selected page has no free positions.") from exc
    identifier = uuid4().hex
    existing_ids = {button.id for button in destination.buttons}
    while identifier in existing_ids:
        identifier = uuid4().hex
    copied = replace(source_button, id=identifier)
    slots = list(page.slots)
    slots[slot] = identifier
    pages = list(destination.pages)
    pages[page_index] = replace(page, slots=tuple(slots))
    updated = replace(destination, buttons=destination.buttons + (copied,), pages=tuple(pages))
    return updated, identifier


def button_slot(profile: Profile, button_id: str) -> int:
    for page_index, page in enumerate(profile.pages):
        for slot_index, identifier in enumerate(page.slots):
            if identifier == button_id:
                return page_index * PAGE_SIZE + slot_index
    raise ValueError("Button is not assigned to a page.")


DEFAULT_PROFILES = (
    ("Home", ()),
    ("FreeCAD", ("freecad.exe",)),
    ("KiCad", ("kicad.exe", "pcbnew.exe", "eeschema.exe")),
    ("Outlook", ("outlook.exe", "olk.exe")),
    ("Teams", ("teams.exe", "ms-teams.exe")),
    ("Word", ("winword.exe",)),
    ("Excel", ("excel.exe",)),
    ("PowerPoint", ("powerpnt.exe",)),
    ("Visual Studio", ("devenv.exe",)),
    ("VS Code", ("code.exe",)),
    ("Photoshop", ("photoshop.exe",)),
    ("Blender", ("blender.exe",)),
)

SYSTEM_FOLDERS = {
    "this_pc": "This device",
    "documents": "Documents",
    "downloads": "Downloads",
}


def new_profile(name: str, executables: tuple[str, ...] = ()) -> Profile:
    return Profile(uuid4().hex, name, executables)


def default_home(profile: Profile) -> Profile:
    buttons = (
        *(Button(uuid4().hex, label, color="#6554C0", shortcut=target, action_type="system")
          for target, label in SYSTEM_FOLDERS.items()),
    )
    pages = list(profile.pages)
    if pages[0].slots.count(None) < len(buttons):
        pages.insert(0, Page("Home", (None,) * PAGE_SIZE))
    slots = list(pages[0].slots)
    for preferred, button in enumerate(buttons):
        slot = preferred if slots[preferred] is None else slots.index(None)
        slots[slot] = button.id
    name = "Home" if not profile.buttons and len(profile.pages) == 1 and pages[0].name == "Page 1" else pages[0].name
    pages[0] = replace(pages[0], name=name, slots=tuple(slots), kind="home")
    return replace(profile, buttons=profile.buttons + buttons, pages=tuple(pages), selected_page_index=0)


def migrate_home(profile: Profile) -> Profile:
    """Keep existing actions while reserving the first page for ten Home tiles."""
    first = profile.pages[0]
    by_id = {button.id: button for button in profile.buttons}
    old_widgets = {
        identifier for identifier in first.slots if identifier is not None
        and (by_id[identifier].action_type == "clock"
             or (by_id[identifier].action_type == "shortcut"
                 and by_id[identifier].shortcut in ("VolumeDown", "VolumeMute", "VolumeUp")))
    }
    ordinary = [identifier for identifier in first.slots if identifier is not None and identifier not in old_widgets]
    home = ordinary[:HOME_SIZE]
    overflow = ordinary[HOME_SIZE:] + [identifier for identifier in first.slots if identifier in old_widgets]
    pages = [replace(first, slots=tuple(home) + (None,) * (PAGE_SIZE - len(home)), kind="home"), *profile.pages[1:]]
    for identifier in overflow:
        for index in range(1, len(pages)):
            if pages[index].kind != "health" and None in pages[index].slots:
                slots = list(pages[index].slots)
                slots[slots.index(None)] = identifier
                pages[index] = replace(pages[index], slots=tuple(slots))
                break
        else:
            pages.append(Page(f"Page {len(pages) + 1}", (identifier,) + (None,) * (PAGE_SIZE - 1)))
    return replace(profile, pages=tuple(pages))


def add_health_page(profile: Profile) -> Profile:
    health = Page("Computer health", (None,) * PAGE_SIZE, "health")
    return replace(profile, pages=(profile.pages[0], health, *profile.pages[1:]),
                   selected_page_index=profile.selected_page_index + (profile.selected_page_index > 0))


def validate_button(button: Button) -> None:
    if not button.id.strip():
        raise ValueError("Button ID must not be empty.")
    if not button.name.strip() and not button.icon.strip() and button.action_type not in DEFAULT_ACTION_ICONS:
        raise ValueError("Button needs a name or a PNG icon.")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", button.color):
        raise ValueError("Button color must be a hexadecimal color, for example #0078D4.")
    if (button.action_type not in ("shortcut", "macro", "script", "integration", "clock", "system", "application", "folder", "website", "window_layout", "navigate")
            or not isinstance(button.script_path, str) or not isinstance(button.application_path, str)
            or not isinstance(button.folder_path, str) or not isinstance(button.url, str)
            or not isinstance(button.target_profile_id, str) or not isinstance(button.target_page_id, str)):
        raise ValueError("Invalid button action type or script path.")
    if button.action_type == "system" and button.shortcut not in SYSTEM_FOLDERS:
        raise ValueError("Unsupported Windows system folder.")
    if (button.action_type == "application"
            and PureWindowsPath(button.application_path.strip()).suffix.casefold() not in (".exe", ".lnk")):
        raise ValueError("Select an application .exe or .lnk file.")
    if button.action_type == "folder" and not PureWindowsPath(button.folder_path.strip()).is_absolute():
        raise ValueError("Select an absolute folder path.")
    if (button.action_type == "integration"
            and PureWindowsPath(button.script_path.strip()).suffix.casefold() not in (".py", ".ps1", ".cmd", ".bat", ".ahk")):
        raise ValueError("Select a .py, .ps1, .cmd, .bat or .ahk integration script.")
    if button.action_type == "website":
        from .url_validation import validate_url
        validate_url(button.url)
    if button.action_type == "navigate" and (not button.target_profile_id or not button.target_page_id):
        raise ValueError("Select a target profile and page.")


def validate(profiles: list[Profile], *, page_size: int = PAGE_SIZE) -> None:
    if not profiles:
        raise ValueError("At least one profile is required.")
    ids: set[str] = set()
    executables: set[str] = set()
    for profile in profiles:
        if not profile.id or not profile.name.strip():
            raise ValueError("Profile ID and name must not be empty.")
        if type(profile.enabled) is not bool:
            raise ValueError("Profile enabled state must be a boolean.")
        if type(profile.auto_switch) is not bool:
            raise ValueError("Profile automatic switching state must be a boolean.")
        if (
            type(profile.selected_page_index) is not int
            or not 0 <= profile.selected_page_index < len(profile.pages)
        ):
            raise ValueError("Selected page index must refer to an existing profile page.")
        if profile.id in ids:
            raise ValueError("Profile IDs must be unique.")
        ids.add(profile.id)
        button_ids: set[str] = set()
        for button in profile.buttons:
            validate_button(button)
            if button.id in button_ids:
                raise ValueError("Button IDs must be unique within a profile.")
            button_ids.add(button.id)
        used: set[str] = set()
        page_ids: set[str] = set()
        for page in profile.pages:
            if not isinstance(page.id, str) or not page.id or page.id in page_ids:
                raise ValueError("Page IDs must be nonempty and unique within a profile.")
            page_ids.add(page.id)
            if not isinstance(page.name, str) or not page.name.strip() or len(page.slots) != page_size:
                raise ValueError(f"Each page needs a name and exactly {page_size} slots.")
            for identifier in page.slots:
                if identifier is not None:
                    if not isinstance(identifier, str) or identifier not in button_ids or identifier in used:
                        raise ValueError("Each page slot must refer to a unique button in the profile.")
                    used.add(identifier)
        if used != button_ids:
            raise ValueError("Every button must be assigned to exactly one page slot.")
        for executable in profile.executables:
            normalized = executable.casefold()
            if (
                not executable
                or executable != executable.strip()
                or "/" in executable
                or "\\" in executable
                or not normalized.endswith(".exe")
            ):
                raise ValueError("Executables must be executable file names ending in .exe.")
            if normalized in executables:
                raise ValueError(f"Executable is assigned more than once: {executable}")
            executables.add(normalized)


def validate_home(profiles: list[Profile]) -> None:
    for profile in profiles:
        if sum(page.kind == "home" for page in profile.pages) > 1:
            raise ValueError("A profile can contain only one Home page.")
        for index, page in enumerate(profile.pages):
            if page.kind not in ("buttons", "health", "home"):
                raise ValueError("Unsupported page type.")
            if is_home_page(profile, index) and any(page.slots[HOME_SIZE:]):
                raise ValueError("The Home page has only ten button positions.")
            if page.kind == "health" and any(page.slots):
                raise ValueError("A computer health page must be empty.")


def migrate_page_grid(profile: Profile) -> Profile:
    selected_id = profile.pages[profile.selected_page_index].id
    pages = []
    for page in profile.pages:
        pages.append(replace(page, slots=page.slots[:PAGE_SIZE]))
        overflow = page.slots[PAGE_SIZE:]
        if any(identifier is not None for identifier in overflow):
            suffix = " (cont.)"
            prefix = page.name.encode("utf-8")[:64 - len(suffix)].decode("utf-8", errors="ignore").rstrip()
            pages.append(Page(prefix + suffix, overflow + (None,) * (PAGE_SIZE - len(overflow))))
    selected = next(index for index, page in enumerate(pages) if page.id == selected_id)
    return replace(profile, pages=tuple(pages), selected_page_index=selected)


def decode(text: str) -> list[Profile]:
    try:
        data = json.loads(text)
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18)):
            raise ValueError("Unsupported profile configuration version.")
        version = data["schema_version"]
        entries = data["profiles"]
        if not isinstance(entries, list):
            raise ValueError("Profiles must be a list.")
        profiles = []
        for item in entries:
            if not isinstance(item, dict):
                raise ValueError("Each profile must be an object.")
            identifier, name, executables = item["id"], item["name"], item["executables"]
            if not isinstance(identifier, str) or not isinstance(name, str):
                raise ValueError("Profile ID and name must be strings.")
            if not isinstance(executables, list) or not all(isinstance(x, str) for x in executables):
                raise ValueError("Executables must be a list of strings.")
            buttons = []
            if version >= 2:
                raw_buttons = item["buttons"]
                if not isinstance(raw_buttons, list):
                    raise ValueError("Buttons must be a list.")
                for raw in raw_buttons:
                    if not isinstance(raw, dict):
                        raise ValueError("Each button must be an object.")
                    fields = [raw[key] for key in ("id", "name", "description", "color", "icon", "shortcut")]
                    if not all(isinstance(value, str) for value in fields):
                        raise ValueError("Button fields must be strings.")
                    if version >= 5:
                        fields.extend([raw["action_type"], raw["script_path"]])
                        if not all(isinstance(value, str) for value in fields[-2:]):
                            raise ValueError("Button action fields must be strings.")
                    if version >= 7:
                        if not isinstance(raw["application_path"], str):
                            raise ValueError("Application path must be a string.")
                        fields.append(raw["application_path"])
                    if version >= 12:
                        if not isinstance(raw["folder_path"], str):
                            raise ValueError("Folder path must be a string.")
                        fields.append(raw["folder_path"])
                    if version >= 16:
                        if not isinstance(raw["url"], str):
                            raise ValueError("Website URL must be a string.")
                        fields.append(raw["url"])
                    if version >= 17:
                        if not isinstance(raw["target_profile_id"], str) or not isinstance(raw["target_page_id"], str):
                            raise ValueError("Navigation target IDs must be strings.")
                        fields.extend((raw["target_profile_id"], raw["target_page_id"]))
                    button = Button(*fields)
                    if version < 14 and button.action_type == "folder" and not button.icon.strip():
                        name, description = button.name.strip(), button.description.strip()
                        button = replace(
                            button, name="", icon=FOLDER_ICON,
                            color=FOLDER_COLOR if button.color.casefold() == "#0078d4" else button.color,
                            description=f"{name} — {description}" if name and description else name or description,
                        )
                    if (version < 15 and button.action_type == "folder" and button.icon == FOLDER_ICON
                            and not button.name.strip() and button.description.strip()):
                        button = replace(button, name=button.description.partition(" — ")[0].strip())
                    buttons.append(button)
            pages: list[Page] = []
            if version >= 3:
                raw_pages = item["pages"]
                if not isinstance(raw_pages, list) or not raw_pages:
                    raise ValueError("A profile must contain at least one page.")
                for raw_page in raw_pages:
                    if not isinstance(raw_page, dict) or not isinstance(raw_page.get("name"), str):
                        raise ValueError("Each page must have a string name.")
                    slots = raw_page["slots"]
                    if not isinstance(slots, list) or not all(value is None or isinstance(value, str) for value in slots):
                        raise ValueError("Page slots must be button IDs or null.")
                    kind = raw_page.get("kind") if version >= 9 else "buttons"
                    if not isinstance(kind, str):
                        raise ValueError("Page type must be a string.")
                    if version >= 17:
                        page_id = raw_page["id"]
                        if not isinstance(page_id, str):
                            raise ValueError("Page ID must be a string.")
                        pages.append(Page(raw_page["name"], tuple(slots), kind, page_id))
                    else:
                        pages.append(Page(raw_page["name"], tuple(slots), kind))
            selected_page_index = item["selected_page_index"] if version >= 4 else 0
            if type(selected_page_index) is not int:
                raise ValueError("Selected page index must be an integer.")
            enabled = item["enabled"] if version >= 12 else True
            if type(enabled) is not bool:
                raise ValueError("Profile enabled state must be a boolean.")
            auto_switch = item["auto_switch"] if version >= 13 else True
            if type(auto_switch) is not bool:
                raise ValueError("Profile automatic switching state must be a boolean.")
            profiles.append(
                Profile(identifier, name, tuple(executables), tuple(buttons), tuple(pages), selected_page_index,
                        enabled, auto_switch)
            )
        validate(profiles, page_size=LEGACY_PAGE_SIZE if 3 <= version < 18 else PAGE_SIZE)
        if 3 <= version < 18:
            profiles = [migrate_page_grid(profile) for profile in profiles]
        if version < 11:
            used_names = {profile.name.strip().casefold() for profile in profiles}
            renamed = []
            for profile in profiles:
                if profile.name.strip().casefold() == "home":
                    candidate = "Home (copy)"
                    suffix = 2
                    while candidate.casefold() in used_names:
                        candidate = f"Home (copy {suffix})"
                        suffix += 1
                    used_names.add(candidate.casefold())
                    renamed.append(replace(profile, name=candidate))
                else:
                    renamed.append(profile)
            profiles = [
                replace(profile, name="Home") if profile.name.strip().casefold() == "default" else profile
                for profile in renamed
            ]
        if version < 6:
            profiles = [default_home(profile) if is_home_page(profile, 0) else profile for profile in profiles]
        if version < 8:
            profiles = [migrate_home(profile) if is_home_page(profile, 0) else profile for profile in profiles]
        if version < 9:
            profiles = [add_health_page(profile) if is_home_page(profile, 0) else profile for profile in profiles]
        if version < 10:
            profiles = [
                replace(profile, pages=(replace(profile.pages[0], kind="home"), *profile.pages[1:]))
                if profile.name.strip().casefold() == "home" else profile
                for profile in profiles
            ]
        validate_home(profiles)
        return profiles
    except (json.JSONDecodeError, KeyError) as exc:
        raise ValueError(f"Invalid profile configuration: {exc}") from exc


def encode(profiles: list[Profile]) -> str:
    validate(profiles)
    validate_home(profiles)
    return json.dumps(
        {
            "schema_version": 18,
            "profiles": [
                {
                    "id": p.id,
                    "name": p.name,
                    "executables": list(p.executables),
                    "selected_page_index": p.selected_page_index,
                    "enabled": p.enabled,
                    "auto_switch": p.auto_switch,
                    "buttons": [
                        {
                            "id": b.id, "name": b.name, "description": b.description,
                            "color": b.color, "icon": b.icon, "shortcut": b.shortcut,
                            "action_type": b.action_type, "script_path": b.script_path,
                            "application_path": b.application_path,
                            "folder_path": b.folder_path,
                            "url": b.url,
                            "target_profile_id": b.target_profile_id, "target_page_id": b.target_page_id,
                        }
                        for b in p.buttons
                    ],
                    "pages": [{"id": page.id, "name": page.name, "slots": list(page.slots), "kind": page.kind} for page in p.pages],
                }
                for p in profiles
            ],
        },
        ensure_ascii=False,
        indent=2,
    ) + "\n"


def save(path: Path, profiles: list[Profile]) -> None:
    content = encode(profiles)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as file:
            temp_path = Path(file.name)
            file.write(content)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load(path: Path) -> list[Profile]:
    if not path.exists():
        profiles = [
            add_health_page(default_home(new_profile(name, executables))) if name == "Home" else new_profile(name, executables)
            for name, executables in DEFAULT_PROFILES
        ]
        save(path, profiles)
        return profiles
    text = path.read_text(encoding="utf-8")
    profiles = decode(text)
    version = json.loads(text)["schema_version"]
    if version < 18:
        backup = path.with_name(f"{path.name}.before-grid20-{uuid4().hex}.bak")
        with backup.open("x", encoding="utf-8", newline="") as file:
            try:
                file.write(text)
                file.flush()
                os.fsync(file.fileno())
            except OSError:
                file.close()
                backup.unlink(missing_ok=True)
                raise
        save(path, profiles)
    return profiles


def match_profile(profiles: list[Profile], executable: str) -> Profile | None:
    target = executable.casefold()
    return next(
        (profile for profile in profiles if profile.enabled and target in (e.casefold() for e in profile.executables)),
        None,
    )
