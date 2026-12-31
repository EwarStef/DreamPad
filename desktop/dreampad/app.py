"""Local profile manager with an experimental USB connectivity probe."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from collections import deque
from dataclasses import asdict, dataclass, replace
from pathlib import Path
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable
from uuid import uuid4

from PySide6.QtCore import QBuffer, QDate, QEvent, QFileInfo, QIODevice, QLockFile, QMimeData, QModelIndex, QObject, QPersistentModelIndex, QPoint, QSettings, QSize, QThreadPool, QTime, QTimer, Qt
from PySide6.QtGui import QColor, QCloseEvent, QDrag, QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QIcon, QImage, QMouseEvent, QPaintEvent, QPainter, QPalette, QPen, QPixmap, QResizeEvent, QShowEvent
from PySide6.QtSerialPort import QSerialPortInfo
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFileIconProvider, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QGroupBox, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSlider, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from .foreground import foreground_executable
from .action_catalog import BUILTIN_ACTIONS, KEYBOARD_PRESETS, SYSTEM_KEY_ICONS
from .device_probe import DeviceInfo, DeviceMetrics, DeviceProbe, FooterButton, page_needs_icons
from .computer_health import ComputerHealth, HealthSample, METRICS
from .plugin_catalog import CatalogEntry, MarketplaceFetch, MarketplaceSignals, version_key
from .plugin_install import InstalledPlugin, install_package, installed_actions, installed_plugins, uninstall_package, update_package
from .plugin_package import MAX_PACKAGE_BYTES, read_package
from .presets import PRESETS, append_preset
from .preview import COLUMNS, FOLDER_ICON, FOLDER_PREVIEW_ICON_SIZE, ICON_LIBRARY, PREVIEW_ICON_SIZE, ProfilePreview, button_icon_reference, load_icon, load_png_image
from .scripts import application_command, script_command
from .shortcuts import send_macro, send_shortcut
from .windows_actions import SystemKeyOperation, SystemKeySignals, activate_running_application, application_icon_source, get_system_volume, has_application_icon, open_application_shortcut, open_folder, open_system_folder, set_system_mute, set_system_volume
from .website import IconFetch, IconFetchSignals, open_website, validate_url
from .integration import IntegrationJob, load_icon as load_integration_icon, load_state as load_integration_state, load_text as load_integration_text, save_state as save_integration_state
from .window_layout import LayoutOperation, LayoutSignals, Window, delete_layout, load_layout, save_layout
from . import __version__, localization
from .localization import LocalizedLabel, translate
from .profiles import (
    DEFAULT_ACTION_ICONS, FOLDER_COLOR, HOME_SIZE, LABELLED_ICONS, PAGE_SIZE, SYSTEM_FOLDERS, WINDOW_LAYOUT_ICON, Button, Page, Profile, add_health_page, arrange_buttons, button_slot, decode, default_action_icon, is_health_page, is_home_page,
    load, match_profile, migrate_home, is_reserved_cache_page, validate_reserved_cache_pages,
    copy_button_between_profiles, move_button as move_profile_button,
    new_profile, save, validate_button,
)


DisplayPageKey = tuple[str, int, str, tuple[tuple[str, ...] | None, ...], int, str, str]
_logger = logging.getLogger(__name__)
_MAX_FIRMWARE_TIMING_LINES = 5000


def valid_navigation_record(line: str) -> bool:
    _, separator, body = line.partition("NAV_TIMING ")
    if not separator:
        return False
    fields: dict[str, str] = {}
    for token in body.split():
        name, separator, value = token.partition("=")
        if not separator or not re.fullmatch(r"[a-z_][a-z0-9_]*", name) or name in fields:
            return False
        fields[name] = value
    numeric = (
        "index", "page", "irq", "press", "lvgl_pressed", "release", "clicked", "request",
        "tx_start", "sent", "response", "cache_lookup_start", "cache_lookup_end",
        "first_page_frame", "commit", "setup", "refresh", "first_flush", "swap",
        "wait_start", "vsync1", "vsync2", "ready",
    )
    optional_numeric = (
        "staged_prepared", "staged_presented", "local_handler_return", "local_wait_us",
        "local_wait_count", "bitmap_pixels_start", "bitmap_pixels_end", "bitmap_switch_start",
    )
    return (
        all(re.fullmatch(r"-?\d+", fields.get(name, "")) for name in numeric)
        and all(re.fullmatch(r"-?\d+", fields[name]) for name in optional_numeric if name in fields)
        and bool(re.fullmatch(r"[a-z0-9_-]+", fields.get("kind", "")))
        and bool(re.fullmatch(r"[a-z0-9_-]+", fields.get("path", "")))
        and fields.get("cache") in ("hit", "miss", "unknown")
        and all(name in fields and re.fullmatch(r"(?:[0-9a-f]{32})?", fields[name])
                for name in ("request_transfer", "page_transfer"))
    )


@dataclass
class NavigationDumpCapture:
    expected: int | None = None
    dropped: int = 0
    indices: set[int] | None = None
    status: str = "waiting"

    def consume(self, line: str) -> None:
        if line.startswith("FIRMWARE_TIMING_OVERFLOW:") and self.status in ("incomplete", "invalid"):
            self.status = "invalid"
            return
        header = re.search(r"\bNAV_TIMING_BUFFER count=(\d+) dropped=(\d+)\b", line)
        if header:
            self.expected, self.dropped = map(int, header.groups())
            self.indices = set()
            self.status = "incomplete"
            return
        record = re.search(r"\bNAV_TIMING index=(\d+)\b", line)
        if "NAV_TIMING " in line and self.indices is not None:
            if not record or not valid_navigation_record(line):
                self.status = "invalid"
                return
            index = int(record.group(1))
            if index in self.indices:
                self.status = "invalid"
            self.indices.add(index)
            return
        end = re.search(r"\bNAV_TIMING_DUMP_DONE count=(\d+)\b", line)
        if end:
            if (self.status != "invalid" and self.expected is not None and
                    int(end.group(1)) == self.expected and self.dropped == 0 and
                    self.indices is not None and len(self.indices) == self.expected and
                    all(0 <= index < self.expected for index in self.indices)):
                self.status = "complete"
            else:
                self.status = "incomplete"


@dataclass(frozen=True)
class FooterNavigationConfig:
    target_profile_id: str = ""
    target_page_id: str = ""
    icon: str = ""
    button: Button | None = None


def load_footer_navigation(path: Path) -> tuple[FooterNavigationConfig, FooterNavigationConfig]:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("navigation/footer_buttons")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read footer navigation settings {path}: {settings.status().name}")
    if value is None:
        return FooterNavigationConfig(), FooterNavigationConfig()
    try:
        data = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid footer navigation settings in {path}.") from exc
    if not isinstance(data, list) or len(data) != 2:
        raise ValueError(f"Invalid footer navigation settings in {path}.")
    buttons: list[FooterNavigationConfig] = []
    for item in data:
        if (not isinstance(item, list) or len(item) not in (3, 4)
                or not all(isinstance(part, str) for part in item[:3])
                or bool(item[1]) != bool(item[0])
                or len(item[2]) > 2048
                or any(ord(char) < 32 or ord(char) == 127 for char in item[2])):
            raise ValueError(f"Invalid footer navigation settings in {path}.")
        button = None
        if len(item) == 4 and item[3] is not None:
            button_data = item[3]
            if (not isinstance(button_data, dict)
                    or set(button_data) != set(Button.__dataclass_fields__)
                    or not all(isinstance(part, str) for part in button_data.values())
                    or item[0] or item[1]):
                raise ValueError(f"Invalid footer navigation settings in {path}.")
            try:
                button = Button(**button_data)
                validate_button(button)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid footer navigation settings in {path}.") from exc
        buttons.append(FooterNavigationConfig(
            target_profile_id=item[0], target_page_id=item[1], icon=item[2], button=button,
        ))
    return buttons[0], buttons[1]


def save_footer_navigation(
    path: Path, buttons: tuple[FooterNavigationConfig, FooterNavigationConfig],
) -> None:
    if len(buttons) != 2 or any(not isinstance(button, FooterNavigationConfig) for button in buttons):
        raise ValueError("Invalid footer navigation settings.")
    for button in buttons:
        if (not all(isinstance(value, str) for value in (
                button.target_profile_id, button.target_page_id, button.icon,
            ))
                or bool(button.target_profile_id) != bool(button.target_page_id)
                or len(button.icon) > 2048
                or any(ord(char) < 32 or ord(char) == 127 for char in button.icon)
                or (button.button is not None and (
                    not isinstance(button.button, Button) or button.target_profile_id or button.target_page_id
                ))):
            raise ValueError("Invalid footer navigation settings.")
        if button.button is not None:
            try:
                validate_button(button.button)
            except ValueError as exc:
                raise ValueError("Invalid footer navigation settings.") from exc
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue(
        "navigation/footer_buttons",
        json.dumps([
            [button.target_profile_id, button.target_page_id, button.icon,
             asdict(button.button) if button.button is not None else None]
            for button in buttons
        ]),
    )
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save footer navigation settings {path}: {settings.status().name}")


THEME_COLORS = {
    "light": {
        "background": "#f2f5ff", "surface": "#ffffff", "text": "#20294b", "muted": "#586784",
        "input": "#f7f9ff", "border": "#cbd6ed", "button": "#edf2ff", "hover": "#dfe8ff",
        "disabled": "#7c88a0", "selection": "#d9e3ff", "accent": "#6554c0",
        "accent_hover": "#5544a9", "accent_text": "#ffffff", "empty_tile": "#dce2ed",
        "tile_border": "#adb9d1", "focus": "#34759c",
    },
    "dark": {
        "background": "#1e1e1e", "surface": "#252526", "text": "#eeeeee", "muted": "#b3b3b3",
        "input": "#303030", "border": "#3a3a3a", "button": "#313131", "hover": "#41404e",
        "disabled": "#929292", "selection": "#474052", "accent": "#4154bf",
        "accent_hover": "#745ff0", "accent_text": "#ffffff", "empty_tile": "#303030",
        "tile_border": "#4b4b4b", "focus": "#65d2f3",
    },
}


def acquire_instance_lock(path: Path) -> QLockFile:
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if lock.error() == QLockFile.LockError.LockFailedError:
            raise RuntimeError("DreamApp is already running. Check the system tray for the existing window.")
        raise OSError(f"Cannot lock {path}: {lock.error().name}")
    return lock


def load_theme(path: Path) -> str:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    theme = settings.value("appearance/theme", "system")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read appearance settings {path}: {settings.status().name}")
    if not isinstance(theme, str) or theme not in ("system", *THEME_COLORS):
        raise ValueError(f"Unsupported saved theme in {path}.")
    return theme


def save_theme(path: Path, theme: str) -> None:
    if theme not in ("system", *THEME_COLORS):
        raise ValueError("Unsupported theme.")
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("appearance/theme", theme)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save appearance settings {path}: {settings.status().name}")


def load_page_display(path: Path) -> str:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("device/page_display", "both")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read device settings {path}: {settings.status().name}")
    if not isinstance(value, str) or value not in ("name", "number", "both"):
        raise ValueError(f"Unsupported saved page display in {path}.")
    return value


def save_page_display(path: Path, value: str) -> None:
    if value not in ("name", "number", "both"):
        raise ValueError("Unsupported device page display.")
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("device/page_display", value)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save device settings {path}: {settings.status().name}")


def load_adaptive_cache_enabled(path: Path) -> bool:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("device/adaptive_cache_enabled", True)
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read device settings {path}: {settings.status().name}")
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value in ("true", "false"):
        return value == "true"
    raise ValueError(f"Unsupported saved adaptive cache setting in {path}.")


def save_adaptive_cache_enabled(path: Path, enabled: bool) -> None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("device/adaptive_cache_enabled", enabled)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save device settings {path}: {settings.status().name}")


def load_header_clock_size(path: Path) -> str:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("device/header_clock_size", "100")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read device settings {path}: {settings.status().name}")
    if not isinstance(value, str) or value not in ("50", "75", "100"):
        raise ValueError(f"Unsupported saved header clock size in {path}.")
    return value


def save_header_clock_size(path: Path, value: str) -> None:
    if value not in ("50", "75", "100"):
        raise ValueError("Unsupported header clock size.")
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("device/header_clock_size", value)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save device settings {path}: {settings.status().name}")


def load_actions_enabled(path: Path) -> bool:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("actions/enabled", False)
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read action settings {path}: {settings.status().name}")
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value in ("true", "false"):
        return value == "true"
    raise ValueError(f"Unsupported saved action setting in {path}.")


def save_actions_enabled(path: Path, enabled: bool) -> None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("actions/enabled", enabled)
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save action settings {path}: {settings.status().name}")


@dataclass(frozen=True)
class UsbIdentity:
    vendor: int
    product: int
    serial: str


def usb_identity(port: QSerialPortInfo) -> UsbIdentity | None:
    serial = port.serialNumber().strip()
    if not port.hasVendorIdentifier() or not port.hasProductIdentifier() or not serial:
        return None
    return UsbIdentity(port.vendorIdentifier(), port.productIdentifier(), serial)


def load_usb_identity(path: Path) -> UsbIdentity | None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("usb/device")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read USB settings {path}: {settings.status().name}")
    if value is None:
        return None
    try:
        data = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid saved USB device in {path}.") from exc
    if (
        not isinstance(data, dict) or set(data) != {"vendor", "product", "serial"}
        or type(data["vendor"]) is not int or not 0 <= data["vendor"] <= 0xFFFF
        or type(data["product"]) is not int or not 0 <= data["product"] <= 0xFFFF
        or not isinstance(data["serial"], str) or not data["serial"].strip()
        or data["serial"] != data["serial"].strip()
    ):
        raise ValueError(f"Invalid saved USB device in {path}.")
    return UsbIdentity(data["vendor"], data["product"], data["serial"])


def save_usb_identity(path: Path, identity: UsbIdentity) -> None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    settings.setValue("usb/device", json.dumps({
        "vendor": identity.vendor, "product": identity.product, "serial": identity.serial,
    }))
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save USB settings {path}: {settings.status().name}")


def load_home_target(path: Path) -> tuple[str, str] | None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    value = settings.value("navigation/home_target")
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot read Home target settings {path}: {settings.status().name}")
    if value is None:
        return None
    try:
        target = json.loads(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid Home target in {path}.") from exc
    if (not isinstance(target, list) or len(target) != 2
            or not all(isinstance(item, str) and item for item in target)):
        raise ValueError(f"Invalid Home target in {path}.")
    return target[0], target[1]


def save_home_target(path: Path, target: tuple[str, str] | None) -> None:
    settings = QSettings(str(path), QSettings.Format.IniFormat)
    if target is None:
        settings.remove("navigation/home_target")
    else:
        settings.setValue("navigation/home_target", json.dumps(target))
    settings.sync()
    if settings.status() != QSettings.Status.NoError:
        raise OSError(f"Cannot save Home target settings {path}: {settings.status().name}")


def resolved_theme(theme: str) -> str:
    if theme != "system":
        return theme
    scheme = QApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return "dark"
    if scheme == Qt.ColorScheme.Light:
        return "light"
    return "dark" if QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128 else "light"


def theme_stylesheet(theme: str) -> str:
    colors = THEME_COLORS[resolved_theme(theme)]
    chevron = (Path(__file__).parent / "assets" / "chevron.svg").as_posix().replace('"', '\\"')
    check = (Path(__file__).parent / "assets" / "check.svg").as_posix().replace('"', '\\"')
    return f"""
        QWidget {{ color: {colors["text"]}; font-family: "Segoe UI"; font-size: 10pt; }}
        QMainWindow, QDialog, QWidget#canvas {{ background-color: {colors["background"]}; }}
        QScrollArea {{ background-color: {colors["background"]}; border: none; }}
        QFrame#card {{
            background-color: {colors["surface"]}; border: 1px solid {colors["border"]};
            border-radius: 2px;
        }}
        QLabel {{ background: transparent; border: none; }}
        QLabel#brandTitle {{ font-size: 20pt; font-weight: 700; }}
        QLabel#sectionTitle {{ font-size: 12pt; font-weight: 600; }}
        QLabel#muted {{ color: {colors["muted"]}; }}
        QLineEdit, QListWidget, QComboBox, QSpinBox {{
            background-color: {colors["input"]}; border: 1px solid {colors["border"]};
            border-radius: 2px; padding: 6px; selection-background-color: {colors["selection"]};
            selection-color: {colors["text"]};
        }}
        QLineEdit:focus, QListWidget:focus, QComboBox:focus, QSpinBox:focus {{
            border: 2px solid {colors["focus"]};
        }}
        QListWidget::item {{ padding: 7px 8px; border-radius: 6px; }}
        QListWidget::item:selected {{ background-color: {colors["selection"]}; color: {colors["text"]}; }}
        QComboBox QAbstractItemView {{
            background-color: {colors["surface"]}; color: {colors["text"]};
            selection-background-color: {colors["selection"]}; selection-color: {colors["text"]};
        }}
        QComboBox {{ padding-right: 28px; }}
        QComboBox::drop-down {{ subcontrol-origin: border; subcontrol-position: center right; border: none; width: 26px; }}
        QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 8px; }}
        QPushButton {{
            background-color: {colors["button"]}; border: 1px solid {colors["border"]};
            border-radius: 2px; padding: 7px 10px;
        }}
        QPushButton:hover {{ background-color: {colors["hover"]}; }}
        QPushButton:focus {{ border: 2px solid {colors["focus"]}; }}
        QPushButton[role="navigation"] {{
            background-color: transparent; border: 0; border-left: 3px solid transparent;
            text-align: left; padding: 8px 10px;
        }}
        QPushButton[role="navigation"]:hover {{ background-color: {colors["hover"]}; }}
        QPushButton[role="navigation"]:checked {{
            background-color: {colors["selection"]}; border-left: 3px solid {colors["focus"]};
        }}
        QPushButton[role="navigation"]:focus {{ border: 1px solid {colors["focus"]}; }}
        QPushButton[role="primary"] {{
            background-color: {colors["accent"]}; color: {colors["accent_text"]};
            border: 1px solid {colors["accent"]}; font-weight: 600;
        }}
        QPushButton[role="primary"]:hover {{ background-color: {colors["accent_hover"]}; }}
        QPushButton:disabled {{ color: {colors["disabled"]}; background-color: {colors["input"]}; }}
        QPushButton[role="primary"]:disabled {{
            color: {colors["disabled"]}; background-color: {colors["input"]}; border-color: {colors["border"]};
        }}
        QCheckBox {{ spacing: 7px; background: transparent; }}
        QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {colors["border"]};
                               border-radius: 4px; background: {colors["input"]}; }}
        QCheckBox::indicator:checked {{ background: #6554c0; border-color: #6554c0; image: url("{check}"); }}
        QCheckBox::indicator:disabled {{ background: {colors["input"]}; border-color: {colors["border"]}; }}
        QCheckBox::indicator:checked:disabled {{ background: #5f6782; image: url("{check}"); }}
        QCheckBox:disabled {{ color: {colors["disabled"]}; }}
        QMenu {{ background-color: {colors["surface"]}; border: 1px solid {colors["border"]}; padding: 4px; }}
        QMenu::item {{ padding: 6px 20px; border-radius: 5px; }}
        QMenu::item:selected {{ background-color: {colors["selection"]}; }}
        QScrollBar:vertical {{ background: {colors["background"]}; width: 10px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: {colors["border"]}; border-radius: 5px; min-height: 30px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar:horizontal {{ background: {colors["background"]}; height: 10px; margin: 0; }}
        QScrollBar::handle:horizontal {{ background: {colors["border"]}; border-radius: 5px; min-width: 30px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    """


def display_page_key(profile: Profile, page_index: int) -> DisplayPageKey:
    page = profile.pages[page_index]
    by_id = {button.id: button for button in profile.buttons}
    slots = tuple(
        None if identifier is None else (
            identifier, by_id[identifier].name, by_id[identifier].color, by_id[identifier].shortcut,
            by_id[identifier].action_type, by_id[identifier].script_path, by_id[identifier].icon,
            by_id[identifier].application_path, by_id[identifier].folder_path, by_id[identifier].url,
            by_id[identifier].target_profile_id, by_id[identifier].target_page_id,
        )
        for identifier in page.slots
    )
    return profile.id, page_index, page.name, slots, len(profile.pages), page.kind, page.id


class ButtonDialog(QDialog):
    def __init__(self, button: Button, parent: QWidget, *, icon_base: Path | None = None,
                 profiles: list[Profile] | None = None, initial_step: int = 0,
                 save_allowed: Callable[[], bool] | None = None) -> None:
        super().__init__(parent)
        self.save_allowed = save_allowed
        self.setWindowTitle("Button configuration")
        self.button_id = button.id
        self.previous_action = button.action_type
        self.automatic_icon = ""
        self.icon_base = icon_base if icon_base is not None else Path.cwd()
        self.icon_error = ""
        self.preview_icon = QIcon()
        self.pending_application_icon: QImage | None = None
        self.application_icon_source = button.application_path.strip() if button.icon.strip() else ""
        self.pending_website_icon: QImage | None = None
        self.website_icon_source = button.url.strip()
        self.website_fetch_url = ""
        self.website_fetch_id = 0
        self.website_fetching = False
        self.accept_when_website_ready = False
        self.website_signals = IconFetchSignals()
        self.website_signals.finished.connect(self.website_icon_fetched)
        self.name = QLineEdit(button.name)
        self.description = QLineEdit(button.description)
        self.color = QLineEdit(button.color)
        self.icon = QLineEdit(button.icon)
        self.shortcut = QLineEdit(button.shortcut)
        self.keyboard_preset = QComboBox()
        self.keyboard_preset.setEditable(True)
        self.keyboard_preset.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.keyboard_preset.addItem("Select a keyboard action...", "")
        for label, shortcut in KEYBOARD_PRESETS:
            self.keyboard_preset.addItem(label, shortcut)
        keyboard_completer = self.keyboard_preset.completer()
        if keyboard_completer is not None:
            keyboard_completer.setFilterMode(Qt.MatchFlag.MatchContains)
            keyboard_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.action_type = QComboBox()
        self.action_type.setEditable(True)
        self.action_type.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for definition in BUILTIN_ACTIONS:
            self.action_type.addItem(f"{definition.category} / {definition.name}", definition.identifier)
        completer = self.action_type.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        if button.action_type == "system":
            self.action_type.addItem("Existing Windows folder (legacy)", "system")
        self.action_type.setCurrentIndex(self.action_type.findData(button.action_type))
        self.system_folder = QComboBox()
        for target, label in SYSTEM_FOLDERS.items():
            self.system_folder.addItem(label, target)
        if button.action_type == "system":
            self.system_folder.setCurrentIndex(self.system_folder.findData(button.shortcut))
        self.script_path = QLineEdit(button.script_path)
        self.application_path = QLineEdit(button.application_path)
        self.folder_path = QLineEdit(button.folder_path)
        self.website_url = QLineEdit(button.url)
        self.website_url.setPlaceholderText("https://example.com")
        self.navigation_profiles = profiles if profiles is not None else []
        self.target_profile = QComboBox()
        self.target_page = QComboBox()
        self.target_profile.addItem(translate(self, "Select a profile"), "")
        for profile in self.navigation_profiles:
            label = profile.name if profile.enabled else translate(self, f"{profile.name} (disabled)")
            self.target_profile.addItem(label, profile.id)
        profile_index = self.target_profile.findData(button.target_profile_id)
        if button.target_profile_id and profile_index < 0:
            self.target_profile.addItem(translate(self, f"Missing profile ({button.target_profile_id})"), button.target_profile_id)
            profile_index = self.target_profile.count() - 1
        self.target_profile.setCurrentIndex(max(0, profile_index))
        self.populate_navigation_pages(button.target_page_id)
        self.target_profile.currentIndexChanged.connect(lambda _: self.populate_navigation_pages())
        appearance_form = QFormLayout()
        for label, field in (
            ("Name", self.name), ("Description", self.description),
        ):
            appearance_form.addRow(label, field)
        color_field = QWidget()
        color_layout = QHBoxLayout(color_field)
        color_layout.setContentsMargins(0, 0, 0, 0)
        color_layout.addWidget(self.color)
        color_button = QPushButton("Choose...")
        color_button.clicked.connect(self.choose_color)
        color_layout.addWidget(color_button)
        appearance_form.addRow("Color (#RRGGBB)", color_field)
        icon_field = QWidget()
        icon_layout = QHBoxLayout(icon_field)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.addWidget(self.icon)
        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse_icon)
        icon_layout.addWidget(browse)
        appearance_form.addRow("PNG icon", icon_field)
        action_form = QFormLayout()
        action_form.addRow("Action", self.action_type)
        form = QFormLayout()
        self.action_form = form
        self.shortcut_label = LocalizedLabel("Macro")
        form.addRow(self.shortcut_label, self.shortcut)
        form.addRow("Shortcut", self.keyboard_preset)
        if button.action_type == "system":
            form.addRow("Existing Windows folder", self.system_folder)
        script_field = QWidget()
        script_layout = QHBoxLayout(script_field)
        script_layout.setContentsMargins(0, 0, 0, 0)
        script_layout.addWidget(self.script_path)
        self.browse_script_button = QPushButton("Browse...")
        self.browse_script_button.clicked.connect(self.browse_script)
        script_layout.addWidget(self.browse_script_button)
        form.addRow("Script path", script_field)
        application_field = QWidget()
        application_layout = QHBoxLayout(application_field)
        application_layout.setContentsMargins(0, 0, 0, 0)
        application_layout.addWidget(self.application_path)
        self.browse_application_button = QPushButton("Browse...")
        self.browse_application_button.clicked.connect(self.browse_application)
        application_layout.addWidget(self.browse_application_button)
        form.addRow("Application (.exe or .lnk)", application_field)
        folder_field = QWidget()
        folder_layout = QHBoxLayout(folder_field)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.addWidget(self.folder_path)
        self.browse_folder_button = QPushButton("Browse...")
        self.browse_folder_button.clicked.connect(self.browse_folder)
        folder_layout.addWidget(self.browse_folder_button)
        form.addRow("Folder path", folder_field)
        form.addRow("Website URL", self.website_url)
        self.navigation_dialog = QDialog(self)
        self.navigation_dialog.setWindowTitle("Choose navigation target")
        navigation_form = QFormLayout()
        navigation_form.addRow("Target profile", self.target_profile)
        navigation_form.addRow("Target page", self.target_page)
        navigation_controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        navigation_controls.accepted.connect(self.navigation_dialog.accept)
        navigation_controls.rejected.connect(self.navigation_dialog.reject)
        navigation_layout = QVBoxLayout(self.navigation_dialog)
        navigation_layout.addLayout(navigation_form)
        navigation_layout.addWidget(navigation_controls)
        self.navigation_target = QPushButton("Choose target...")
        self.navigation_target.clicked.connect(self.choose_navigation_target)
        form.addRow("Navigation", self.navigation_target)
        self.settings_empty = QLabel("This action has no additional settings.")
        form.addRow(self.settings_empty)
        self.tile_preview = QPushButton()
        self.tile_preview.setProperty("userText", True)
        self.tile_preview.setEnabled(False)
        self.tile_preview.setFixedSize(QSize(150, 90))
        self.tile_preview.setIconSize(PREVIEW_ICON_SIZE)
        self.preview_warning = LocalizedLabel()
        self.preview_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_warning.setWordWrap(True)
        self.steps = QStackedWidget()
        action_page = QWidget()
        action_page.setLayout(action_form)
        settings_page = QWidget()
        settings_page.setLayout(form)
        appearance_page = QWidget()
        appearance_layout = QVBoxLayout(appearance_page)
        appearance_layout.addLayout(appearance_form)
        appearance_layout.addWidget(QLabel("Preview"))
        appearance_layout.addWidget(self.tile_preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        appearance_layout.addWidget(self.preview_warning)
        note = QLabel("Default icons include the Name. Custom PNGs display when Name is empty.")
        note.setWordWrap(True)
        appearance_layout.addWidget(note)
        for page in (action_page, settings_page, appearance_page):
            self.steps.addWidget(page)
        self.step_label = LocalizedLabel()
        self.back_button = QPushButton("Back")
        self.next_button = QPushButton("Next")
        self.save_button = QPushButton("Save")
        cancel_button = QPushButton("Cancel")
        self.back_button.clicked.connect(lambda: self.set_step(self.steps.currentIndex() - 1))
        self.next_button.clicked.connect(lambda: self.set_step(self.steps.currentIndex() + 1))
        self.save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        controls = QHBoxLayout()
        controls.addWidget(cancel_button)
        controls.addStretch()
        controls.addWidget(self.back_button)
        controls.addWidget(self.next_button)
        controls.addWidget(self.save_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.step_label)
        layout.addWidget(self.steps)
        layout.addLayout(controls)
        self.set_step(initial_step)
        self.name.textChanged.connect(self.update_preview)
        self.shortcut.textChanged.connect(self.update_preview)
        self.shortcut.textChanged.connect(self.sync_keyboard_preset)
        self.keyboard_preset.currentIndexChanged.connect(self.select_keyboard_preset)
        self.keyboard_preset.lineEdit().textEdited.connect(self.shortcut.setText)
        self.system_folder.currentIndexChanged.connect(self.update_preview)
        self.color.textChanged.connect(self.update_preview)
        self.icon.textChanged.connect(self.update_preview_icon)
        self.action_type.currentIndexChanged.connect(self.update_action_fields)
        self.website_url.textChanged.connect(self.website_url_changed)
        self.website_url.editingFinished.connect(self.prepare_website_icon)
        self.update_action_fields()
        self.sync_keyboard_preset()
        self.update_preview_icon()
        self.update_save_enabled()

    def update_save_enabled(self, _status: str = "") -> None:
        self.save_button.setEnabled(self.save_allowed is None or self.save_allowed())

    def set_step(self, index: int) -> None:
        if not 0 <= index < self.steps.count():
            return
        self.steps.setCurrentIndex(index)
        self.step_label.setText(("1. Action", "2. Settings", "3. Appearance and preview")[index])
        self.back_button.setEnabled(index > 0)
        self.next_button.setVisible(index < self.steps.count() - 1)
        self.save_button.setVisible(index == self.steps.count() - 1)

    def choose_navigation_target(self) -> None:
        profile_id = self.target_profile.currentData()
        page_id = self.target_page.currentData()
        if self.navigation_dialog.exec() != QDialog.DialogCode.Accepted:
            self.target_profile.setCurrentIndex(max(0, self.target_profile.findData(profile_id)))
            self.populate_navigation_pages(page_id)
        self.update_navigation_target()

    def update_navigation_target(self) -> None:
        profile = self.target_profile.currentText() if self.target_profile.currentData() else ""
        page = self.target_page.currentText() if self.target_page.currentData() else ""
        self.navigation_target.setText(f"{profile} / {page}" if profile and page else translate(self, "Choose target..."))

    def choose_color(self) -> None:
        initial = QColor(self.color.text().strip())
        if not initial.isValid():
            initial = QColor("#0078D4")
        selected = QColorDialog.getColor(initial, self, "Choose button color")
        if selected.isValid():
            self.color.setText(selected.name().upper())

    def populate_navigation_pages(self, selected_id: str = "") -> None:
        self.target_page.clear()
        self.target_page.addItem(translate(self, "Select a page"), "")
        profile_id = self.target_profile.currentData()
        profile = next((item for item in self.navigation_profiles if item.id == profile_id), None)
        if profile is not None:
            for index, page in enumerate(profile.pages):
                self.target_page.addItem(f"{index + 1}: {page.name}", page.id)
        index = self.target_page.findData(selected_id)
        if selected_id and index < 0:
            self.target_page.addItem(translate(self, f"Missing page ({selected_id})"), selected_id)
            index = self.target_page.count() - 1
        self.target_page.setCurrentIndex(max(0, index))

    def update_action_fields(self) -> None:
        action = self.action_type.currentData()
        if action != self.previous_action and self.automatic_icon and self.icon.text().strip() == self.automatic_icon:
            self.icon.clear()
        if action != self.previous_action:
            self.automatic_icon = ""
        self.previous_action = action
        is_script = action in ("script", "integration")
        self.shortcut.setEnabled(action in ("shortcut", "macro"))
        self.keyboard_preset.setEnabled(action == "shortcut")
        self.shortcut.setPlaceholderText("e.g. V, F" if action == "macro" else "e.g. Ctrl+S")
        self.script_path.setEnabled(is_script)
        self.browse_script_button.setEnabled(is_script)
        self.system_folder.setEnabled(action == "system")
        self.application_path.setEnabled(action == "application")
        self.browse_application_button.setEnabled(action == "application")
        self.folder_path.setEnabled(action == "folder")
        self.browse_folder_button.setEnabled(action == "folder")
        self.website_url.setEnabled(action == "website")
        self.target_profile.setEnabled(action == "navigate")
        self.target_page.setEnabled(action == "navigate")
        for field, visible in (
            (self.shortcut, action == "macro"),
            (self.keyboard_preset, action == "shortcut"),
            (self.script_path.parentWidget(), is_script),
            (self.application_path.parentWidget(), action == "application"),
            (self.folder_path.parentWidget(), action == "folder"),
            (self.website_url, action == "website"),
            (self.navigation_target, action == "navigate"),
            (self.settings_empty, action in ("clock", "window_layout")),
        ):
            self.action_form.setRowVisible(field, visible)
        if self.previous_action == "system" or self.action_form.labelForField(self.system_folder):
            self.action_form.setRowVisible(self.system_folder, action == "system")
        self.update_navigation_target()
        if action == "folder" and not self.icon.text().strip():
            if self.color.text().strip().casefold() == "#0078d4":
                self.color.setText(FOLDER_COLOR)
            self.icon.setText(FOLDER_ICON)
            self.automatic_icon = FOLDER_ICON
        if action == "window_layout" and not self.icon.text().strip():
            self.icon.setText(WINDOW_LAYOUT_ICON)
            self.automatic_icon = WINDOW_LAYOUT_ICON
        self.update_preview()

    def select_keyboard_preset(self) -> None:
        shortcut = self.keyboard_preset.currentData()
        if shortcut:
            self.shortcut.setText(shortcut)

    def sync_keyboard_preset(self) -> None:
        value = self.shortcut.text().strip().casefold()
        index = next((i for i in range(1, self.keyboard_preset.count())
                      if self.keyboard_preset.itemData(i).casefold() == value), 0)
        self.keyboard_preset.blockSignals(True)
        self.keyboard_preset.setCurrentIndex(index)
        if self.keyboard_preset.currentText() != self.shortcut.text():
            self.keyboard_preset.setEditText(self.shortcut.text())
        self.keyboard_preset.blockSignals(False)

    def move_name_to_description(self) -> None:
        name = self.name.text().strip()
        if name:
            description = self.description.text().strip()
            self.description.setText(f"{name} — {description}" if description else name)
            self.name.clear()

    def update_preview_icon(self) -> None:
        self.pending_application_icon = None
        self.pending_website_icon = None
        self.website_fetch_id += 1
        self.website_fetching = False
        self.accept_when_website_ready = False
        reference = self.icon.text().strip()
        self.preview_icon, self.icon_error = load_icon(reference, self.icon_base) if reference else (QIcon(), "")
        self.update_preview()

    def update_preview(self) -> None:
        is_clock = self.action_type.currentData() == "clock"
        reference, label = button_icon_reference(self.value())
        pending = ((self.action_type.currentData() == "application" and self.pending_application_icon is not None)
                   or (self.action_type.currentData() == "website" and self.pending_website_icon is not None))
        if reference in LABELLED_ICONS and not pending:
            self.preview_icon, self.icon_error = load_icon(reference, self.icon_base, label)
        show_icon = bool(reference) or pending
        self.tile_preview.setText("12:34" if is_clock else "" if show_icon else self.name.text())
        self.tile_preview.setIcon(QIcon() if is_clock or not show_icon else self.preview_icon)
        self.tile_preview.setIconSize(FOLDER_PREVIEW_ICON_SIZE if reference in LABELLED_ICONS and not pending
                                      else PREVIEW_ICON_SIZE)
        color_text = self.color.text().strip()
        color = QColor(color_text)
        valid_color = len(color_text) == 7 and color_text.startswith("#") and color.isValid()
        if valid_color:
            background = "transparent" if show_icon and not self.preview_icon.isNull() else color.name()
            self.tile_preview.setStyleSheet(
                f"QPushButton:disabled {{ background-color: {background}; color: white; border: 0; }}"
            )
        else:
            self.tile_preview.setStyleSheet("")
        warnings = []
        if not valid_color:
            warnings.append("Enter a color as #RRGGBB.")
        if self.icon_error:
            warnings.append(f"Icon: {self.icon_error}")
        self.preview_warning.setText("\n".join(warnings))
        self.preview_warning.setVisible(bool(warnings))

    def browse_icon(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, translate(self, "Choose PNG icon"), str(ICON_LIBRARY), translate(self, "PNG (*.png)"))
        if filename:
            path = Path(filename)
            reference = f"dreampad:{path.stem}"
            if path.parent.resolve() == ICON_LIBRARY.resolve() and reference in LABELLED_ICONS:
                self.icon.setText(reference)
            else:
                self.icon.setText(filename)
            self.automatic_icon = ""

    def browse_script(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, translate(self, "Choose script"), self.script_path.text(), translate(self, "Scripts (*.py *.ps1 *.cmd *.bat *.ahk)")
        )
        if filename:
            self.script_path.setText(filename)

    def browse_application(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(
            self, translate(self, "Choose application"), self.application_path.text(), translate(self, "Applications and shortcuts (*.exe *.lnk)")
        )
        if filename:
            if not self.icon.text().strip():
                self.try_prepare_application_icon(filename)
            self.application_path.setText(filename)

    def try_prepare_application_icon(self, filename: str) -> None:
        try:
            self.prepare_application_icon(filename)
        except (OSError, ValueError) as exc:
            self.application_icon_source = filename.strip()
            self.pending_application_icon = None
            self.update_preview()
            QMessageBox.warning(self, translate(self, "Application icon"), translate(self, f"{exc}\nUsing the default DreamApp icon."))

    def prepare_application_icon(self, filename: str) -> None:
        path = application_icon_source(filename, self.icon_base)
        if not has_application_icon(path):
            raise ValueError("The application has no embedded icon.")
        icon = QFileIconProvider().icon(QFileInfo(str(path)))
        image = icon.pixmap(QSize(256, 256)).toImage()
        if icon.isNull() or image.isNull():
            raise ValueError("Windows could not extract an icon from this file.")
        self.pending_application_icon = image
        self.application_icon_source = filename.strip()
        self.preview_icon = QIcon(QPixmap.fromImage(image))
        self.icon_error = ""
        self.move_name_to_description()
        self.update_preview()

    def browse_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, translate(self, "Choose folder"), self.folder_path.text())
        if path:
            self.folder_path.setText(path)

    def website_url_changed(self) -> None:
        self.website_fetch_id += 1
        self.website_fetching = False
        self.accept_when_website_ready = False
        self.pending_website_icon = None

    def prepare_website_icon(self) -> None:
        if (self.action_type.currentData() != "website"
                or self.icon.text().strip()):
            return
        url = self.website_url.text().strip()
        if url == self.website_icon_source or (self.website_fetching and url == self.website_fetch_url):
            return
        try:
            validate_url(url)
        except ValueError:
            return
        self.website_fetch_id += 1
        self.website_fetch_url = url
        self.website_fetching = True
        self.preview_warning.setText("Downloading website icon...")
        self.preview_warning.setVisible(True)
        QThreadPool.globalInstance().start(IconFetch(self.website_fetch_id, url, self.website_signals))

    def website_icon_fetched(self, request_id: int, image: object, error: str) -> None:
        if request_id != self.website_fetch_id:
            return
        self.website_fetching = False
        if self.action_type.currentData() != "website":
            return
        self.website_icon_source = self.website_fetch_url
        if error or not isinstance(image, QImage) or image.isNull():
            self.update_preview()
            QMessageBox.warning(self, translate(self, "Website icon"), translate(self, error or "The website icon could not be decoded."))
        else:
            self.pending_website_icon = image
            self.preview_icon = QIcon(QPixmap.fromImage(image))
            self.icon_error = ""
            self.move_name_to_description()
            self.update_preview()
        if self.accept_when_website_ready:
            self.accept_when_website_ready = False
            self.accept()

    def value(self) -> Button:
        return Button(
            self.button_id, self.name.text().strip(), self.description.text(),
            self.color.text().strip(), self.icon.text().strip(),
            self.system_folder.currentData() if self.action_type.currentData() == "system" else self.shortcut.text().strip(),
            self.action_type.currentData(), self.script_path.text().strip(), self.application_path.text().strip(),
            self.folder_path.text().strip(), self.website_url.text().strip(),
            self.target_profile.currentData(), self.target_page.currentData(),
        )

    def accept(self) -> None:
        if self.save_allowed is not None and not self.save_allowed():
            QMessageBox.warning(
                self, translate(self, "Profile error"),
                translate(self, "Connect DreamPad before saving page changes."),
            )
            return
        try:
            if self.action_type.currentData() == "website":
                validate_url(self.website_url.text())
                self.prepare_website_icon()
                if self.website_fetching:
                    self.accept_when_website_ready = True
                    return
            if (self.action_type.currentData() == "application"
                    and self.application_path.text().strip() != self.application_icon_source
                    and not self.icon.text().strip()):
                self.try_prepare_application_icon(self.application_path.text().strip())
            icon_path = None
            button = self.value()
            pending_icon = (self.pending_application_icon if button.action_type == "application"
                            else self.pending_website_icon if button.action_type == "website" else None)
            if pending_icon is not None:
                icon_path = self.icon_base / "icons" / f"{uuid4().hex}.png"
                button = replace(button, icon=str(icon_path))
            validate_button(button)
            if (not self.name.text().strip()
                    or (button.action_type == "folder" and button.icon == FOLDER_ICON)
                    or (button.action_type == "window_layout" and button.icon == WINDOW_LAYOUT_ICON)) and self.icon_error:
                raise ValueError(f"Icon: {self.icon_error}")
            if icon_path is not None and pending_icon is not None:
                buffer = QBuffer()
                if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
                    raise OSError("Cannot prepare the application icon.")
                if not pending_icon.save(buffer, "PNG"):
                    raise OSError("Cannot encode the application icon as PNG.")
                icon_path.parent.mkdir(parents=True, exist_ok=True)
                created = False
                try:
                    with icon_path.open("xb") as file:
                        created = True
                        file.write(bytes(buffer.data()))
                except OSError:
                    if created:
                        icon_path.unlink(missing_ok=True)
                    raise
                self.icon.setText(str(icon_path))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, translate(self, "Button error"), translate(self, str(exc)))
            return
        super().accept()


class MoveButtonDialog(QDialog):
    def __init__(
        self, profile: Profile, current_page: int, parent: QWidget, title: str = "Move button",
        *, profiles: list[Profile] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._initial_profile = profile
        self.profiles = profiles if profiles is not None else [profile]
        self.profile_selector: QComboBox | None = None
        self.page = QComboBox()
        form = QFormLayout()
        if profiles is not None:
            self.profile_selector = QComboBox()
            for candidate in profiles:
                if candidate.enabled:
                    self.profile_selector.addItem(candidate.name, candidate.id)
            self.profile_selector.setCurrentIndex(
                max(0, self.profile_selector.findData(profile.id))
            )
            self.profile_selector.currentIndexChanged.connect(self.populate_pages)
            form.addRow("Profile", self.profile_selector)
        self.populate_pages(current_page)
        form.addRow("Page", self.page)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(controls)

    def destination(self) -> int:
        return self.page.currentIndex()

    def destination_target(self) -> tuple[str, str]:
        if self.profile_selector is None:
            raise ValueError("A destination profile was not selected.")
        profile_id = self.profile_selector.currentData()
        page_id = self.page.currentData()
        if not isinstance(profile_id, str) or not isinstance(page_id, str):
            raise ValueError("Select a destination profile and page.")
        return profile_id, page_id

    def populate_pages(self, preferred: int | str = 0) -> None:
        selected_page_id = preferred if isinstance(preferred, str) else ""
        selected_index = preferred if isinstance(preferred, int) else 0
        profile_id = self.profile_selector.currentData() if self.profile_selector else None
        profile = next(
            (candidate for candidate in self.profiles if candidate.id == profile_id),
            self._initial_profile,
        )
        self.page.blockSignals(True)
        self.page.clear()
        for index, page in enumerate(profile.pages):
            self.page.addItem(f"{index + 1}: {page.name}", page.id)
        index = self.page.findData(selected_page_id) if selected_page_id else selected_index
        self.page.setCurrentIndex(max(0, min(index, self.page.count() - 1)))
        self.page.blockSignals(False)


class SerialPortDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("Connect USB")
        self.detected_ports = QComboBox()
        self.detected_ports.currentIndexChanged.connect(self.on_port_selected)
        self.port_name = QLineEdit()
        self.port_name.setPlaceholderText("For example, COM3")
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.refresh_ports)
        detected = QHBoxLayout()
        detected.addWidget(self.detected_ports)
        detected.addWidget(refresh)
        form = QFormLayout()
        form.addRow("Detected ports", detected)
        form.addRow("Serial port", self.port_name)
        controls = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        controls.button(QDialogButtonBox.StandardButton.Ok).setText("Connect")
        controls.accepted.connect(self.accept)
        controls.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(controls)
        self.refresh_ports()

    def refresh_ports(self) -> None:
        ports = QSerialPortInfo.availablePorts()
        self.detected_ports.blockSignals(True)
        self.detected_ports.clear()
        self.detected_ports.addItem(translate(self, "Select a port" if ports else "No serial ports detected"), "")
        for port in ports:
            name, description = port.portName(), port.description().strip()
            label = f"{name} — {description}" if description else name
            self.detected_ports.addItem(label, name)
        self.detected_ports.blockSignals(False)

    def on_port_selected(self, index: int) -> None:
        name = self.detected_ports.itemData(index)
        if isinstance(name, str) and name:
            self.port_name.setText(name)

    def selected_port(self) -> str:
        return self.port_name.text().strip()

    def accept(self) -> None:
        if not self.selected_port():
            QMessageBox.warning(self, translate(self, "Connect USB"), translate(self, "Select or enter a serial port."))
            return
        super().accept()


class PageListView(QListView):
    mime_type = "application/x-dreampad-page"

    def __init__(self, editor: MainWindow) -> None:
        super().__init__(editor)
        self.editor = editor
        self.drag_source: int | None = None
        self.drop_position: int | None = None
        self.consume_release = False
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setDragDropMode(QListView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.viewport():
            if event.type() == QEvent.Type.MouseButtonPress:
                self.consume_release = False
            elif event.type() == QEvent.Type.MouseButtonRelease and self.consume_release:
                self.consume_release = False
                return True
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        index = self.indexAt(event.position().toPoint())
        self.drag_source = index.row() if event.button() == Qt.MouseButton.LeftButton and index.isValid() else None
        super().mousePressEvent(event)

    def startDrag(self, supported_actions: Qt.DropAction) -> None:
        source = self.drag_source
        row = self.editor.list.currentRow()
        if source is None or not 0 <= row < len(self.editor.profiles):
            return
        profile = self.editor.profiles[row]
        if not 0 <= source < len(profile.pages):
            return
        snapshot = (profile.id, tuple(page.id for page in profile.pages), profile.selected_page_index)
        self.drop_position = None
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.mime_type, b"")
        drag.setMimeData(mime)
        try:
            action = drag.exec(Qt.DropAction.MoveAction)
            destination = self.drop_position
        finally:
            self.drag_source = None
            self.drop_position = None
            self.consume_release = True
            self.editor.page_selector.hidePopup()
            self.viewport().update()
        row = self.editor.list.currentRow()
        if action != Qt.DropAction.MoveAction or destination is None or not 0 <= row < len(self.editor.profiles):
            return
        profile = self.editor.profiles[row]
        if snapshot != (profile.id, tuple(page.id for page in profile.pages), profile.selected_page_index):
            return
        self.editor.reorder_page(source, destination - (destination > source))

    def insertion_at(self, position: QPoint) -> int:
        index = self.indexAt(position)
        if not index.isValid():
            return self.model().rowCount()
        rect = self.visualRect(index)
        return index.row() + (position.y() > rect.center().y())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.source() is self and event.mimeData().hasFormat(self.mime_type):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.source() is self and event.mimeData().hasFormat(self.mime_type):
            super().dragMoveEvent(event)
            self.drop_position = self.insertion_at(event.position().toPoint())
            self.viewport().update()
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self.drop_position = None
        self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is self and event.mimeData().hasFormat(self.mime_type):
            self.drop_position = self.insertion_at(event.position().toPoint())
            event.acceptProposedAction()
        else:
            self.drop_position = None
            event.ignore()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        count = self.model().rowCount()
        if self.drop_position is None or not count:
            return
        index = self.model().index(min(self.drop_position, count - 1), 0)
        rect = self.visualRect(index)
        y = rect.bottom() if self.drop_position == count else rect.top()
        painter = QPainter(self.viewport())
        painter.setPen(self.palette().color(QPalette.ColorRole.Highlight))
        painter.drawLine(rect.left(), y, rect.right(), y)


class ActionList(QListWidget):
    mime_type = "application/x-dreampad-action"

    def __init__(self, editor: MainWindow, *, allow_health_page: bool = False) -> None:
        super().__init__(editor)
        self.editor = editor
        self.allow_health_page = allow_health_page
        self.setIconSize(QSize(32, 32))
        self.setDragEnabled(True)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def startDrag(self, supported_actions: Qt.DropAction) -> None:
        item = self.currentItem()
        if item is None or not self.editor.begin_action_drag(
            item.data(Qt.ItemDataRole.UserRole), allow_health_page=self.allow_health_page,
        ):
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.mime_type, b"")
        drag.setMimeData(mime)
        try:
            drag.exec(Qt.DropAction.CopyAction)
        finally:
            self.editor.dragged_action = None


class FooterActionSlot(QPushButton):
    mime_type = "application/x-dreampad-footer-slot"

    def __init__(self, index: int, editor: MainWindow) -> None:
        super().__init__(editor)
        self.index = index
        self.editor = editor
        self.drag_start: QPoint | None = None
        self.setAcceptDrops(True)
        self.setMinimumHeight(66)
        self.setIconSize(QSize(30, 30))
        self.setToolTip(translate(self, "Drag an action here, or drag to move this button."))
        self.clicked.connect(lambda: self.editor.edit_footer_button(self.index))
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda position: self.editor.show_footer_context_menu(self.index, position)
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.drag_start = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (self.drag_start is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self.drag_start).manhattanLength()
                >= QApplication.startDragDistance()):
            self.drag_start = None
            if self.editor.begin_footer_drag(self.index):
                self.setDown(False)
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(self.mime_type, b"")
                drag.setMimeData(mime)
                drag.setPixmap(self.grab())
                try:
                    drag.exec(Qt.DropAction.MoveAction)
                finally:
                    self.editor.dragged_footer_slot = None
                return
        super().mouseMoveEvent(event)

    def _can_accept(self, event: QDragEnterEvent | QDragMoveEvent) -> bool:
        mime = event.mimeData()
        return (
            mime.hasFormat(ActionList.mime_type)
            and self.editor.can_drop_footer_action(event.source(), self.index)
        ) or (
            mime.hasFormat(self.mime_type)
            and self.editor.can_drop_footer_slot(event.source(), self.index)
        )

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._can_accept(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if self._can_accept(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if (event.mimeData().hasFormat(ActionList.mime_type)
                and self.editor.can_drop_footer_action(event.source(), self.index)):
            snapshot = self.editor.dragged_action
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.editor.apply_action_to_footer(snapshot, self.index))
        elif (event.mimeData().hasFormat(self.mime_type)
              and self.editor.can_drop_footer_slot(event.source(), self.index)):
            source = event.source()
            event.acceptProposedAction()
            if isinstance(source, FooterActionSlot):
                self.editor.move_footer_button(source.index, self.index)
        else:
            event.ignore()


class GridTile(QPushButton):
    mime_type = "application/x-dreampad-tile"

    def __init__(self, index: int, editor: MainWindow) -> None:
        super().__init__(editor)
        self.setProperty("userText", True)
        self.index = index
        self.editor = editor
        self.drag_start: QPoint | None = None
        self.setAcceptDrops(True)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.drag_start = event.position().toPoint() if event.button() == Qt.MouseButton.LeftButton else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (self.drag_start is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self.drag_start).manhattanLength() >= QApplication.startDragDistance()):
            self.drag_start = None
            if self.editor.begin_tile_drag(self.index):
                self.setDown(False)
                drag = QDrag(self)
                mime = QMimeData()
                mime.setData(self.mime_type, b"")
                drag.setMimeData(mime)
                drag.setPixmap(self.grab())
                try:
                    drag.exec(Qt.DropAction.MoveAction)
                finally:
                    self.editor.end_tile_drag()
                return
        super().mouseMoveEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if ((event.mimeData().hasFormat(self.mime_type) and self.editor.can_drop_tile(event.source(), self.index))
                or (event.mimeData().hasFormat(ActionList.mime_type)
                    and self.editor.can_drop_action(event.source(), self.index))):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if ((event.mimeData().hasFormat(self.mime_type) and self.editor.can_drop_tile(event.source(), self.index))
                or (event.mimeData().hasFormat(ActionList.mime_type)
                    and self.editor.can_drop_action(event.source(), self.index))):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if (event.mimeData().hasFormat(ActionList.mime_type)
                and self.editor.can_drop_action(event.source(), self.index)):
            snapshot = self.editor.dragged_action
            event.acceptProposedAction()
            QTimer.singleShot(0, lambda: self.editor.apply_action_to_tile(snapshot, self.index))
        elif (event.mimeData().hasFormat(self.mime_type) and self.editor.can_drop_tile(event.source(), self.index)
                and self.editor.drop_tile(self.index)):
            event.acceptProposedAction()
        else:
            event.ignore()


class ExpandableExtensionDelegate(QStyledItemDelegate):
    def __init__(self, owner: ExpandableExtensionList) -> None:
        super().__init__(owner)
        self.owner = owner

    def initStyleOption(self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex) -> None:
        super().initStyleOption(option, index)
        if self.owner.itemFromIndex(index) is self.owner.expanded_item:
            option.text = ""
            option.icon = QIcon()


class ExpandableExtensionList(QListWidget):
    def __init__(self) -> None:
        super().__init__()
        self.details: QWidget | None = None
        self.expanded_item: QListWidgetItem | None = None
        self.setItemDelegate(ExpandableExtensionDelegate(self))
        self.currentRowChanged.connect(self._select_row)
        self.itemClicked.connect(self._click_item)

    def set_details(self, details: QWidget) -> None:
        self.details = details
        details.hide()

    def collapse_details(self) -> None:
        if self.expanded_item is None or self.details is None:
            return
        item = self.expanded_item
        self.expanded_item = None
        self.details.hide()
        self.details.setParent(None)
        self.removeItemWidget(item)
        item.setSizeHint(QSize())

    def clear(self) -> None:
        self.collapse_details()
        super().clear()

    def _select_row(self, row: int) -> None:
        self.collapse_details()
        item = self.item(row) if row >= 0 else None
        if item is not None:
            self.expand_details(item)

    def _click_item(self, item: QListWidgetItem) -> None:
        if self.expanded_item is None:
            self.expand_details(item)

    def expand_details(self, item: QListWidgetItem) -> None:
        if self.details is None or self.expanded_item is item:
            return
        self.collapse_details()
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(8, 4, 8, 4)
        header = QPushButton(item.text())
        header.setIcon(item.icon())
        header.setStyleSheet("text-align: left; padding: 3px; border: 0; background: transparent;")
        header.clicked.connect(self.collapse_details)
        layout.addWidget(header)
        layout.addWidget(self.details)
        self.expanded_item = item
        self.setItemWidget(item, row)
        self.details.show()
        self.refresh_expanded_size()

    def refresh_expanded_size(self) -> None:
        if self.expanded_item is None:
            return
        row = self.itemWidget(self.expanded_item)
        if row is None:
            return
        scrollbar = self.verticalScrollBar()
        reserve = 0 if scrollbar.isVisible() else scrollbar.sizeHint().width()
        width = max(1, row.width() - reserve)
        layout = row.layout()
        padding = max(0, self.visualItemRect(self.expanded_item).height() - row.height())
        height = max(row.sizeHint().height(), layout.heightForWidth(width) if layout else 0) + padding
        self.expanded_item.setSizeHint(QSize(0, height))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.refresh_expanded_size()
        QTimer.singleShot(0, self.refresh_expanded_size)


class MainWindow(QMainWindow):
    def __init__(
        self, path: Path, *, device_probe_factory: Callable[[QObject], DeviceProbe] | None = None,
    ) -> None:
        super().__init__()
        self.path = path
        self.profiles = load(path)
        self.theme_path = path.with_name("settings.ini")
        self.theme = load_theme(self.theme_path)
        self.page_display = load_page_display(self.theme_path)
        self.adaptive_cache_enabled = load_adaptive_cache_enabled(self.theme_path)
        self.header_clock_size = load_header_clock_size(self.theme_path)
        self.home_target = load_home_target(self.theme_path)
        self.footer_navigation = load_footer_navigation(self.theme_path)
        self.language = localization.load_language(self.theme_path)
        self.display_language = localization.system_language() if self.language == "system" else self.language
        self.qt_translator = None
        if self.display_language == "pl":
            self.qt_translator = localization.load_qt_translator(self)
            if not QApplication.installTranslator(self.qt_translator):
                raise OSError("Cannot install Qt Polish translations.")
        self.remembered_usb = load_usb_identity(self.theme_path)
        self.manual_usb_port: str | None = None
        self.auto_usb_paused = False
        icon_path = Path(__file__).parent / "assets" / "dreampad-small.ico"
        icon = QIcon(str(icon_path))
        if icon.isNull() or icon.pixmap(32, 32).isNull():
            raise ValueError(f"Cannot load application icon: {icon_path}")
        self.setWindowIcon(icon)
        self.setWindowTitle("DreamApp — Profile Manager")
        self.resize(1180, 780)
        self.list = QListWidget()
        self._editor_profile_id: str | None = None
        self._refreshing_profiles = False
        self._editor_preview_background = False
        self._editor_preview_dirty = False
        self.name = QLineEdit()
        self.executables = QLineEdit()
        self.profile_enabled = QCheckBox("Profile enabled")
        self.profile_enabled.toggled.connect(self.on_profile_enabled_changed)
        self.profile_auto_switch = QCheckBox("Automatically switch to this profile")
        self.profile_auto_switch.toggled.connect(self.on_profile_auto_switch_changed)
        self.buttons = QListWidget(self)
        self.buttons.hide()
        self.profile_selector = QComboBox()
        self.page_selector = QComboBox()
        page_list = PageListView(self)
        self.page_selector.setView(page_list)
        page_list.viewport().installEventFilter(page_list)
        self.page_selector.setToolTip("Drag pages to reorder them.")
        self.theme_selector = QComboBox()
        for label, value in (("System", "system"), ("Light", "light"), ("Dark", "dark")):
            self.theme_selector.addItem(label, value)
        self.theme_selector.setCurrentIndex(self.theme_selector.findData(self.theme))
        self.theme_selector.currentIndexChanged.connect(self.on_theme_changed)
        self.language_selector = QComboBox()
        for label, value in (("System", "system"), ("English", "en"), ("Polski", "pl")):
            self.language_selector.addItem(label, value)
        self.language_selector.setCurrentIndex(self.language_selector.findData(self.language))
        self.language_selector.currentIndexChanged.connect(self.on_language_changed)
        self.home_target_selector = QComboBox()
        self.home_target_selector.currentIndexChanged.connect(self.on_home_target_changed)
        self.page_display_selector = QComboBox()
        for label, value in (("Name and number", "both"), ("Name only", "name"), ("Number only", "number")):
            self.page_display_selector.addItem(label, value)
        self.page_display_selector.setCurrentIndex(self.page_display_selector.findData(self.page_display))
        self.page_display_selector.currentIndexChanged.connect(self.on_page_display_changed)
        self.header_clock_size_selector = QComboBox()
        for value in ("50", "75", "100"):
            self.header_clock_size_selector.addItem(f"{value}%", value)
        self.header_clock_size_selector.setCurrentIndex(
            self.header_clock_size_selector.findData(self.header_clock_size)
        )
        self.header_clock_size_selector.currentIndexChanged.connect(self.on_header_clock_size_changed)
        self.adaptive_cache_checkbox = QCheckBox("Enable adaptive page cache")
        self.adaptive_cache_checkbox.setChecked(self.adaptive_cache_enabled)
        self.adaptive_cache_runtime = None
        self.adaptive_cache_checkbox.toggled.connect(self.on_adaptive_cache_toggled)
        self.tray_icon: QSystemTrayIcon | None = None
        self._quit_requested = False
        self.hide_to_tray_button = QPushButton("Hide to tray")
        self.hide_to_tray_button.clicked.connect(self.hide_to_tray)
        self.status = LocalizedLabel("Device: not connected")
        self.metrics = LocalizedLabel("Telemetry: unavailable")
        self.device_info = LocalizedLabel("Device info: unavailable")
        self.firmware_timing_lines: deque[str] = deque()
        self.firmware_timing_dropped = 0
        self.navigation_dump = NavigationDumpCapture()
        self.firmware_dump_transfer = "unverified"
        self.firmware_timing_status = LocalizedLabel("Firmware timing messages captured: 0")
        self.request_firmware_timing_button = QPushButton("Request firmware timing data")
        self.request_firmware_timing_button.setEnabled(False)
        self.request_firmware_timing_button.clicked.connect(self.request_firmware_timing_dump)
        self.save_firmware_timing_button = QPushButton("Save firmware timing log...")
        self.save_firmware_timing_button.setEnabled(False)
        self.save_firmware_timing_button.clicked.connect(self.save_firmware_timing_log)
        self.show_routes_button = QPushButton("Show DreamPad routes")
        self.show_routes_button.setEnabled(False)
        self.show_routes_button.clicked.connect(self.show_device_routes)
        self.page_transfer_status = LocalizedLabel("Profile page display: not sent")
        self.button_event_status = LocalizedLabel("Device button: no press received")
        self.enable_actions = QCheckBox("Enable device actions")
        self.enable_actions.setChecked(load_actions_enabled(self.theme_path))
        self.enable_actions.setEnabled(False)
        self.enable_actions.toggled.connect(self.on_actions_toggled)
        self.script_process: subprocess.Popen[bytes] | None = None
        self.script_timer = QTimer(self)
        self.script_timer.setInterval(500)
        self.script_timer.timeout.connect(self.poll_script)
        self.device_probe = device_probe_factory(self) if device_probe_factory is not None else DeviceProbe(self)
        self.bitmap_bootstrap = None
        self.local_cache_navigation = None
        self.device_probe.set_theme(resolved_theme(self.theme))
        self.device_probe.set_page_display(self.page_display)
        self.device_probe.set_header_clock_size(self.header_clock_size)
        self.device_probe.icon_base = self.path.parent
        self.device_probe.status_changed.connect(self.report_device_status)
        self.device_probe.connection_established.connect(self.on_usb_connected)
        self.device_probe.metrics_changed.connect(self.update_metrics)
        self.device_probe.metrics_error.connect(self.metrics.setText)
        self.device_probe.info_changed.connect(self.update_device_info)
        self.device_probe.firmware_timing_line.connect(self.record_firmware_timing_line)
        self.device_probe.firmware_dump_status.connect(self.report_firmware_dump_status)
        self.device_probe.info_error.connect(self.device_info.setText)
        self.device_probe.display_brightness_changed.connect(self.on_display_brightness_changed)
        self.device_probe.display_brightness_error.connect(self.status.setText)
        self.device_probe.page_display_error.connect(self.status.setText)
        self.device_probe.page_display_error.connect(self.notify_hidden_error)
        self.device_probe.header_clock_size_error.connect(self.status.setText)
        self.device_probe.header_clock_size_error.connect(self.notify_hidden_error)
        self.device_probe.capabilities_changed.connect(self.update_page_send_enabled)
        self.device_probe.page_sent.connect(self.on_page_sent)
        self.device_probe.page_send_error.connect(self.on_page_send_error)
        self.device_probe.page_send_error.connect(self.notify_hidden_error)
        self.device_probe.metrics_error.connect(self.notify_hidden_error)
        self.device_probe.info_error.connect(self.notify_hidden_error)
        self.device_probe.page_requested.connect(self.on_device_page_requested)
        self.device_probe.footer_requested.connect(self.on_footer_navigation_requested)
        from .revisioned_prefetch_probe import RevisionedPrefetchProbe

        if isinstance(self.device_probe, RevisionedPrefetchProbe):
            self.device_probe.bind_footer_configuration(lambda: self.footer_navigation)
            self.device_probe.committed_footer_requested.connect(self.on_footer_navigation_requested)
            self.device_probe.footer_revision_rejected.connect(self.status.setText)
        self.device_probe.page_list_requested.connect(self.on_page_list_requested)
        self.device_probe.page_selected.connect(self.on_device_page_selected)
        self.device_probe.page_menu_closed.connect(self.on_device_page_menu_closed)
        self.device_probe.profile_list_requested.connect(self.on_profile_list_requested)
        self.device_probe.profile_requested.connect(self.on_device_profile_requested)
        self.device_probe.home_requested.connect(self.on_device_home_requested)
        self.device_probe.tile_pressed.connect(self.on_device_tile_pressed)
        self.device_probe.tile_long_pressed.connect(self.on_device_tile_long_pressed)
        self.device_probe.volume_requested.connect(self.on_device_volume_requested)
        self.device_probe.volume_mute_requested.connect(self.on_device_mute_requested)
        self.device_probe.volume_sync_requested.connect(self.sync_device_volume)
        self.foreground = LocalizedLabel("Foreground: waiting")
        self.auto_send_profile = QCheckBox("Automatically show the matched profile's selected page")
        self.auto_send_profile.setChecked(True)
        self.auto_send_profile.setToolTip(
            "When connected to compatible firmware, send the last selected page for recognized foreground "
            "applications, or Home when none matches. Labels, colors and icon-only PNGs are transferred."
        )
        self.foreground_profile: Profile | None = None
        self._foreground_page_key: DisplayPageKey | None = None
        self._auto_pending_page_key: DisplayPageKey | None = None
        self._auto_failed_page_key: DisplayPageKey | None = None
        self._pending_display_page: tuple[str, DisplayPageKey, int] | None = None
        self._displayed_page: tuple[str, DisplayPageKey, int] | None = None
        self._pending_default_icon_fallback = False
        self._navigation_override: tuple[str, str | None] | None = None
        self.layout_path = self.path.parent / "window_layouts.json"
        self._layout_busy: tuple[str, str] | None = None
        self._layout_confirmation: tuple[str, str, str] | None = None
        self._layout_errors: dict[tuple[str, str], str] = {}
        self._layout_confirm_timer = QTimer(self)
        self._layout_confirm_timer.setSingleShot(True)
        self._layout_confirm_timer.timeout.connect(self.cancel_layout_confirmation)
        self._layout_signals = LayoutSignals()
        self._layout_signals.finished.connect(self.on_layout_finished)
        self._system_key_signals = SystemKeySignals()
        self._system_key_signals.finished.connect(self.on_system_key_finished)
        self._system_key_busy = False
        self.integration_path = self.path.parent / "integration_states.json"
        self._integration_session_states: dict[tuple[str, str], tuple[str, dict, str, str, str]] = {}
        self._integration_jobs: dict[tuple[str, str], IntegrationJob] = {}
        self._integration_errors: dict[tuple[str, str], str] = {}
        self._integration_icon_dirty: set[tuple[str, str]] = set()
        self._icon_theme_refresh_pending = False
        self._manual_failed_page_key: DisplayPageKey | None = None
        self._profile_menu_snapshot: tuple[str, str, tuple[tuple[str, str], ...], int, int] | None = None
        self._profile_menu_hint: tuple[str, tuple[tuple[str, str], ...], str, bool] | None = None
        self._profile_list_deferred: tuple[str, int] | None = None
        self._page_menu_snapshot: tuple[str, str, str, tuple[tuple[str, str], ...], int, int] | None = None
        self._page_list_deferred: tuple[str, int] | None = None
        self._page_menu_hint: tuple[str, str, tuple[tuple[str, str], ...], str, bool] | None = None
        self.auto_send_profile.toggled.connect(self.on_auto_send_toggled)
        self.health_sampler = ComputerHealth(self)
        self.health_sampler.sampled.connect(self.send_health_sample)
        self.health_sampler.error.connect(self.page_transfer_status.setText)
        self.health_options: dict[str, QCheckBox] = {}
        self.health_options_card = QFrame()
        health_options_layout = QVBoxLayout(self.health_options_card)
        computer_options_layout = QHBoxLayout()
        computer_options_layout.addWidget(QLabel("Computer health:"))
        health_options_layout.addLayout(computer_options_layout)
        health_settings = QSettings(str(self.theme_path), QSettings.Format.IniFormat)
        for key, label in (("cpu", "CPU"), ("ram", "RAM"), ("disk", "Disks"),
                           ("gpu", "NVIDIA GPU memory"), ("network", "Network")):
            checkbox = QCheckBox(label)
            stored = health_settings.value(f"health/{key}", True)
            if isinstance(stored, bool):
                checkbox.setChecked(stored)
            elif isinstance(stored, str) and stored in ("true", "false"):
                checkbox.setChecked(stored == "true")
            else:
                raise ValueError(f"Unsupported computer health setting: {key}.")
            checkbox.toggled.connect(self.on_health_options_changed)
            self.health_options[key] = checkbox
            computer_options_layout.addWidget(checkbox)
        computer_options_layout.addStretch()
        self.device_health_options: dict[str, QCheckBox] = {}
        device_options_layout = QHBoxLayout()
        device_options_layout.addWidget(QLabel("Device health:"))
        health_options_layout.addLayout(device_options_layout)
        for key, label in (("cpu", "ESP CPU"), ("memory", "ESP RAM / PSRAM"), ("sd", "SD card")):
            checkbox = QCheckBox(label)
            stored = health_settings.value(f"device_health/{key}", True)
            if isinstance(stored, bool):
                checkbox.setChecked(stored)
            elif isinstance(stored, str) and stored in ("true", "false"):
                checkbox.setChecked(stored == "true")
            else:
                raise ValueError(f"Unsupported device health setting: {key}.")
            checkbox.toggled.connect(self.on_health_options_changed)
            self.device_health_options[key] = checkbox
            device_options_layout.addWidget(checkbox)
        if health_settings.status() != QSettings.Status.NoError:
            raise OSError(f"Cannot read computer health settings {self.theme_path}: {health_settings.status().name}")
        device_options_layout.addStretch()

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Executables (comma separated)", self.executables)
        form.addRow("", self.profile_enabled)
        form.addRow("", self.profile_auto_switch)
        controls = QHBoxLayout()
        profile_menu_button = QPushButton("More...")
        profile_menu = QMenu(profile_menu_button)
        self.profile_menu = profile_menu
        self.profile_edit_buttons: list[QPushButton] = []
        profile_menu_button.setMenu(profile_menu)
        for title, callback in (
            ("Add", self.add_profile), ("Duplicate", self.duplicate_profile), ("Save", self.save_profile),
            ("Delete", self.delete_profile), ("Import", self.import_profiles),
            ("Export", self.export_profiles),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            if title != "Export":
                self.profile_edit_buttons.append(button)
            if title == "Save":
                button.setProperty("role", "primary")
            if title in ("Add", "Save"):
                controls.addWidget(button)
            else:
                button.setParent(profile_menu_button)
                button.hide()
                profile_menu.addAction(title, button.click)
        controls.addWidget(profile_menu_button)
        page_controls = QHBoxLayout()
        page_controls.addWidget(QLabel("Profile"))
        page_controls.addWidget(self.profile_selector)
        page_controls.addWidget(QLabel("Page"))
        page_controls.addWidget(self.page_selector)
        page_menu_button = QPushButton("Page options...")
        self.page_menu_button = page_menu_button
        page_menu = QMenu(page_menu_button)
        page_menu_button.setMenu(page_menu)
        page_actions = []
        for title, callback in (
            ("Add page", self.add_page), ("Rename page", self.rename_page), ("Delete page", self.delete_page),
        ):
            button = QPushButton(title, page_menu_button)
            button.clicked.connect(callback)
            button.hide()
            page_actions.append((page_menu.addAction(title, button.click), button))
            if title == "Delete page":
                self.delete_page_button = button
            elif title == "Rename page":
                self.rename_page_button = button
        for label, direction in (("Page up", -1), ("Page down", 1)):
            button = QPushButton(label, page_menu_button)
            button.clicked.connect(lambda _checked=False, delta=direction: self.move_page(delta))
            button.hide()
            page_actions.append((page_menu.addAction(label, button.click), button))
        page_menu.aboutToShow.connect(
            lambda: [action.setEnabled(button.isEnabled()) for action, button in page_actions]
        )
        page_controls.addWidget(page_menu_button)
        button_controls = QHBoxLayout()
        for title, callback in (
            ("Add template", self.add_template), ("Preview", self.preview_profile),
        ):
            button = QPushButton(title)
            button.clicked.connect(callback)
            if title == "Add template":
                self.add_template_button = button
            button_controls.addWidget(button)
        self.move_to = QPushButton("Move to page")
        self.copy_to = QPushButton("Copy to page")
        self.button_position = LocalizedLabel("No button selected")
        self.move_to.clicked.connect(self.move_button_to)
        self.copy_to.clicked.connect(self.copy_button_to)
        organize_controls = QHBoxLayout()
        organize_controls.addWidget(self.move_to)
        organize_controls.addWidget(self.copy_to)
        organize_controls.addWidget(self.button_position)
        central = QWidget()
        central.setObjectName("canvas")
        layout = QVBoxLayout(central)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(16)
        self.header_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(icon.pixmap(52, 52))
        brand.addWidget(logo)
        heading = QVBoxLayout()
        heading.setSpacing(0)
        title = QLabel("DreamApp")
        title.setObjectName("brandTitle")
        subtitle = QLabel("Your tools, at a touch")
        subtitle.setObjectName("muted")
        heading.addWidget(title)
        heading.addWidget(subtitle)
        brand.addLayout(heading)
        brand.addStretch()
        self.version_label = QLabel(f"v {__version__}")
        self.version_label.setObjectName("muted")
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        brand.addWidget(self.version_label)
        self.header_layout.addLayout(brand, 1)
        layout.addLayout(self.header_layout)

        profiles_card = QFrame()
        profiles_card.setObjectName("card")
        profiles_layout = QVBoxLayout(profiles_card)
        profiles_layout.setContentsMargins(16, 16, 16, 16)
        profiles_layout.setSpacing(12)
        profiles_title = QLabel("Profiles")
        profiles_title.setObjectName("sectionTitle")
        profiles_layout.addWidget(profiles_title)
        self.list.setMinimumWidth(180)
        self.list.setMinimumHeight(180)
        profiles_layout.addWidget(self.list, 1)
        order_controls = QHBoxLayout()
        for label, direction in (("Move up", -1), ("Move down", 1)):
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, delta=direction: self.move_profile(delta))
            order_controls.addWidget(button)
        profiles_layout.addLayout(order_controls)
        profiles_layout.addLayout(controls)
        profiles_layout.addLayout(form)

        workspace_card = QFrame()
        workspace_card.setObjectName("card")
        workspace = QVBoxLayout(workspace_card)
        workspace.setContentsMargins(18, 16, 18, 18)
        workspace.setSpacing(12)
        workspace_header = QHBoxLayout()
        workspace_title = QLabel("Profile editor")
        workspace_title.setObjectName("sectionTitle")
        workspace_header.addWidget(workspace_title)
        workspace_header.addStretch()
        self.send_page_button = QPushButton("Send page to device")
        self.send_page_button.setProperty("role", "primary")
        self.send_page_button.setEnabled(False)
        self.send_page_button.clicked.connect(self.send_selected_page)
        workspace_header.addWidget(self.send_page_button)
        workspace.addLayout(workspace_header)
        workspace.addLayout(page_controls)
        grid_title = QLabel("Device layout — click a tile to configure it")
        grid_title.setObjectName("muted")
        workspace.addWidget(grid_title)
        grid = QGridLayout()
        self.tile_grid = grid
        grid.setSpacing(7)
        self.home_clock_preview = QFrame()
        self.home_clock_preview.setObjectName("card")
        clock_layout = QVBoxLayout(self.home_clock_preview)
        clock_layout.addStretch()
        caption = QLabel("CURRENT TIME")
        caption.setObjectName("muted")
        self.home_clock_value = QLabel()
        self.home_date_value = QLabel()
        font = self.home_clock_value.font()
        font.setPointSize(32)
        font.setBold(True)
        self.home_clock_value.setFont(font)
        for label in (caption, self.home_clock_value, self.home_date_value):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            clock_layout.addWidget(label)
        brightness_preview = QLabel("SCREEN 100%")
        brightness_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        clock_layout.addWidget(brightness_preview)
        clock_layout.addStretch()
        self.update_home_preview()
        self.home_volume_preview = QFrame()
        self.home_volume_preview.setObjectName("card")
        volume_layout = QVBoxLayout(self.home_volume_preview)
        volume_label = QLabel("VOLUME")
        volume_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        volume_layout.addWidget(volume_label)
        value_label = QLabel("50%")
        value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        volume_layout.addWidget(value_label)
        for text in ("+", "-", "MUTE"):
            button = QPushButton(text)
            button.setEnabled(False)
            volume_layout.addWidget(button, 1)
        grid.addWidget(self.home_clock_preview, 0, 0, 5, 3)
        grid.addWidget(self.home_volume_preview, 0, 5, 5, 1)
        self.health_preview = QLabel("Computer health\nUse Preview to see the screen layout.")
        self.health_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(self.health_preview, 0, 0, 5, COLUMNS)
        self.health_preview.hide()
        self.home_clock_preview.hide()
        self.home_volume_preview.hide()
        self.grid_tiles: list[GridTile] = []
        self.dragged_tile: tuple[int, int, int, Profile, str] | None = None
        self.dragged_action: tuple[int, int, Profile, Button] | None = None
        self.dragged_footer_slot: int | None = None
        for index in range(PAGE_SIZE):
            tile = GridTile(index, self)
            tile.setCheckable(True)
            tile.setMinimumHeight(64)
            tile.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
            tile.clicked.connect(lambda _checked=False, slot=index: self.on_grid_clicked(slot))
            tile.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            tile.customContextMenuRequested.connect(lambda pos, slot=index: self.show_tile_context_menu(slot, pos))
            grid.addWidget(tile, index // COLUMNS, index % COLUMNS)
            self.grid_tiles.append(tile)
        grid_and_actions = QHBoxLayout()
        grid_and_actions.addLayout(grid, 1)
        action_panel = QVBoxLayout()
        action_panel.addWidget(QLabel("Actions"))
        self.action_search = QLineEdit()
        self.action_search.setPlaceholderText("Search actions")
        self.action_search.textChanged.connect(self.filter_actions)
        action_panel.addWidget(self.action_search)
        self.action_list = ActionList(self)
        self.action_list.setMinimumWidth(210)
        action_panel.addWidget(self.action_list, 1)
        grid_and_actions.addLayout(action_panel)
        workspace.addLayout(grid_and_actions, 1)
        workspace.addWidget(self.health_options_card)
        workspace.addLayout(button_controls)
        workspace.addLayout(organize_controls)
        device_card = QWidget()
        device_layout = QVBoxLayout(device_card)
        device_layout.setContentsMargins(18, 16, 18, 18)
        device_layout.setSpacing(8)
        device_layout.addWidget(self.foreground)
        device_layout.addWidget(self.auto_send_profile)
        device_layout.addWidget(self.enable_actions)
        brightness_row = QHBoxLayout()
        brightness_row.addWidget(QLabel("Screen brightness (software)"))
        self.display_brightness = QSlider(Qt.Orientation.Horizontal)
        self.display_brightness.setRange(20, 100)
        self.display_brightness.setValue(100)
        self.display_brightness.setAccessibleName("Screen brightness (software)")
        self.display_brightness.setEnabled(False)
        self.display_brightness_value = QLabel("100%")
        self.display_brightness.valueChanged.connect(lambda value: self.display_brightness_value.setText(f"{value}%"))
        self._display_brightness_dirty = False
        self.display_brightness.valueChanged.connect(self.on_display_brightness_edited)
        self.display_brightness_apply = QPushButton("Apply brightness")
        self.display_brightness_apply.setEnabled(False)
        self.display_brightness_apply.clicked.connect(
            lambda: self.device_probe.set_display_brightness(self.display_brightness.value())
        )
        brightness_row.addWidget(self.display_brightness)
        brightness_row.addWidget(self.display_brightness_value)
        brightness_row.addWidget(self.display_brightness_apply)
        device_layout.addLayout(brightness_row)
        brightness_note = QLabel("Software dimming does not reduce backlight power.")
        brightness_note.setObjectName("muted")
        brightness_note.setWordWrap(True)
        device_layout.addWidget(brightness_note)
        usb_warning = QLabel(
            "USB devices are not authenticated. When device actions are enabled, "
            "a connected USB device can run actions on this PC."
        )
        usb_warning.setObjectName("muted")
        usb_warning.setWordWrap(True)
        device_layout.addWidget(usb_warning)
        details_toggle = QPushButton("Device details...")
        details_toggle.setCheckable(True)
        device_layout.addWidget(details_toggle)
        details = QWidget()
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details.setVisible(False)
        details_toggle.toggled.connect(details.setVisible)
        for label in (self.metrics, self.device_info):
            label.setObjectName("muted")
            label.setWordWrap(True)
            details_layout.addWidget(label)
        device_layout.addWidget(details)

        connections_card = QFrame()
        connections_card.setObjectName("card")
        connections_layout = QVBoxLayout(connections_card)
        connections_layout.setContentsMargins(18, 16, 18, 18)
        connections_layout.setSpacing(12)
        connections_title = QLabel("Connections")
        connections_title.setObjectName("sectionTitle")
        connections_layout.addWidget(connections_title)
        connections_description = QLabel("Manage USB connections to your DreamPad device.")
        connections_description.setObjectName("muted")
        connections_description.setWordWrap(True)
        connections_layout.addWidget(connections_description)
        connection_buttons = QHBoxLayout()
        self.connect_usb_button = QPushButton("Connect USB")
        self.connect_usb_button.clicked.connect(self.connect_usb)
        connection_buttons.addWidget(self.connect_usb_button)
        self.disconnect_usb_button = QPushButton("Disconnect USB")
        self.disconnect_usb_button.clicked.connect(self.disconnect_usb)
        connection_buttons.addWidget(self.disconnect_usb_button)
        connection_buttons.addStretch()
        connections_layout.addLayout(connection_buttons)
        self.firmware_timing_status.setObjectName("muted")
        connections_layout.addWidget(self.firmware_timing_status)
        connections_layout.addWidget(self.request_firmware_timing_button)
        connections_layout.addWidget(self.save_firmware_timing_button)
        connections_layout.addWidget(self.show_routes_button)

        settings_card = QFrame()
        settings_card.setObjectName("card")
        settings_layout = QVBoxLayout(settings_card)
        settings_title = QLabel("Settings")
        settings_title.setObjectName("sectionTitle")
        settings_layout.addWidget(settings_title)
        store_settings = QSettings(str(self.theme_path), QSettings.Format.IniFormat)
        store_url = store_settings.value("extensions/catalog_url", "")
        if not isinstance(store_url, str) or store_settings.status() != QSettings.Status.NoError:
            raise ValueError("Cannot read the marketplace address.")
        self.extension_catalog_url = QLineEdit(store_url)
        self.extension_catalog_url.setPlaceholderText("https://example.com/store/catalog.json")
        startup = store_settings.value("window/startup", "window")
        if startup not in ("window", "tray") or store_settings.status() != QSettings.Status.NoError:
            raise ValueError("Cannot read the startup preference.")
        self.start_in_tray = QCheckBox("Start DreamApp in the system tray")
        self.start_in_tray.setChecked(startup == "tray")
        self.start_in_tray.toggled.connect(self.save_startup_preference)

        def add_section(title: str, panel: QWidget, stretch: int = 0) -> QPushButton:
            button = QPushButton(title)
            button.setCheckable(True)
            button.setStyleSheet("text-align: left;")
            button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_ArrowRight))
            button.toggled.connect(panel.setVisible)
            button.toggled.connect(lambda checked: button.setIcon(self.style().standardIcon(
                QStyle.StandardPixmap.SP_ArrowDown if checked else QStyle.StandardPixmap.SP_ArrowRight
            )))
            settings_layout.addWidget(button)
            settings_layout.addWidget(panel, stretch)
            panel.hide()
            return button

        self.general_settings_panel = QWidget()
        appearance_layout = QFormLayout(self.general_settings_panel)
        appearance_layout.addRow("Appearance", self.theme_selector)
        appearance_layout.addRow("Language", self.language_selector)
        appearance_layout.addRow("", self.start_in_tray)
        appearance_layout.addRow("Home button target", self.home_target_selector)
        appearance_layout.addRow("Device page button", self.page_display_selector)
        appearance_layout.addRow("Header clock size", self.header_clock_size_selector)
        appearance_layout.addRow("", self.adaptive_cache_checkbox)
        appearance_layout.addRow("Marketplace address", self.extension_catalog_url)
        self.general_settings_button = add_section("General settings", self.general_settings_panel)
        self.device_settings_button = add_section("Device", device_card)
        footer_section = QWidget()
        footer_layout = QVBoxLayout(footer_section)
        footer_note = QLabel("Drag an action onto either DreamPad button. Drag the buttons to swap their positions.")
        footer_note.setObjectName("muted")
        footer_note.setWordWrap(True)
        footer_layout.addWidget(footer_note)
        footer_editor = QSplitter(Qt.Orientation.Horizontal)
        footer_editor.setChildrenCollapsible(False)
        footer_editor.setHandleWidth(8)
        preview_panel = QWidget()
        preview_panel.setMinimumWidth(240)
        preview_layout = QVBoxLayout(preview_panel)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        preview_layout.addWidget(QLabel("Bottom bar preview"))
        footer_row = QHBoxLayout()
        self.footer_fixed_buttons: list[QPushButton] = []
        for label, icon_reference, stretch in (
            ("Previous", "dreampad:back", 2),
            ("DreamPad", "dreampad:home", 3),
            ("Next", "dreampad:forward", 2),
        ):
            fixed_button = QPushButton()
            fixed_button.setEnabled(False)
            fixed_button.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips)
            fixed_button.setMinimumHeight(90)
            fixed_button.setMinimumWidth(32)
            fixed_button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            fixed_button.setIconSize(QSize(24, 24))
            fixed_button.setIcon(load_icon(icon_reference, self.path.parent)[0])
            fixed_button.setToolTip(translate(self, label))
            fixed_button.setAccessibleName(translate(self, label))
            self.footer_fixed_buttons.append(fixed_button)
            if label == "Previous":
                footer_row.addWidget(fixed_button, stretch)
            elif label == "DreamPad":
                self.footer_center_button = fixed_button
        self.footer_slots = [FooterActionSlot(index, self) for index in range(2)]
        for slot in self.footer_slots:
            slot.setMinimumHeight(90)
            slot.setMinimumWidth(32)
            slot.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            slot.setStyleSheet("padding: 4px; font-size: 8pt;")
        footer_row.insertWidget(1, self.footer_slots[0], 3)
        footer_row.addWidget(self.footer_center_button, 3)
        footer_row.addWidget(self.footer_slots[1], 3)
        footer_row.addWidget(self.footer_fixed_buttons[-1], 2)
        preview_layout.addLayout(footer_row)
        preview_layout.addStretch()
        footer_editor.addWidget(preview_panel)
        action_panel = QWidget()
        action_layout = QVBoxLayout(action_panel)
        action_layout.setContentsMargins(0, 0, 0, 0)
        footer_action_label = QLabel("Available actions")
        action_layout.addWidget(footer_action_label)
        self.footer_action_search = QLineEdit()
        self.footer_action_search.setPlaceholderText(translate(self, "Search actions"))
        self.footer_action_search.textChanged.connect(self.filter_actions)
        action_layout.addWidget(self.footer_action_search)
        self.footer_action_list = ActionList(self, allow_health_page=True)
        self.footer_action_list.setMinimumHeight(190)
        action_layout.addWidget(self.footer_action_list, 1)
        footer_editor.addWidget(action_panel)
        footer_editor.setStretchFactor(0, 1)
        footer_editor.setStretchFactor(1, 1)
        footer_editor.setSizes([500, 500])
        self.footer_editor = footer_editor
        footer_layout.addWidget(footer_editor, 1)
        self.refresh_footer_editor()
        self.footer_settings_button = add_section("Bottom bar buttons", footer_section, 1)
        settings_layout.addWidget(self.hide_to_tray_button)
        settings_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        extensions_card = QFrame()
        extensions_card.setObjectName("card")
        extensions_layout = QVBoxLayout(extensions_card)
        extensions_layout.setSpacing(10)
        extensions_title = QLabel("Extensions (preview)")
        extensions_title.setObjectName("sectionTitle")
        extensions_layout.addWidget(extensions_title)
        extensions_note = QLabel("Load a trusted marketplace catalog, or install a local extension package.")
        extensions_note.setObjectName("muted")
        extensions_note.setWordWrap(True)
        extensions_layout.addWidget(extensions_note)
        marketplace_section = QGroupBox("Marketplace")
        marketplace_section.setObjectName("marketplaceSection")
        marketplace_layout = QVBoxLayout(marketplace_section)
        self.extension_catalog_refresh = QPushButton("Load marketplace")
        self.extension_catalog_refresh.clicked.connect(self.load_extension_catalog)
        store_address_row = QHBoxLayout()
        store_address_row.addWidget(self.extension_catalog_refresh, 1)
        self.marketplace_settings_button = QPushButton()
        self.marketplace_settings_button.setIcon(QIcon(str(ICON_LIBRARY / "settings.png")))
        self.marketplace_settings_button.setToolTip("Marketplace settings...")
        self.marketplace_settings_button.setProperty("translationTooltipSource", "Marketplace settings...")
        self.marketplace_settings_button.setAccessibleName(translate(self, "Marketplace settings..."))
        self.marketplace_settings_button.clicked.connect(self.open_marketplace_settings)
        store_address_row.addWidget(self.marketplace_settings_button)
        marketplace_layout.addLayout(store_address_row)
        check_pixmap = QPixmap(16, 16)
        check_pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(check_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#20a45b"), 2.5, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawLine(QPoint(3, 8), QPoint(6, 11))
        painter.drawLine(QPoint(6, 11), QPoint(13, 4))
        painter.end()
        self.marketplace_loaded_icon = QIcon(check_pixmap)
        self.extension_catalog_status = LocalizedLabel("Marketplace: not loaded")
        self.extension_catalog_status.setObjectName("muted")
        self.extension_catalog_status.setWordWrap(True)
        marketplace_layout.addWidget(self.extension_catalog_status)
        self.extension_catalog_search = QLineEdit()
        self.extension_catalog_search.setPlaceholderText("Search extensions")
        self.extension_catalog_search.textChanged.connect(self.filter_catalog)
        marketplace_layout.addWidget(self.extension_catalog_search)
        self.extension_catalog_list = ExpandableExtensionList()
        self.extension_catalog_list.setMinimumHeight(80)
        marketplace_layout.addWidget(self.extension_catalog_list, 1)
        catalog_details_panel = QWidget()
        catalog_details_layout = QVBoxLayout(catalog_details_panel)
        catalog_details_layout.setContentsMargins(0, 0, 0, 0)
        self.extension_catalog_versions = QComboBox()
        self.extension_catalog_versions.setToolTip("Choose which version to install or update.")
        self.extension_catalog_update_banner = QLabel()
        self.extension_catalog_update_banner.setStyleSheet("color: #d98b10; font-weight: 600;")
        self.extension_catalog_update_banner.setWordWrap(True)
        self.extension_catalog_update_banner.hide()
        version_row = QHBoxLayout()
        version_row.addWidget(self.extension_catalog_versions, 1)
        version_row.addWidget(self.extension_catalog_update_banner)
        catalog_details_layout.addLayout(version_row)
        self.extension_catalog_details = QLabel()
        self.extension_catalog_details.setProperty("userText", True)
        self.extension_catalog_details.setTextFormat(Qt.TextFormat.PlainText)
        self.extension_catalog_details.setWordWrap(True)
        catalog_details_layout.addWidget(self.extension_catalog_details)
        self.extension_catalog_list.currentRowChanged.connect(self.show_catalog_details)
        self.extension_catalog_versions.currentIndexChanged.connect(
            lambda _index: self.update_catalog_selection()
        )
        self.extension_catalog_install = QPushButton("Install selected extension...")
        self.extension_catalog_install.setEnabled(False)
        self.extension_catalog_install.clicked.connect(self.install_catalog_extension)
        catalog_details_layout.addWidget(self.extension_catalog_install)
        self.extension_catalog_list.set_details(catalog_details_panel)
        self._catalog_entries: list[CatalogEntry] = []
        self._catalog_groups: dict[str, tuple[CatalogEntry, ...]] = {}
        self._installed_extensions: dict[str, InstalledPlugin] = {}
        self._catalog_url = ""
        self._catalog_request_id = 0
        self.extension_catalog_url.textChanged.connect(
            lambda text: self.set_marketplace_status("Marketplace: not loaded")
            if text.strip() != self._catalog_url else None
        )
        self._catalog_signals = MarketplaceSignals()
        self._catalog_signals.finished.connect(self.on_marketplace_finished)
        self.extension_install_file = QPushButton("Install extension package...")
        self.extension_install_file.clicked.connect(self.install_extension_file)
        marketplace_layout.addWidget(self.extension_install_file)
        installed_section = QGroupBox("Installed")
        installed_section.setObjectName("installedSection")
        installed_layout = QVBoxLayout(installed_section)
        self.extensions_list = ExpandableExtensionList()
        self.extensions_list.setMinimumHeight(60)
        installed_layout.addWidget(self.extensions_list, 1)
        installed_details_panel = QWidget()
        installed_details_layout = QVBoxLayout(installed_details_panel)
        installed_details_layout.setContentsMargins(0, 0, 0, 0)
        self.installed_extension_details = QLabel()
        self.installed_extension_details.setProperty("userText", True)
        self.installed_extension_details.setTextFormat(Qt.TextFormat.PlainText)
        self.installed_extension_details.setWordWrap(True)
        installed_details_layout.addWidget(self.installed_extension_details)
        self.extension_remove = QPushButton("Uninstall extension...")
        self.extension_remove.clicked.connect(self.remove_extension)
        installed_details_layout.addWidget(self.extension_remove)
        self.extensions_list.set_details(installed_details_panel)
        self.extensions_list.currentRowChanged.connect(self.show_installed_details)
        self.extensions_columns = QSplitter(Qt.Orientation.Horizontal)
        self.extensions_columns.setChildrenCollapsible(False)
        self.extensions_columns.setHandleWidth(8)
        self.extensions_columns.addWidget(marketplace_section)
        self.extensions_columns.addWidget(installed_section)
        self.extensions_columns.setStretchFactor(0, 1)
        self.extensions_columns.setStretchFactor(1, 1)
        self.extensions_columns.setSizes([500, 500])
        extensions_layout.addWidget(self.extensions_columns, 1)

        self.workspace_pages = QStackedWidget()
        for page in (workspace_card, profiles_card, connections_card, settings_card, extensions_card):
            self.workspace_pages.addWidget(page)
        navigation = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.navigation_layout = navigation
        self.workspace_navigation: list[QPushButton] = []
        for index, title in enumerate(("Layout", "Profiles", "Connections", "Settings", "Extensions")):
            button = QPushButton(title)
            button.setProperty("role", "navigation")
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, target=index: self.show_workspace_page(target))
            navigation.addWidget(button)
            self.workspace_navigation.append(button)
        navigation.addStretch()
        self.content_layout = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.content_layout.setSpacing(12)
        self.content_layout.addLayout(navigation)
        self.content_layout.addWidget(self.workspace_pages, 1)
        layout.addLayout(self.content_layout, 1)
        self.action_indicator = LocalizedLabel()
        self.action_indicator.setObjectName("muted")
        self.enable_actions.toggled.connect(self.update_action_indicator)
        for label in (self.status, self.action_indicator, self.page_transfer_status, self.button_event_status):
            label.setWordWrap(True)
            layout.addWidget(label)
        self.show_workspace_page(0)
        self.update_action_indicator()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(central)
        self.setCentralWidget(scroll)
        self.setStyleSheet(theme_stylesheet(self.theme))
        QApplication.styleHints().colorSchemeChanged.connect(self.on_system_color_scheme_changed)
        self.list.currentRowChanged.connect(self.select_profile)
        self.profile_selector.currentIndexChanged.connect(self.on_profile_selector_changed)
        self.list.itemClicked.connect(lambda item: self.on_profile_chosen() if item is self.list.currentItem() else None)
        self.list.itemActivated.connect(lambda item: self.on_profile_chosen() if item is self.list.currentItem() else None)
        self.buttons.currentRowChanged.connect(self.update_button_position)
        self.page_selector.currentIndexChanged.connect(self.on_profile_page_changed)
        self.refresh()
        self.refresh_extensions()
        self.update_button_position()
        self.update_page_edit_controls()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_foreground)
        self.timer.timeout.connect(self.update_home_preview)
        self.timer.start(1000)

        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray_icon = QSystemTrayIcon(icon, self)
            self.tray_icon.setToolTip("DreamApp")
            menu = QMenu(self)
            menu.addAction("Show DreamApp", self.restore_window)
            quick = menu.addMenu("Quick settings")
            self.tray_auto_send = quick.addAction("Automatically show matched profile")
            self.tray_auto_send.setCheckable(True)
            self.tray_auto_send.toggled.connect(self.auto_send_profile.setChecked)
            self.tray_actions = quick.addAction("Enable device actions")
            self.tray_actions.setCheckable(True)
            self.tray_actions.toggled.connect(self.enable_actions.setChecked)
            quick.addSeparator()
            self.tray_status = quick.addAction("")
            self.tray_status.setProperty("userText", True)
            self.tray_status.setEnabled(False)
            self.tray_usb_status = quick.addAction("")
            self.tray_usb_status.setProperty("userText", True)
            self.tray_usb_status.setEnabled(False)
            quick.addAction("Connect USB...", lambda: self.open_tray_connection(self.connect_usb))
            quick.addAction("Disconnect", self.disconnect_usb)
            quick.aboutToShow.connect(self.update_tray_menu)
            self.auto_send_profile.toggled.connect(self.update_tray_menu)
            self.enable_actions.toggled.connect(self.update_tray_menu)
            menu.addSeparator()
            menu.addAction("Quit DreamApp", self.quit_from_tray)
            self.tray_icon.setContextMenu(menu)
            self.tray_icon.activated.connect(self.on_tray_activated)
            self.tray_icon.show()
        else:
            self.hide_to_tray_button.setEnabled(False)
            self.hide_to_tray_button.setText("Tray unavailable")
            self.hide_to_tray_button.setToolTip("The system tray is unavailable; restart DreamApp when it returns.")

        self.auto_usb_timer = QTimer(self)
        self.auto_usb_timer.setInterval(2000)
        self.auto_usb_timer.timeout.connect(self.try_auto_connect_usb)
        self.auto_usb_timer.start()
        from .bitmap_boot_probe import BitmapBootProbe

        if isinstance(self.device_probe, BitmapBootProbe):
            from .bitmap_bootstrap import BitmapBootstrap

            self.bitmap_bootstrap = BitmapBootstrap(self, self.device_probe)
            self.bitmap_bootstrap.readiness_changed.connect(self.update_page_send_enabled)
            self.device_probe.bitmap_footer_requested.connect(self.on_bitmap_footer_requested)
        from .experimental_pin_probe import ExperimentalPinProbe

        if isinstance(self.device_probe, ExperimentalPinProbe):
            from .local_cache_navigation import LocalCacheNavigation

            self.local_cache_navigation = LocalCacheNavigation(self, self.device_probe)
        self.try_auto_connect_usb()
        self.retranslate()
        self._sync_adaptive_cache_runtime()

    def set_marketplace_status(self, status: str) -> None:
        self.extension_catalog_status.setText(status)
        loaded = status == "Marketplace: loaded"
        self.extension_catalog_status.setVisible(not loaded)
        self.extension_catalog_refresh.setIcon(self.marketplace_loaded_icon if loaded else QIcon())
        self.extension_catalog_refresh.setToolTip(translate(self, status))
        self.extension_catalog_refresh.setAccessibleDescription(translate(self, status))

    def set_marketplace_busy(self, busy: bool) -> None:
        self.extension_catalog_url.setEnabled(not busy)
        self.extension_catalog_refresh.setEnabled(not busy)
        self.extension_catalog_search.setEnabled(not busy)
        self.extension_catalog_list.setEnabled(not busy)
        self.extension_catalog_versions.setEnabled(not busy and self.extension_catalog_list.currentRow() >= 0)
        if busy:
            self.extension_catalog_install.setEnabled(False)
        else:
            self.update_catalog_selection()

    def load_extension_catalog(self) -> None:
        url = self.extension_catalog_url.text().strip()
        if not url:
            self.open_marketplace_settings()
            QMessageBox.warning(self, translate(self, "Extension error"),
                                translate(self, "Set the marketplace address in Settings first."))
            return
        self._catalog_request_id += 1
        self._catalog_url = url
        self._catalog_entries = []
        self._catalog_groups = {}
        self.extension_catalog_list.clear()
        self.extension_catalog_versions.clear()
        self.extension_catalog_details.clear()
        self.extension_catalog_update_banner.clear()
        self.extension_catalog_update_banner.hide()
        self.set_marketplace_busy(True)
        self.set_marketplace_status("Marketplace: loading")
        QThreadPool.globalInstance().start(MarketplaceFetch(self._catalog_request_id, url, self._catalog_signals))

    def open_marketplace_settings(self) -> None:
        self.show_workspace_page(self.workspace_pages.indexOf(self.general_settings_button.parentWidget()))
        self.general_settings_button.setChecked(True)
        self.extension_catalog_url.setFocus()

    def show_catalog_details(self, row: int) -> None:
        item = self.extension_catalog_list.item(row) if row >= 0 else None
        identifier = item.data(Qt.ItemDataRole.UserRole) if item else None
        entries = self._catalog_groups.get(identifier, ()) if isinstance(identifier, str) else ()
        self.extension_catalog_versions.blockSignals(True)
        self.extension_catalog_versions.clear()
        for entry in entries:
            self.extension_catalog_versions.addItem(entry.version, entry)
        self.extension_catalog_versions.blockSignals(False)
        self.extension_catalog_versions.setEnabled(bool(entries) and self.extension_catalog_list.isEnabled())
        self.update_catalog_selection()

    def update_catalog_selection(self) -> None:
        entry = self.extension_catalog_versions.currentData()
        if not isinstance(entry, CatalogEntry):
            self.extension_catalog_details.clear()
            self.extension_catalog_details.setToolTip("")
            self.extension_catalog_update_banner.clear()
            self.extension_catalog_update_banner.hide()
            self.extension_catalog_install.setEnabled(False)
            return
        details = f"{entry.description}\n{entry.license}"
        self.extension_catalog_details.setText(details)
        self.extension_catalog_details.setToolTip(details)
        installed = self._installed_extensions.get(entry.identifier)
        can_install = installed is None
        if installed is None:
            self.extension_catalog_update_banner.clear()
            self.extension_catalog_update_banner.hide()
            self.extension_catalog_install.setText("Install selected extension...")
        else:
            installed_version = version_key(installed.version)
            selected_version = version_key(entry.version)
            can_install = selected_version > installed_version
            if can_install:
                self.extension_catalog_update_banner.setText(
                    f"★ Update available: {entry.version} (installed: {installed.version})"
                )
                self.extension_catalog_update_banner.show()
                self.extension_catalog_install.setText("Update selected extension...")
            else:
                self.extension_catalog_update_banner.setText(f"Installed version: {installed.version}")
                self.extension_catalog_update_banner.show()
                self.extension_catalog_install.setText("Install selected extension...")
        self.extension_catalog_install.setEnabled(
            can_install and self.extension_catalog_list.isEnabled()
        )
        self.extension_catalog_list.refresh_expanded_size()
        QTimer.singleShot(0, self.extension_catalog_list.refresh_expanded_size)

    def filter_catalog(self) -> None:
        query = self.extension_catalog_search.text().strip().casefold()
        grouped: dict[str, list[CatalogEntry]] = {}
        for entry in self._catalog_entries:
            grouped.setdefault(entry.identifier, []).append(entry)
        self._catalog_groups = {
            identifier: tuple(sorted(entries, key=lambda entry: version_key(entry.version), reverse=True))
            for identifier, entries in grouped.items()
        }
        self.extension_catalog_list.clear()
        for identifier, entries in sorted(
            self._catalog_groups.items(), key=lambda item: item[1][0].name.casefold(),
        ):
            latest = entries[0]
            searchable = " ".join(
                f"{entry.name} {entry.author} {entry.description}" for entry in entries
            ).casefold()
            if query not in searchable:
                continue
            installed = self._installed_extensions.get(identifier)
            suffix = f" · Installed {installed.version}" if installed else ""
            item = QListWidgetItem(f"{latest.name} — {latest.version} · {latest.author}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, identifier)
            if installed:
                item.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton))
            self.extension_catalog_list.addItem(item)
        self.show_catalog_details(-1)

    def install_catalog_extension(self) -> None:
        if not self.require_page_edit_connection():
            return
        entry = self.extension_catalog_versions.currentData()
        if not isinstance(entry, CatalogEntry):
            return
        installed = self._installed_extensions.get(entry.identifier)
        if installed and version_key(entry.version) <= version_key(installed.version):
            self.update_catalog_selection()
            return
        if self.extension_catalog_url.text().strip() != self._catalog_url:
            QMessageBox.warning(self, translate(self, "Extension error"), translate(self, "Load the marketplace after changing its address."))
            return
        self._catalog_request_id += 1
        self.set_marketplace_busy(True)
        self.set_marketplace_status("Marketplace: downloading")
        QThreadPool.globalInstance().start(
            MarketplaceFetch(self._catalog_request_id, self._catalog_url, self._catalog_signals, entry),
        )

    def on_marketplace_finished(self, request_id: int, kind: str, result: object, error: str) -> None:
        if request_id != self._catalog_request_id:
            return
        self.set_marketplace_busy(False)
        if error:
            self.set_marketplace_status("Marketplace: failed")
            QMessageBox.critical(self, translate(self, "Extension error"), error)
            return
        if kind == "catalog" and isinstance(result, list) and all(isinstance(item, CatalogEntry) for item in result):
            self._catalog_entries = result
            self.filter_catalog()
            self.show_installed_details(self.extensions_list.currentRow())
            self.set_marketplace_status("Marketplace: loaded")
            settings = QSettings(str(self.theme_path), QSettings.Format.IniFormat)
            settings.setValue("extensions/catalog_url", self._catalog_url)
            settings.sync()
            if settings.status() != QSettings.Status.NoError:
                QMessageBox.critical(self, translate(self, "Extension error"), translate(self, "Could not save the marketplace address."))
        elif kind == "package" and isinstance(result, bytes):
            self.set_marketplace_status("Marketplace: loaded")
            self.install_extension(result)
        else:
            self.set_marketplace_status("Marketplace: failed")
            QMessageBox.critical(self, translate(self, "Extension error"), translate(self, "Invalid marketplace response."))

    def refresh_extensions(self) -> None:
        self.extensions_list.clear()
        try:
            records = installed_plugins(self.path)
        except ValueError as exc:
            self._installed_extensions = {}
            self.extension_install_file.setEnabled(False)
            self.extension_remove.setEnabled(False)
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        self.extension_install_file.setEnabled(True)
        self.extension_remove.setEnabled(False)
        self._installed_extensions = {record.identifier: record for record in records}
        for record in records:
            item = QListWidgetItem(f"{record.name} — {record.version}")
            item.setData(Qt.ItemDataRole.UserRole, record.identifier)
            self.extensions_list.addItem(item)
        if self._catalog_entries:
            self.filter_catalog()
        self.refresh_actions()

    def show_installed_details(self, row: int) -> None:
        item = self.extensions_list.item(row) if row >= 0 else None
        identifier = item.data(Qt.ItemDataRole.UserRole) if item else None
        record = self._installed_extensions.get(identifier) if isinstance(identifier, str) else None
        entry = next((entry for entry in self._catalog_entries
                      if record is not None and entry.identifier == record.identifier
                      and entry.version == record.version), None)
        self.installed_extension_details.setText(f"{entry.description}\n{entry.license}" if entry else "")
        self.installed_extension_details.setVisible(entry is not None)
        self.extension_remove.setEnabled(record is not None)
        self.extensions_list.refresh_expanded_size()
        QTimer.singleShot(0, self.extensions_list.refresh_expanded_size)

    def refresh_actions(self) -> None:
        action_lists = [self.action_list]
        if hasattr(self, "footer_action_list"):
            action_lists.append(self.footer_action_list)
        for action_list in action_lists:
            action_list.clear()

        def add_action_item(button: Button, text: str, description: str = "") -> None:
            reference = button.icon.strip() or default_action_icon(button)
            if not reference and button.action_type == "clock":
                reference = "dreampad:clock"
            icon = QIcon()
            error = ""
            item_description = description
            if reference:
                icon, error = load_icon(reference, self.path.parent)
                if error:
                    item_description = f"{description}\nIcon unavailable: {error}".strip()
            for action_list in action_lists:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, button)
                if not error and not icon.isNull():
                    item.setIcon(icon)
                if item_description:
                    item.setToolTip(item_description)
                action_list.addItem(item)

        for definition in BUILTIN_ACTIONS:
            button = Button(definition.identifier, translate(self, definition.name), action_type=definition.identifier)
            add_action_item(
                button,
                f"{translate(self, definition.category)} / {translate(self, definition.name)}",
            )
        try:
            actions = installed_actions(self.path)
        except ValueError as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        for action in actions:
            add_action_item(
                action.button,
                f"{action.category} / {action.button.name}",
                action.button.description,
            )
        self.filter_actions()

    def filter_actions(self) -> None:
        action_lists = [(self.action_list, self.action_search)]
        if hasattr(self, "footer_action_list"):
            action_lists.append((self.footer_action_list, self.footer_action_search))
        for action_list, search in action_lists:
            query = search.text().strip().casefold()
            for row in range(action_list.count()):
                item = action_list.item(row)
                item.setHidden(query not in f"{item.text()} {item.toolTip()}".casefold())

    def install_extension_file(self) -> None:
        if not self.require_page_edit_connection():
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, translate(self, "Choose extension package"), "", "DreamApp extension (*.zip)",
        )
        if not filename:
            return
        try:
            with open(filename, "rb") as file:
                data = file.read(MAX_PACKAGE_BYTES + 1)
        except OSError as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        self.install_extension(data)

    def install_extension(self, data: bytes) -> None:
        if not self.require_page_edit_connection():
            return
        row = self.list.currentRow()
        if row >= 0 and self.has_unsaved_profile_edits(self.profiles[row]):
            QMessageBox.warning(self, translate(self, "Extension error"), translate(self, "Save or restore profile edits first."))
            return
        try:
            package = read_package(data)
            records = installed_plugins(self.path)
        except ValueError as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        existing = next((record for record in records if record.identifier == package.identifier), None)
        if existing is not None:
            message = translate(
                self, "Update {name} from {old} to {new}? Your profiles and buttons will be preserved. "
                "Extensions may contain scripts that run with your Windows account. Only install packages you trust.",
            ).format(name=package.name, old=existing.version, new=package.version)
            if QMessageBox.question(self, translate(self, "Update extension"), message) != QMessageBox.StandardButton.Yes:
                return
            if not self.require_page_edit_connection():
                return
            try:
                self.profiles = update_package(
                    data, self.profiles, self.path, protect_cache_pages=self.cache_pages_protected(),
                )
            except (OSError, ValueError) as exc:
                QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
                return
            self.refresh(row)
            self.refresh_extensions()
            self.update_foreground(follow_editor=False)
            return
        message = translate(
            self, "Install {name} by {author}? Extensions may contain scripts that run with your Windows account. "
            "Only install packages you trust.",
        ).format(name=package.name, author=package.author)
        if QMessageBox.question(self, translate(self, "Install extension"), message) != QMessageBox.StandardButton.Yes:
            return
        executables = {value.casefold() for value in package.profile.executables} if package.profile else set()
        conflict = any(exe.casefold() in executables for profile in self.profiles for exe in profile.executables)
        if conflict and QMessageBox.question(
            self, translate(self, "Install extension"),
            translate(self, "Move automatic application detection from existing profiles to the new profile?"),
        ) != QMessageBox.StandardButton.Yes:
            return
        if not self.require_page_edit_connection():
            return
        try:
            updated = install_package(data, self.profiles, self.path, transfer_executables=conflict)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        self.profiles = updated
        self.refresh(len(updated) - 1 if package.kind == "profile" else row)
        self.refresh_extensions()
        self.update_foreground(follow_editor=False)

    def remove_extension(self) -> None:
        if not self.require_page_edit_connection():
            return
        item = self.extensions_list.currentItem()
        if item is None:
            return
        row = self.list.currentRow()
        if row >= 0 and self.has_unsaved_profile_edits(self.profiles[row]):
            QMessageBox.warning(self, translate(self, "Extension error"), translate(self, "Save or restore profile edits first."))
            return
        try:
            record = next(record for record in installed_plugins(self.path)
                          if record.identifier == item.data(Qt.ItemDataRole.UserRole))
        except (ValueError, StopIteration) as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc) or "Extension no longer exists.")
            return
        if record.kind == "action":
            result = QMessageBox.question(
                self, translate(self, "Uninstall extension"),
                translate(self, "Remove this action extension from the list? Existing buttons and files will be kept."),
            )
            if result != QMessageBox.StandardButton.Yes:
                return
            remove_profile = False
        else:
            result = QMessageBox.question(
                self, translate(self, "Uninstall extension"),
                translate(self, "Delete the profile created by this extension? Choose No to keep it. "
                          "Files are retained so other profiles do not lose their icons or scripts."),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if result not in (QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No):
                return
            remove_profile = result == QMessageBox.StandardButton.Yes
        if not self.require_page_edit_connection():
            return
        try:
            updated = uninstall_package(
                item.data(Qt.ItemDataRole.UserRole), self.profiles, self.path,
                remove_profile=remove_profile, protect_cache_pages=self.cache_pages_protected(),
            )
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Extension error"), str(exc))
            return
        self.profiles = updated
        self.refresh(max(0, min(row, len(updated) - 1)))
        self.refresh_extensions()
        self.update_foreground(follow_editor=False)

    def show_workspace_page(self, index: int) -> None:
        self.workspace_pages.setCurrentIndex(index)
        for position, button in enumerate(self.workspace_navigation):
            button.setChecked(position == index)

    def on_profile_selector_changed(self, row: int) -> None:
        if row >= 0 and row != self.list.currentRow():
            self.list.setCurrentRow(row)
            if self.list.currentRow() == row:
                self.on_profile_chosen()

    def update_action_indicator(self) -> None:
        if not self.enable_actions.isEnabled():
            text = "Device actions: unavailable"
        elif self.enable_actions.isChecked():
            text = "Device actions: enabled"
        else:
            text = "Device actions: disabled"
        self.action_indicator.setText(text)

    def retranslate(self) -> None:
        localization.translate_widgets(self, self.display_language)
        for button, label in zip(self.footer_fixed_buttons, ("Previous", "DreamPad", "Next")):
            button.setToolTip(translate(self, label))
            button.setAccessibleName(translate(self, label))
        self.refresh_footer_editor()
        self.set_marketplace_status(self.extension_catalog_status.source_text)
        self.marketplace_settings_button.setAccessibleName(translate(self, "Marketplace settings..."))
        self.setWindowTitle(translate(self, "DreamApp — Profile Manager"))
        self.extension_catalog_search.setPlaceholderText(translate(self, "Search extensions"))
        self.action_search.setPlaceholderText(translate(self, "Search actions"))
        self.footer_action_search.setPlaceholderText(translate(self, "Search actions"))
        self.refresh_actions()
        for index, label in enumerate(("System", "Light", "Dark")):
            self.theme_selector.setItemText(index, translate(self, label))
        for index, label in enumerate(("Name and number", "Name only", "Number only")):
            self.page_display_selector.setItemText(index, translate(self, label))
        self.adaptive_cache_checkbox.setText(
            translate(self, "Enable adaptive page cache")
        )
        if self.device_probe.connected and "header-clock-size-v1" not in self.device_probe.capabilities:
            self.header_clock_size_selector.setToolTip(
                translate(self, "Header clock size requires newer firmware.")
            )
        self.language_selector.setItemText(0, translate(self, "System"))
        for index, profile in enumerate(self.profiles):
            name = profile.name if profile.enabled else translate(self, f"{profile.name} (disabled)")
            self.list.item(index).setText(name)
            self.profile_selector.setItemText(index, name)
        for tile in self.grid_tiles:
            description = tile.property("tooltipSource")
            if isinstance(description, str):
                localized = translate(self, description)
                tile.setToolTip(localized)
                tile.setAccessibleName(localized)
        if self.tray_icon is not None:
            self.update_tray_menu()

    def localize_dialog(self, dialog: QDialog) -> None:
        localization.translate_widgets(dialog, self.display_language)
        dialog.setWindowTitle(translate(dialog, dialog.windowTitle()))
        if isinstance(dialog, ButtonDialog):
            dialog.navigation_dialog.setWindowTitle(translate(dialog, "Choose navigation target"))
            for combo in (dialog.action_type, dialog.keyboard_preset, dialog.system_folder):
                for index in range(combo.count()):
                    parts = combo.itemText(index).split(" / ", 1)
                    combo.setItemText(index, " / ".join(translate(dialog, part) for part in parts))
            dialog.update_navigation_target()

    def on_language_changed(self, index: int) -> None:
        language = self.language_selector.itemData(index)
        if not isinstance(language, str) or language == self.language:
            return
        display_language = localization.system_language() if language == "system" else language
        new_translator = None
        installed_new = False
        removed_previous = False
        try:
            if display_language == "pl" and self.qt_translator is None:
                new_translator = localization.load_qt_translator(self)
                if not QApplication.installTranslator(new_translator):
                    raise OSError("Cannot install Qt Polish translations.")
                installed_new = True
            elif display_language == "en" and self.qt_translator is not None:
                if not QApplication.removeTranslator(self.qt_translator):
                    raise OSError("Cannot remove Qt Polish translations.")
                removed_previous = True
            localization.save_language(self.theme_path, language)
        except (OSError, ValueError) as exc:
            rollback_error = ""
            if installed_new and not QApplication.removeTranslator(new_translator):
                rollback_error = "\nCannot restore the previous Qt language."
            if removed_previous and self.qt_translator is not None and not QApplication.installTranslator(self.qt_translator):
                rollback_error = "\nCannot restore the previous Qt language."
            self.language_selector.blockSignals(True)
            self.language_selector.setCurrentIndex(self.language_selector.findData(self.language))
            self.language_selector.blockSignals(False)
            QMessageBox.critical(self, translate(self, "Language"), translate(self, f"{exc}{rollback_error}"))
            return
        if removed_previous:
            self.qt_translator = None
        elif new_translator is not None:
            self.qt_translator = new_translator
        self.language = language
        self.display_language = display_language
        self.retranslate()

    def hide_to_tray(self) -> None:
        if self.tray_icon is None or not QSystemTrayIcon.isSystemTrayAvailable():
            QMessageBox.warning(self, translate(self, "System tray unavailable"), translate(self, "DreamApp cannot be hidden without a system tray."))
            return
        self._editor_preview_background = True
        self.hide()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self.isMinimized():
            self.restore_editor_preview()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_editor_preview_background"):
            if self.isMinimized():
                self._editor_preview_background = True
            elif self.isVisible():
                self.restore_editor_preview()

    def restore_editor_preview(self) -> None:
        self._editor_preview_background = False
        if self._editor_preview_dirty:
            self.render_page_buttons()

    def report_device_status(self, message: str) -> None:
        self.status.setText(message)
        self.request_firmware_timing_button.setEnabled(
            self.device_probe.port.isOpen() and self.device_probe.connected
        )
        if any(word in message.casefold() for word in ("failed", "cannot", "invalid", "error", "disconnected")):
            self.notify_hidden_error(message)
        if hasattr(self, "footer_editor") and hasattr(self, "grid_tiles"):
            self.update_page_edit_controls()

    def page_edit_connected(self) -> bool:
        return self.device_probe.port.isOpen() and self.device_probe.connected

    def cache_pages_protected(self) -> bool:
        return "cache-pages-free-v1" not in self.device_probe.capabilities

    def is_protected_cache_page(self, profile: Profile, page: int) -> bool:
        return self.cache_pages_protected() and is_reserved_cache_page(profile, page)

    def require_page_edit_connection(self) -> bool:
        if self.page_edit_connected():
            return True
        QMessageBox.warning(
            self, translate(self, "Profile error"),
            translate(self, "Connect DreamPad before saving page changes."),
        )
        return False

    def update_page_edit_controls(self) -> None:
        connected = self.page_edit_connected()
        self.page_menu_button.setEnabled(connected)
        for button in self.profile_edit_buttons:
            button.setEnabled(connected)
        self.name.setEnabled(connected)
        self.executables.setEnabled(connected)
        self.profile_enabled.setEnabled(connected)
        row, page = self.list.currentRow(), self.page_selector.currentIndex()
        valid = 0 <= row < len(self.profiles) and 0 <= page < len(self.profiles[row].pages)
        if valid:
            profile = self.profiles[row]
            self.profile_auto_switch.setEnabled(connected and profile.enabled)
            reserved = self.is_protected_cache_page(profile, page)
            health = is_health_page(profile, page)
            editable = connected and not health and not reserved
            self.rename_page_button.setEnabled(connected and not reserved)
            self.delete_page_button.setEnabled(
                connected and len(profile.pages) > 1 and not health
                and not is_home_page(profile, page) and not reserved
            )
            self.add_template_button.setEnabled(connected and not reserved)
            for tile in self.grid_tiles:
                tile.setEnabled(editable)
        else:
            self.profile_auto_switch.setEnabled(False)
            self.add_template_button.setEnabled(False)
            for tile in self.grid_tiles:
                tile.setEnabled(False)
        self.footer_editor.setEnabled(connected)
        self.health_options_card.setEnabled(connected)
        self.update_button_position()
        for dialog in self.findChildren(ButtonDialog):
            dialog.update_save_enabled()

    def create_button_editor(self, button: Button, *, initial_step: int = 0) -> ButtonDialog:
        dialog = ButtonDialog(
            button, self, icon_base=self.path.parent, profiles=self.profiles,
            initial_step=initial_step, save_allowed=self.page_edit_connected,
        )
        return dialog

    def notify_hidden_error(self, message: str) -> None:
        if (self.tray_icon is not None and not self._quit_requested
                and not self.isVisible() and QSystemTrayIcon.isSystemTrayAvailable()):
            self.tray_icon.showMessage(
                translate(self, "Device error"), translate(self, message),
                QSystemTrayIcon.MessageIcon.Warning,
            )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "content_layout"):
            direction = (QBoxLayout.Direction.TopToBottom if self.width() < 980
                         else QBoxLayout.Direction.LeftToRight)
            self.content_layout.setDirection(direction)
            self.header_layout.setDirection(direction)
            self.navigation_layout.setDirection(
                QBoxLayout.Direction.LeftToRight if self.width() < 980 else QBoxLayout.Direction.TopToBottom
            )
            self.list.setMaximumHeight(180 if self.width() < 980 else 16777215)

    def save_startup_preference(self, checked: bool) -> None:
        settings = QSettings(str(self.theme_path), QSettings.Format.IniFormat)
        settings.setValue("window/startup", "tray" if checked else "window")
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            self.start_in_tray.blockSignals(True)
            self.start_in_tray.setChecked(not checked)
            self.start_in_tray.blockSignals(False)
            QMessageBox.warning(self, translate(self, "Settings"), translate(self, "Cannot save the startup preference."))

    def show_at_startup(self) -> None:
        if self.start_in_tray.isChecked() and self.tray_icon is not None and QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.fit_to_screen(center=True)
        self.show()

    def fit_to_screen(self, *, center: bool = False) -> None:
        if self.isMaximized() or self.isFullScreen():
            return
        self.winId()  # Obtain native frame margins before positioning the hidden window.
        handle = self.windowHandle()
        screen = QApplication.screenAt(self.frameGeometry().center()) if not center else None
        area = (screen or QApplication.primaryScreen()).availableGeometry()
        margins = handle.frameMargins()
        self.resize(self.size().boundedTo(QSize(
            area.width() - margins.left() - margins.right(),
            area.height() - margins.top() - margins.bottom(),
        )))
        frame = self.frameGeometry()
        if center:
            frame.moveCenter(area.center())
        self.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
                  max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))

    def restore_window(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.fit_to_screen()
        self.show()
        self.raise_()
        self.activateWindow()

    def update_tray_menu(self) -> None:
        for action, checkbox in ((self.tray_auto_send, self.auto_send_profile), (self.tray_actions, self.enable_actions)):
            action.blockSignals(True)
            action.setChecked(checkbox.isChecked())
            action.setEnabled(checkbox.isEnabled())
            action.blockSignals(False)
        self.tray_status.setText(self.status.text())
        connected = self.device_probe.port.isOpen() and self.device_probe.connected
        usb_status = "connected" if connected else "not connected"
        self.tray_usb_status.setText(f"USB: {translate(self, usb_status)}")

    def open_tray_connection(self, connect: Callable[[], None]) -> None:
        self.restore_window()
        connect()

    def on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.restore_window()

    def quit_from_tray(self) -> None:
        self._quit_requested = True
        if self.close():
            QApplication.quit()
        else:
            self._quit_requested = False

    def on_theme_changed(self, index: int) -> None:
        theme = self.theme_selector.itemData(index)
        try:
            if not isinstance(theme, str):
                raise ValueError("Unsupported theme.")
            save_theme(self.theme_path, theme)
        except (OSError, ValueError) as exc:
            self.theme_selector.blockSignals(True)
            self.theme_selector.setCurrentIndex(self.theme_selector.findData(self.theme))
            self.theme_selector.blockSignals(False)
            QMessageBox.critical(self, translate(self, "Appearance error"), translate(self, str(exc)))
            return
        self.theme = theme
        self.apply_theme()

    def on_page_display_changed(self, index: int) -> None:
        value = self.page_display_selector.itemData(index)
        try:
            if not isinstance(value, str):
                raise ValueError("Unsupported device page display.")
            save_page_display(self.theme_path, value)
        except (OSError, ValueError) as exc:
            self.page_display_selector.blockSignals(True)
            self.page_display_selector.setCurrentIndex(self.page_display_selector.findData(self.page_display))
            self.page_display_selector.blockSignals(False)
            QMessageBox.critical(self, translate(self, "Appearance error"), translate(self, str(exc)))
            return
        self.page_display = value
        self.device_probe.set_page_display(value)

    def on_header_clock_size_changed(self, index: int) -> None:
        value = self.header_clock_size_selector.itemData(index)
        try:
            if not isinstance(value, str):
                raise ValueError("Unsupported header clock size.")
            save_header_clock_size(self.theme_path, value)
        except (OSError, ValueError) as exc:
            self.header_clock_size_selector.blockSignals(True)
            self.header_clock_size_selector.setCurrentIndex(
                self.header_clock_size_selector.findData(self.header_clock_size)
            )
            self.header_clock_size_selector.blockSignals(False)
            QMessageBox.critical(self, translate(self, "Appearance error"), translate(self, str(exc)))
            return
        self.header_clock_size = value
        self.device_probe.set_header_clock_size(value)

    def on_adaptive_cache_toggled(self, enabled: bool) -> None:
        try:
            save_adaptive_cache_enabled(self.theme_path, enabled)
        except OSError as exc:
            self.adaptive_cache_checkbox.blockSignals(True)
            self.adaptive_cache_checkbox.setChecked(self.adaptive_cache_enabled)
            self.adaptive_cache_checkbox.blockSignals(False)
            QMessageBox.critical(self, translate(self, "Appearance error"), translate(self, str(exc)))
            return
        self.adaptive_cache_enabled = enabled
        self._sync_adaptive_cache_runtime()

    def _sync_adaptive_cache_runtime(self) -> None:
        from .bitmap_boot_probe import BitmapBootProbe
        from .experimental_pin_probe import ExperimentalPinProbe
        from .revisioned_prefetch_probe import PREFETCH_CAPABILITIES

        bitmap_ready = not isinstance(self.device_probe, BitmapBootProbe) or (
            not self.device_probe.bitmap_capability_seen or self.device_probe.bitmap_ready
        )
        local_navigation = (
            isinstance(self.device_probe, ExperimentalPinProbe)
            and self.device_probe.port.isOpen() and self.device_probe.connected
            and "local-cache-nav-v1" in self.device_probe.capabilities
        )
        adaptive_checked = self.adaptive_cache_enabled and not local_navigation
        if self.adaptive_cache_checkbox.isChecked() != adaptive_checked:
            self.adaptive_cache_checkbox.blockSignals(True)
            self.adaptive_cache_checkbox.setChecked(adaptive_checked)
            self.adaptive_cache_checkbox.blockSignals(False)
        supported = (
            isinstance(self.device_probe, ExperimentalPinProbe)
            and self.device_probe.port.isOpen() and self.device_probe.connected
            and (PREFETCH_CAPABILITIES | {"cache-pin-v1"}).issubset(self.device_probe.capabilities)
            and bitmap_ready and not local_navigation
        )
        self.adaptive_cache_checkbox.setEnabled(
            not local_navigation and (supported or self.adaptive_cache_checkbox.isChecked())
        )
        self.adaptive_cache_checkbox.setToolTip(
            translate(self, "Adaptive page cache is paused while local navigation is available.")
            if local_navigation else
            ("" if supported else translate(self, "Adaptive page cache requires compatible connected firmware."))
        )
        disconnected = not self.device_probe.port.isOpen() or not self.device_probe.connected
        if (disconnected or not bitmap_ready or not self.adaptive_cache_checkbox.isChecked()) and self.adaptive_cache_runtime is not None:
            try:
                self.adaptive_cache_runtime.close()
            except (OSError, RuntimeError) as exc:
                self.status.setText(translate(self, f"Adaptive cache shutdown failed: {exc}"))
                self.notify_hidden_error(self.status.text())
                return
            self.adaptive_cache_runtime = None
        if not supported or not self.adaptive_cache_checkbox.isChecked() or self.adaptive_cache_runtime is not None:
            return
        runtime = None
        try:
            from .adaptive_cache_runtime import AdaptiveCacheRuntime

            runtime = AdaptiveCacheRuntime(self)
            runtime.failed.connect(self.status.setText)
            runtime.failed.connect(self.notify_hidden_error)
            runtime.start()
        except (OSError, sqlite3.Error, TypeError, ValueError, RuntimeError) as exc:
            if runtime is not None:
                runtime.close()
            self.adaptive_cache_checkbox.blockSignals(True)
            self.adaptive_cache_checkbox.setChecked(False)
            self.adaptive_cache_checkbox.blockSignals(False)
            self.adaptive_cache_enabled = False
            try:
                save_adaptive_cache_enabled(self.theme_path, False)
            except OSError as save_error:
                self.notify_hidden_error(translate(self, f"Cannot save adaptive cache setting: {save_error}"))
            self.status.setText(translate(self, f"Cannot enable adaptive cache: {exc}"))
            self.notify_hidden_error(self.status.text())
            return
        self.adaptive_cache_runtime = runtime

    def on_system_color_scheme_changed(self, _scheme: Qt.ColorScheme) -> None:
        if self.theme == "system":
            self.apply_theme()

    def apply_theme(self) -> None:
        self.setStyleSheet(theme_stylesheet(self.theme))
        for tile in self.grid_tiles:
            self.style_grid_tile(tile)
        theme = resolved_theme(self.theme)
        changed = self.device_probe.device_theme != theme
        self.device_probe.set_theme(theme)
        if changed and self.device_probe.connected and "icon-background-v1" in self.device_probe.capabilities:
            self._icon_theme_refresh_pending = True
            self.refresh_icon_theme()

    def refresh_icon_theme(self) -> None:
        if not self._icon_theme_refresh_pending or self.device_probe.pending_transfer is not None:
            return
        self._icon_theme_refresh_pending = False
        displayed = self._displayed_page
        if displayed is None:
            return
        profile = next((p for p in self.profiles if p.id == displayed[1][0]), None)
        index = displayed[1][1]
        if (profile is not None and profile.enabled and index < len(profile.pages)
                and display_page_key(profile, index) == displayed[1]):
            try:
                buttons = self.device_page_buttons(profile, index)
            except (OSError, ValueError) as exc:
                self.page_transfer_status.setText(f"Cannot prepare page: {exc}")
                return
            if page_needs_icons(profile.pages[index], buttons):
                self.send_profile_page(profile, index)

    def refresh(self, row: int = 0) -> None:
        self._refreshing_profiles = True
        try:
            self.list.clear()
            names = [profile.name if profile.enabled else translate(self, f"{profile.name} (disabled)") for profile in self.profiles]
            self.list.addItems(names)
            self.profile_selector.blockSignals(True)
            self.profile_selector.clear()
            self.profile_selector.addItems(names)
            self.profile_selector.setCurrentIndex(min(row, len(self.profiles) - 1))
            self.profile_selector.blockSignals(False)
            self.list.setCurrentRow(min(row, len(self.profiles) - 1))
        finally:
            self._refreshing_profiles = False
        self.refresh_home_targets()
        self.refresh_footer_targets()

    def refresh_home_targets(self) -> None:
        selector = self.home_target_selector
        selector.blockSignals(True)
        selector.clear()
        selector.addItem(translate(self, "Home page (default)"), None)
        for profile in self.profiles:
            if not profile.enabled:
                continue
            for page in profile.pages:
                selector.addItem(f"{profile.name} — {page.name}", (profile.id, page.id))
        index = next((i for i in range(selector.count()) if selector.itemData(i) == self.home_target), -1)
        if index < 0:
            selector.addItem(translate(self, "Unavailable saved target"), self.home_target)
            index = selector.count() - 1
        selector.setCurrentIndex(index)
        selector.blockSignals(False)

    def refresh_footer_targets(self) -> None:
        self.refresh_footer_editor()

    def footer_button_details(self, config: FooterNavigationConfig) -> tuple[str, str, bool]:
        button = config.button
        if button is None:
            if not config.target_profile_id:
                return translate(self, "Drop an action here"), config.icon, False
            profile = next((item for item in self.profiles if item.id == config.target_profile_id), None)
            page = next((item for item in profile.pages if item.id == config.target_page_id), None) if profile else None
            if profile is not None and profile.enabled and page is not None:
                return page.name, config.icon, True
            return translate(self, "Target unavailable"), config.icon, False
        icon = button.icon.strip() or config.icon.strip() or default_action_icon(button)
        if button.action_type == "navigate":
            profile = next((item for item in self.profiles if item.id == button.target_profile_id), None)
            page = next((item for item in profile.pages if item.id == button.target_page_id), None) if profile else None
            if profile is not None and profile.enabled and page is not None:
                return page.name, icon, True
            return translate(self, "Target unavailable"), icon, False
        label = button.name.strip() or button.description.strip() or button.action_type
        return label, icon, button.action_type != "clock"

    def refresh_footer_editor(self) -> None:
        if not hasattr(self, "footer_slots"):
            return
        for slot, config in zip(self.footer_slots, self.footer_navigation):
            label, reference, _enabled = self.footer_button_details(config)
            while len(label.encode("utf-8")) > 64:
                label = label[:-1]
            assigned = config.button is not None or bool(config.target_profile_id)
            slot.setText(label if assigned else "+")
            slot.setAccessibleName(label)
            slot.setIcon(QIcon())
            if reference:
                icon, error = load_icon(reference, self.path.parent)
                if not error:
                    slot.setIcon(icon)
            hint = translate(
                self, "Click to configure; drag to move this button."
                if assigned else "Drag an action here, or drag to move this button."
            )
            slot.setToolTip(f"{label}\n{hint}")

    def save_footer_buttons(
        self, buttons: tuple[FooterNavigationConfig, FooterNavigationConfig],
    ) -> bool:
        if buttons != self.footer_navigation and not self.require_page_edit_connection():
            return False
        try:
            save_footer_navigation(self.theme_path, buttons)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Bottom bar buttons"), translate(self, str(exc)))
            return False
        self.footer_navigation = buttons
        self.refresh_footer_editor()
        self.sync_footer_navigation()
        return True

    def begin_footer_drag(self, slot: int) -> bool:
        if not self.page_edit_connected() or not 0 <= slot < len(self.footer_navigation):
            return False
        config = self.footer_navigation[slot]
        if config.button is None and not config.target_profile_id:
            return False
        self.dragged_footer_slot = slot
        return True

    def can_drop_footer_slot(self, source: object, destination: int) -> bool:
        return (
            isinstance(source, FooterActionSlot)
            and self.dragged_footer_slot == source.index
            and 0 <= destination < len(self.footer_navigation)
            and 0 <= source.index < len(self.footer_navigation)
        )

    def can_drop_footer_action(self, source: object, destination: int) -> bool:
        if ((source is not self.action_list and source is not self.footer_action_list)
                or self.dragged_action is None or not 0 <= destination < len(self.footer_navigation)):
            return False
        row, page_index, profile, _ = self.dragged_action
        return (self.list.currentRow() == row and 0 <= row < len(self.profiles)
                and self.profiles[row] == profile and self.page_selector.currentIndex() == page_index)

    def move_footer_button(self, source: int, destination: int) -> None:
        if source == destination or not 0 <= source < 2 or not 0 <= destination < 2:
            return
        buttons = list(self.footer_navigation)
        buttons[source], buttons[destination] = buttons[destination], buttons[source]
        self.save_footer_buttons((buttons[0], buttons[1]))

    def apply_action_to_footer(
        self, snapshot: tuple[int, int, Profile, Button] | None, destination: int,
    ) -> None:
        if snapshot is None or not 0 <= destination < 2:
            return
        row, page_index, profile, template = snapshot

        def unchanged() -> bool:
            return (self.list.currentRow() == row and 0 <= row < len(self.profiles)
                    and self.profiles[row] == profile and self.page_selector.currentIndex() == page_index)

        if not unchanged():
            QMessageBox.warning(
                self, translate(self, "Bottom bar buttons"),
                translate(self, "The selected profile changed; drag the action again."),
            )
            return
        if template.action_type == "clock":
            QMessageBox.warning(
                self, translate(self, "Bottom bar buttons"),
                translate(self, "Widgets cannot be assigned to footer buttons."),
            )
            return
        current = self.footer_navigation[destination]
        if (current.button is not None or current.target_profile_id) and QMessageBox.question(
            self, translate(self, "Replace button"),
            translate(self, "Replace the footer button in this position?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if not unchanged():
            QMessageBox.warning(
                self, translate(self, "Bottom bar buttons"),
                translate(self, "The selected profile changed; drag the action again."),
            )
            return
        dialog = self.create_button_editor(replace(template, id=uuid4().hex), initial_step=1)
        self.localize_dialog(dialog)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not unchanged():
            QMessageBox.warning(
                self, translate(self, "Bottom bar buttons"),
                translate(self, "The selected profile changed; drag the action again."),
            )
            return
        config = list(self.footer_navigation)
        config[destination] = FooterNavigationConfig(button=dialog.value())
        self.save_footer_buttons((config[0], config[1]))

    def edit_footer_button(self, slot: int) -> None:
        if not 0 <= slot < 2:
            return
        config = self.footer_navigation[slot]
        button = config.button
        if button is None and config.target_profile_id:
            profile = next((item for item in self.profiles if item.id == config.target_profile_id), None)
            page = next((item for item in profile.pages if item.id == config.target_page_id), None) if profile else None
            button = Button(
                uuid4().hex, page.name if page is not None else translate(self, "Unavailable target"),
                icon=config.icon, action_type="navigate",
                target_profile_id=config.target_profile_id, target_page_id=config.target_page_id,
            )
        if button is None:
            QMessageBox.information(
                self, translate(self, "Bottom bar buttons"),
                translate(self, "Drag an action from the list onto an empty footer button."),
            )
            return
        dialog = self.create_button_editor(button, initial_step=1)
        self.localize_dialog(dialog)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        buttons = list(self.footer_navigation)
        buttons[slot] = FooterNavigationConfig(button=dialog.value())
        self.save_footer_buttons((buttons[0], buttons[1]))

    def show_footer_context_menu(self, slot: int, position: QPoint) -> None:
        if not 0 <= slot < 2:
            return
        config = self.footer_navigation[slot]
        if config.button is None and not config.target_profile_id:
            return
        menu = QMenu(self)
        edit = menu.addAction(translate(self, "Configure button"))
        clear = menu.addAction(translate(self, "Clear button"))
        selected = menu.exec(self.footer_slots[slot].mapToGlobal(position))
        if selected == edit:
            self.edit_footer_button(slot)
        elif selected == clear:
            buttons = list(self.footer_navigation)
            buttons[slot] = FooterNavigationConfig()
            self.save_footer_buttons((buttons[0], buttons[1]))

    def on_home_target_changed(self) -> None:
        target = self.home_target_selector.currentData()
        try:
            save_home_target(self.theme_path, target)
        except OSError as exc:
            QMessageBox.critical(self, translate(self, "Profile error"), str(exc))
            self.refresh_home_targets()
            return
        self.home_target = target

    def select_profile(self, row: int) -> None:
        if 0 <= row < len(self.profiles):
            previous = next((p for p in self.profiles if p.id == self._editor_profile_id), None)
            if (not self._refreshing_profiles and previous is not None
                    and previous.id != self.profiles[row].id and self.has_unsaved_profile_edits(previous)):
                previous_row = self.profiles.index(previous)
                self.list.blockSignals(True)
                self.list.setCurrentRow(previous_row)
                self.list.blockSignals(False)
                self.profile_selector.blockSignals(True)
                self.profile_selector.setCurrentIndex(previous_row)
                self.profile_selector.blockSignals(False)
                QMessageBox.warning(self, translate(self, "Profile error"),
                                    translate(self, "Save or restore profile edits before switching profiles."))
                return
            self.profile_selector.blockSignals(True)
            self.profile_selector.setCurrentIndex(row)
            self.profile_selector.blockSignals(False)
            profile = self.profiles[row]
            self._editor_profile_id = profile.id
            self.name.setText(profile.name)
            self.executables.setText(", ".join(profile.executables))
            self.profile_enabled.blockSignals(True)
            self.profile_enabled.setChecked(profile.enabled)
            self.profile_enabled.blockSignals(False)
            self.profile_auto_switch.blockSignals(True)
            self.profile_auto_switch.setChecked(profile.auto_switch)
            self.profile_auto_switch.setEnabled(profile.enabled)
            self.profile_auto_switch.blockSignals(False)
            self.page_selector.blockSignals(True)
            self.page_selector.clear()
            self.page_selector.addItems([f"{index + 1}: {page.name}" for index, page in enumerate(profile.pages)])
            self.page_selector.setCurrentIndex(profile.selected_page_index)
            self.page_selector.blockSignals(False)
            self.render_page_buttons()
            if not self.auto_send_profile.isChecked():
                self._manual_failed_page_key = None
                self.maybe_send_manual_profile()

    def on_profile_chosen(self) -> None:
        if self.send_page_button.isEnabled() and (self.auto_send_profile.isChecked()
                                                   or self._navigation_override is not None):
            self.send_selected_page()

    def on_profile_enabled_changed(self, enabled: bool) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        if enabled == profile.enabled:
            return
        if self.device_probe.pending_transfer is not None:
            self.profile_enabled.blockSignals(True)
            self.profile_enabled.setChecked(profile.enabled)
            self.profile_enabled.blockSignals(False)
            self.page_transfer_status.setText("Wait for the current page transfer before changing profile availability.")
            return
        was_displayed = self._displayed_page is not None and self._displayed_page[1][0] == profile.id
        profiles = self.profiles.copy()
        profiles[row] = replace(profile, enabled=enabled)
        self._profile_menu_snapshot = None
        self._profile_list_deferred = None
        if not self.persist(profiles, row, preserve_editor=True):
            self.profile_enabled.blockSignals(True)
            self.profile_enabled.setChecked(profile.enabled)
            self.profile_enabled.blockSignals(False)
            return
        if not enabled and was_displayed:
            self._displayed_page = None
            self.health_sampler.stop()
            if self.device_probe.pending_transfer is None and self.device_probe.connected:
                available = [item for item in self.profiles if item.enabled]
                fallback = next((item for item in available if item.name.strip().casefold() == "home"), None)
                if not self.auto_send_profile.isChecked() and (fallback or available):
                    target = fallback or available[0]
                    self.send_profile_page(target, target.selected_page_index)
                elif self.foreground_profile is None:
                    empty = Page("No enabled profile", (None,) * PAGE_SIZE)
                    self.device_probe.send_page(empty, 0, 1, ())
                    self.page_transfer_status.setText("No enabled profile is available.")

    def on_profile_auto_switch_changed(self, enabled: bool) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        if enabled == profile.auto_switch:
            return
        if self.device_probe.pending_transfer is not None:
            self.profile_auto_switch.blockSignals(True)
            self.profile_auto_switch.setChecked(profile.auto_switch)
            self.profile_auto_switch.blockSignals(False)
            self.page_transfer_status.setText("Wait for the current page transfer before changing automatic switching.")
            return
        profiles = self.profiles.copy()
        profiles[row] = replace(profile, auto_switch=enabled)
        if not self.persist(profiles, row, preserve_editor=True):
            self.profile_auto_switch.blockSignals(True)
            self.profile_auto_switch.setChecked(profile.auto_switch)
            self.profile_auto_switch.blockSignals(False)

    def move_profile(self, direction: int) -> None:
        row = self.list.currentRow()
        destination = row + direction
        if direction not in (-1, 1) or not 0 <= row < len(self.profiles) or not 0 <= destination < len(self.profiles):
            return
        if self.has_unsaved_profile_edits(self.profiles[row]):
            QMessageBox.warning(self, translate(self, "Profile order"), translate(self, "Save or restore profile edits before reordering."))
            return
        profiles = self.profiles.copy()
        profiles[row], profiles[destination] = profiles[destination], profiles[row]
        self.persist(profiles, destination)

    def on_profile_page_changed(self, page_row: int) -> None:
        self._navigation_override = None
        profile_row = self.list.currentRow()
        if not (0 <= profile_row < len(self.profiles)) or page_row < 0:
            self.render_page_buttons()
            return
        profile = self.profiles[profile_row]
        if profile.selected_page_index == page_row:
            self.render_page_buttons()
            return
        profiles = self.profiles.copy()
        profiles[profile_row] = replace(profile, selected_page_index=page_row)
        try:
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Profile error"), translate(self, str(exc)))
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(profile.selected_page_index)
            self.page_selector.blockSignals(False)
            self.render_page_buttons()
            return
        self.profiles = profiles
        self.render_page_buttons()
        self.update_foreground(follow_editor=False)
        if not self.auto_send_profile.isChecked():
            self._manual_failed_page_key = None
            self.maybe_send_manual_profile()

    def update_home_preview(self) -> None:
        self.home_clock_value.setText(QTime.currentTime().toString("HH:mm"))
        self.home_date_value.setText(QDate.currentDate().toString("yyyy-MM-dd"))

    def render_page_buttons(self) -> None:
        if self._editor_preview_background:
            self._editor_preview_dirty = True
            return
        self._editor_preview_dirty = False
        profile_row, page_row = self.list.currentRow(), self.page_selector.currentIndex()
        self.buttons.clear()
        if profile_row < 0 or page_row < 0:
            for tile in self.grid_tiles:
                tile.setEnabled(False)
            return
        profile = self.profiles[profile_row]
        home = is_home_page(profile, page_row)
        health = is_health_page(profile, page_row)
        reserved = self.is_protected_cache_page(profile, page_row)
        self.health_options_card.setVisible(health)
        self.delete_page_button.setEnabled(
            len(profile.pages) > 1 and not health and not home and not reserved
        )
        self.rename_page_button.setEnabled(not reserved)
        self.add_template_button.setEnabled(not reserved)
        self.home_clock_preview.setVisible(home)
        self.home_volume_preview.setVisible(home)
        self.health_preview.setVisible(health)
        by_id = {button.id: button for button in profile.buttons}
        for index, identifier in enumerate(profile.pages[page_row].slots):
            tile = self.grid_tiles[index]
            tile.setVisible(not health and (not home or index < HOME_SIZE))
            if home and index < HOME_SIZE:
                self.tile_grid.addWidget(tile, index // 2, 3 + index % 2)
            elif not home:
                self.tile_grid.addWidget(tile, index // COLUMNS, index % COLUMNS)
            tile.setEnabled(not health and not reserved)
            tile.setIcon(QIcon())
            if identifier is not None:
                button = by_id[identifier]
                display_name = button.name or (button.description if button.icon == FOLDER_ICON else "") or Path(button.icon).name or "Icon"
                item = QListWidgetItem(display_name)
                item.setData(Qt.ItemDataRole.UserRole, identifier)
                self.buttons.addItem(item)
                label = textwrap.fill(button.name, width=12, max_lines=3, placeholder="…")
                reference, icon_label = button_icon_reference(button)
                tile.setText("" if reference else label.replace("&", "&&"))
                description = f"Position {index + 1}: {display_name} — click to edit, right-click to delete"
                if reference:
                    icon, error = load_icon(reference, self.path.parent, icon_label)
                    tile.setIcon(icon)
                    tile.setIconSize(FOLDER_PREVIEW_ICON_SIZE if reference in LABELLED_ICONS else PREVIEW_ICON_SIZE)
                    if error:
                        description += f"\nIcon: {error}"
                color = button.color
            else:
                tile.setText("")
                description = f"Empty position {index + 1} — click to add a button"
                color = ""
            if reserved:
                description = (f"Position {index + 1}: {display_name} — protected cache page"
                               if identifier is not None else
                               f"Empty position {index + 1} — protected cache page")
            tile.setProperty("tooltipSource", description)
            tile.setToolTip(translate(self, description))
            tile.setAccessibleName(translate(self, description))
            tile.setProperty("tileColor", color)
            tile.setProperty("iconOnly", identifier is not None and not tile.icon().isNull())
            self.style_grid_tile(tile)
        self.update_grid_selection()
        self.update_page_edit_controls()

    def show_tile_context_menu(self, index: int, position: QPoint) -> None:
        row, page_index = self.list.currentRow(), self.page_selector.currentIndex()
        if row < 0 or page_index < 0 or not 0 <= index < PAGE_SIZE:
            return
        profile = self.profiles[row]
        if (self.is_protected_cache_page(profile, page_index) or is_health_page(profile, page_index)
                or (is_home_page(profile, page_index) and index >= HOME_SIZE)):
            return
        identifier = profile.pages[page_index].slots[index]
        if identifier is None:
            return
        self.buttons.setCurrentRow(self.button_list_row(profile, identifier, page_index))
        menu = QMenu(self)
        delete = menu.addAction(translate(self, "Delete button"))
        button = next(item for item in profile.buttons if item.id == identifier)
        clear_layout = menu.addAction(translate(self, "Clear saved window layout...")) if button.action_type == "window_layout" else None
        move = menu.addMenu(translate(self, "Move to page"))
        page_actions = [move.addAction(f"{number + 1}: {page.name}")
                        for number, page in enumerate(profile.pages)]
        copy = menu.addMenu(translate(self, "Copy to page"))
        copy_actions = [copy.addAction(f"{number + 1}: {page.name}")
                        for number, page in enumerate(profile.pages)]
        selected = menu.exec(self.grid_tiles[index].mapToGlobal(position))
        if (selected != delete and selected not in page_actions and selected not in copy_actions
                and (clear_layout is None or selected != clear_layout)):
            return

        def target_unchanged() -> bool:
            current = self.buttons.currentItem()
            return (self.list.currentRow() == row and 0 <= row < len(self.profiles)
                    and self.page_selector.currentIndex() == page_index and self.profiles[row] == profile
                    and current is not None and current.data(Qt.ItemDataRole.UserRole) == identifier)

        if not target_unchanged():
            title = "Delete button" if selected == delete else (
                "Copy button" if selected in copy_actions else "Move button")
            QMessageBox.warning(self, translate(self, title),
                                translate(self, "The profile or page changed; select the button again."))
            return
        if selected in page_actions:
            self.move_button_to_page(page_actions.index(selected))
            return
        if selected in copy_actions:
            self.copy_button_to_page(copy_actions.index(selected), identifier)
            return
        if clear_layout is not None and selected == clear_layout:
            if self._layout_busy == (profile.id, identifier):
                QMessageBox.warning(self, translate(self, "Window layout"), translate(self, "Wait for the current operation to finish."))
                return
            if QMessageBox.question(self, translate(self, "Window layout"), translate(self, "Delete the saved layout for this button?")) != QMessageBox.StandardButton.Yes:
                return
            if not target_unchanged():
                QMessageBox.warning(self, translate(self, "Window layout"), translate(self, "The profile or page changed; select the button again."))
                return
            try:
                delete_layout(self.layout_path, profile.id, identifier)
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, translate(self, "Window layout"), translate(self, str(exc)))
                return
            self._layout_errors.pop((profile.id, identifier), None)
            self.cancel_layout_confirmation()
            self.sync_button_states()
            return
        if QMessageBox.question(self, translate(self, "Delete button"), translate(self, "Delete selected button?")) != QMessageBox.StandardButton.Yes:
            return
        if not target_unchanged():
            QMessageBox.warning(self, translate(self, "Delete button"), translate(self, "The profile or page changed; select the button again."))
            return
        self.update_buttons(tuple(button for button in profile.buttons if button.id != identifier))

    def begin_tile_drag(self, index: int) -> bool:
        row, page_index = self.list.currentRow(), self.page_selector.currentIndex()
        if not self.page_edit_connected() or row < 0 or page_index < 0 or not 0 <= index < PAGE_SIZE:
            return False
        profile = self.profiles[row]
        if (self.is_protected_cache_page(profile, page_index) or is_health_page(profile, page_index)
                or (is_home_page(profile, page_index) and index >= HOME_SIZE)):
            return False
        identifier = profile.pages[page_index].slots[index]
        if identifier is None:
            return False
        self.buttons.setCurrentRow(self.button_list_row(profile, identifier, page_index))
        self.dragged_tile = (row, page_index, index, profile, identifier)
        return True

    def begin_action_drag(self, template: object, *, allow_health_page: bool = False) -> bool:
        row, page_index = self.list.currentRow(), self.page_selector.currentIndex()
        if (not self.page_edit_connected() or not isinstance(template, Button)
                or not 0 <= row < len(self.profiles) or page_index < 0):
            return False
        profile = self.profiles[row]
        if (page_index >= len(profile.pages)
                or (not allow_health_page and
                    (self.is_protected_cache_page(profile, page_index) or is_health_page(profile, page_index)))):
            return False
        self.dragged_action = (row, page_index, profile, template)
        return True

    def can_drop_action(self, source: object, destination: int) -> bool:
        if ((source is not self.action_list and source is not self.footer_action_list)
                or self.dragged_action is None):
            return False
        row, page_index, profile, _ = self.dragged_action
        return (self.list.currentRow() == row and 0 <= row < len(self.profiles)
                and self.profiles[row] == profile and self.page_selector.currentIndex() == page_index
                and not self.is_protected_cache_page(profile, page_index)
                and not is_health_page(profile, page_index)
                and 0 <= destination < (HOME_SIZE if is_home_page(profile, page_index) else PAGE_SIZE))

    def apply_action_to_tile(self, snapshot: tuple[int, int, Profile, Button] | None, destination: int) -> None:
        if snapshot is None:
            return
        row, page_index, profile, template = snapshot

        def unchanged() -> bool:
            return (self.list.currentRow() == row and row < len(self.profiles)
                    and self.profiles[row] == profile and self.page_selector.currentIndex() == page_index
                    and not self.is_protected_cache_page(profile, page_index)
                    and not is_health_page(profile, page_index)
                    and 0 <= destination < (HOME_SIZE if is_home_page(profile, page_index) else PAGE_SIZE))

        if not unchanged():
            QMessageBox.warning(self, translate(self, "Add action"),
                                translate(self, "The profile or page changed; select the position again."))
            return
        old_id = profile.pages[page_index].slots[destination]
        if old_id is not None and QMessageBox.question(
            self, translate(self, "Replace button"), translate(self, "Replace the button in this position?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        if not unchanged():
            QMessageBox.warning(self, translate(self, "Add action"),
                                translate(self, "The profile or page changed; select the position again."))
            return
        dialog = self.create_button_editor(replace(template, id=uuid4().hex), initial_step=1)
        self.localize_dialog(dialog)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if not unchanged():
            QMessageBox.warning(self, translate(self, "Add action"),
                                translate(self, "The profile or page changed; select the position again."))
            return
        button = dialog.value()
        try:
            buttons = tuple(item for item in profile.buttons if item.id != old_id) + (button,)
            updated = arrange_buttons(profile, buttons, page_index, protect_cache_pages=self.cache_pages_protected())
            updated = move_profile_button(updated, button.id, page_index * PAGE_SIZE + destination)
        except ValueError as exc:
            QMessageBox.critical(self, translate(self, "Profile error"), translate(self, str(exc)))
            return
        if self.persist_current_profile(updated):
            self.buttons.setCurrentRow(self.button_list_row(updated, button.id, page_index))

    def end_tile_drag(self) -> None:
        self.dragged_tile = None

    def can_drop_tile(self, source: object, destination: int) -> bool:
        if self.dragged_tile is None:
            return False
        row, page_index, index, profile, _ = self.dragged_tile
        return (source is self.grid_tiles[index] and self.list.currentRow() == row
                and row < len(self.profiles) and self.profiles[row] == profile
                and self.page_selector.currentIndex() == page_index
                and 0 <= destination < (HOME_SIZE if is_home_page(profile, page_index) else PAGE_SIZE))

    def drop_tile(self, destination: int) -> bool:
        if self.dragged_tile is None:
            return False
        _, page_index, _, profile, identifier = self.dragged_tile
        self.buttons.setCurrentRow(self.button_list_row(profile, identifier, page_index))
        return self.move_button(page_index * PAGE_SIZE + destination)

    def style_grid_tile(self, tile: QPushButton) -> None:
        colors = THEME_COLORS[resolved_theme(self.theme)]
        color = tile.property("tileColor") or colors["empty_tile"]
        if tile.property("iconOnly"):
            color = "transparent"
            border = "0"
        else:
            border = f"1px solid {colors['tile_border']}"
        tile.setStyleSheet(
            f"QPushButton {{ background-color: {color}; color: white; border: {border}; "
            "border-radius: 10px; padding: 3px; } "
            f"QPushButton:hover {{ border: 2px solid {colors['focus']}; }} "
            f"QPushButton:checked {{ border: 3px solid {colors['focus']}; }}"
        )

    def update_grid_selection(self) -> None:
        slot = self.selected_button_slot()
        page = self.page_selector.currentIndex()
        for index, tile in enumerate(self.grid_tiles):
            tile.setChecked(slot is not None and slot == page * PAGE_SIZE + index)

    def on_grid_clicked(self, index: int) -> None:
        row, page_index = self.list.currentRow(), self.page_selector.currentIndex()
        if row < 0 or page_index < 0 or not 0 <= index < PAGE_SIZE:
            return
        profile = self.profiles[row]
        if (self.is_protected_cache_page(profile, page_index) or is_health_page(profile, page_index)
                or (is_home_page(profile, page_index) and index >= HOME_SIZE)):
            return
        identifier = profile.pages[page_index].slots[index]
        if identifier is not None:
            self.buttons.setCurrentRow(self.button_list_row(profile, identifier, page_index))
            self.edit_button()
        else:
            dialog = self.create_button_editor(Button(uuid4().hex, ""))
            self.localize_dialog(dialog)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                if self.list.currentRow() != row or self.profiles[row] != profile or self.page_selector.currentIndex() != page_index:
                    QMessageBox.warning(self, translate(self, "Add button"), translate(self, "The profile or page changed; select the position again."))
                else:
                    button = dialog.value()
                    try:
                        updated = arrange_buttons(
                            profile, profile.buttons + (button,), page_index,
                            protect_cache_pages=self.cache_pages_protected(),
                        )
                        updated = move_profile_button(updated, button.id, page_index * PAGE_SIZE + index)
                    except ValueError as exc:
                        QMessageBox.critical(self, translate(self, "Profile error"), translate(self, str(exc)))
                    else:
                        if self.persist_current_profile(updated):
                            self.buttons.setCurrentRow(self.button_list_row(updated, button.id, page_index))
        self.update_grid_selection()

    def persist(self, profiles: list[Profile], row: int, *, preserve_editor: bool = False) -> bool:
        before = {profile.id: (profile.name, profile.enabled, profile.pages, profile.buttons)
                  for profile in self.profiles}
        after = {profile.id: (profile.name, profile.enabled, profile.pages, profile.buttons)
                 for profile in profiles}
        if before != after and not self.require_page_edit_connection():
            return False
        editor_values = (self.name.text(), self.executables.text()) if preserve_editor else None
        try:
            if self.cache_pages_protected():
                validate_reserved_cache_pages(self.profiles, profiles)
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Profile error"), translate(self, str(exc)))
            return False
        self.profiles = profiles
        self.refresh(row)
        if editor_values is not None:
            self.name.setText(editor_values[0])
            self.executables.setText(editor_values[1])
        self.update_foreground(follow_editor=False)
        return True

    def add_profile(self) -> None:
        name, accepted = QInputDialog.getText(self, translate(self, "New profile"), translate(self, "Name"))
        if accepted:
            profile = new_profile(name.strip())
            if profile.name.strip().casefold() == "home":
                profile = add_health_page(migrate_home(profile))
            self.persist(self.profiles + [profile], len(self.profiles))

    def has_unsaved_profile_edits(self, profile: Profile) -> bool:
        return (
            self.name.text() != profile.name
            or self.executables.text() != ", ".join(profile.executables)
        )

    def duplicate_profile(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        profile = self.profiles[row]
        if self.has_unsaved_profile_edits(profile):
            QMessageBox.warning(self, translate(self, "Duplicate profile"), translate(self, "Save or restore profile edits before duplicating."))
            return
        name, accepted = QInputDialog.getText(
            self, translate(self, "Duplicate profile"), translate(self, "Name (executable associations are not copied)"), text=f"{profile.name} copy",
        )
        if accepted:
            duplicate = replace(profile, id=uuid4().hex, name=name.strip(), executables=())
            if duplicate.name.strip().casefold() == "home" and profile.name.strip().casefold() != "home":
                if not any(page.kind == "home" for page in duplicate.pages):
                    duplicate = migrate_home(duplicate)
                if not any(page.kind == "health" for page in duplicate.pages):
                    duplicate = add_health_page(duplicate)
            self.persist(self.profiles + [duplicate], len(self.profiles))

    def save_profile(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        profiles = self.profiles.copy()
        executables = tuple(x.strip() for x in self.executables.text().split(",") if x.strip())
        profiles[row] = replace(profiles[row], name=self.name.text().strip(), executables=executables)
        if (profiles[row].name.strip().casefold() == "home"
                and self.profiles[row].name.strip().casefold() != "home"):
            if not any(page.kind == "home" for page in profiles[row].pages):
                profiles[row] = migrate_home(profiles[row])
            if not any(page.kind == "health" for page in profiles[row].pages):
                profiles[row] = add_health_page(profiles[row])
        self.persist(profiles, row)

    def persist_current_profile(self, profile: Profile) -> bool:
        row = self.list.currentRow()
        if row < 0:
            return False
        profiles = self.profiles.copy()
        profiles[row] = profile
        return self.persist(profiles, row, preserve_editor=True)

    def update_buttons(self, buttons: tuple[Button, ...]) -> bool:
        row = self.list.currentRow()
        if row < 0:
            return False
        try:
            profile = arrange_buttons(
                self.profiles[row], buttons, self.page_selector.currentIndex(),
                protect_cache_pages=self.cache_pages_protected(),
            )
        except ValueError as exc:
            QMessageBox.critical(self, translate(self, "Profile error"), translate(self, str(exc)))
            return False
        return self.persist_current_profile(profile)

    def request_page_name(self, title: str, initial: str = "") -> str | None:
        if not self.require_page_edit_connection():
            return None
        value = initial
        while True:
            value, accepted = QInputDialog.getText(
                self, translate(self, title), translate(self, "Page name"), text=value,
            )
            if not accepted:
                return None
            if self.require_page_edit_connection():
                return value

    def add_page(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        name = self.request_page_name("Add page")
        if name is not None:
            profile = self.profiles[row]
            updated = replace(profile, pages=profile.pages + (Page(name.strip(), (None,) * PAGE_SIZE),))
            if self.persist_current_profile(updated):
                self.page_selector.setCurrentIndex(len(updated.pages) - 1)

    def rename_page(self) -> None:
        row, page_row = self.list.currentRow(), self.page_selector.currentIndex()
        if row < 0 or page_row < 0:
            return
        profile = self.profiles[row]
        if self.is_protected_cache_page(profile, page_row):
            return
        name = self.request_page_name("Rename page", profile.pages[page_row].name)
        if name is not None:
            pages = list(profile.pages)
            pages[page_row] = replace(pages[page_row], name=name.strip())
            self.persist_current_profile(replace(profile, pages=tuple(pages)))

    def delete_page(self) -> None:
        row, page_row = self.list.currentRow(), self.page_selector.currentIndex()
        if row < 0 or page_row < 0:
            return
        profile = self.profiles[row]
        if (len(profile.pages) <= 1 or is_health_page(profile, page_row)
                or is_home_page(profile, page_row) or self.is_protected_cache_page(profile, page_row)):
            return
        removed = {identifier for identifier in profile.pages[page_row].slots if identifier is not None}
        message = f"Delete this page and its {len(removed)} button(s)?"
        if QMessageBox.question(
            self, translate(self, "Delete page"), translate(self, message),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        updated = replace(
            profile,
            buttons=tuple(button for button in profile.buttons if button.id not in removed),
            pages=profile.pages[:page_row] + profile.pages[page_row + 1:],
            selected_page_index=min(page_row, len(profile.pages) - 2),
        )
        if self.persist_current_profile(updated):
            self.page_selector.setCurrentIndex(min(page_row, len(updated.pages) - 1))

    def move_page(self, direction: int) -> None:
        row, page_row = self.list.currentRow(), self.page_selector.currentIndex()
        if not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        target = page_row + direction
        if direction not in (-1, 1) or not 0 <= page_row < len(profile.pages) or not 0 <= target < len(profile.pages):
            return
        self.reorder_page(page_row, target)

    def reorder_page(self, source: int, target: int) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        if not 0 <= source < len(profile.pages) or not 0 <= target < len(profile.pages) or source == target:
            return
        selected_id = profile.pages[profile.selected_page_index].id
        pages = list(profile.pages)
        pages.insert(target, pages.pop(source))
        selected = next(index for index, page in enumerate(pages) if page.id == selected_id)
        self.persist_current_profile(replace(profile, pages=tuple(pages), selected_page_index=selected))

    def selected_button_slot(self) -> int | None:
        profile_row, button_row = self.list.currentRow(), self.buttons.currentRow()
        if profile_row < 0 or button_row < 0:
            return None
        profile = self.profiles[profile_row]
        item = self.buttons.item(button_row)
        identifier = item.data(Qt.ItemDataRole.UserRole)
        return button_slot(profile, identifier)

    @staticmethod
    def button_list_row(profile: Profile, button_id: str, page_index: int) -> int:
        page = profile.pages[page_index]
        try:
            slot = page.slots.index(button_id)
        except ValueError as exc:
            raise ValueError("Button is not assigned to the selected page.") from exc
        return sum(identifier is not None for identifier in page.slots[:slot])

    def update_button_position(self) -> None:
        slot = self.selected_button_slot()
        row, page = self.list.currentRow(), self.page_selector.currentIndex()
        reserved = 0 <= row < len(self.profiles) and self.is_protected_cache_page(self.profiles[row], page)
        self.move_to.setEnabled(self.page_edit_connected() and slot is not None and not reserved)
        self.copy_to.setEnabled(self.page_edit_connected() and slot is not None)
        if slot is not None:
            self.button_position.setText(f"Page {slot // PAGE_SIZE + 1}, position {slot % PAGE_SIZE + 1}")
        else:
            self.button_position.setText("No button selected")
        self.update_grid_selection()

    def move_button(self, destination: int) -> bool:
        profile_row = self.list.currentRow()
        current = self.buttons.currentRow()
        if profile_row < 0 or current < 0:
            return False
        profile = self.profiles[profile_row]
        button_id = self.buttons.item(current).data(Qt.ItemDataRole.UserRole)
        if destination == self.selected_button_slot():
            return True
        try:
            updated = move_profile_button(profile, button_id, destination)
        except ValueError as exc:
            QMessageBox.warning(self, translate(self, "Move button"), translate(self, str(exc)))
            return False
        if self.persist_current_profile(updated):
            page_index = destination // PAGE_SIZE
            self.page_selector.setCurrentIndex(page_index)
            self.buttons.setCurrentRow(self.button_list_row(updated, button_id, page_index))
            return True
        return False

    def move_button_to(self) -> None:
        slot, row = self.selected_button_slot(), self.list.currentRow()
        if slot is None or row < 0:
            return
        profile = self.profiles[row]
        identifier = self.buttons.currentItem().data(Qt.ItemDataRole.UserRole)
        page_index = self.page_selector.currentIndex()
        dialog = MoveButtonDialog(profile, page_index, self)
        self.localize_dialog(dialog)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            current = self.buttons.currentItem()
            if (self.list.currentRow() != row or row >= len(self.profiles) or self.profiles[row] != profile
                    or self.page_selector.currentIndex() != page_index or current is None
                    or current.data(Qt.ItemDataRole.UserRole) != identifier):
                QMessageBox.warning(self, translate(self, "Move button"), translate(self, "The profile or page changed; select the button again."))
                return
            self.move_button_to_page(dialog.destination())

    def move_button_to_page(self, destination_page: int) -> None:
        row = self.list.currentRow()
        if self.selected_button_slot() is None or not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        if not 0 <= destination_page < len(profile.pages):
            QMessageBox.warning(self, translate(self, "Move button"), translate(self, "The selected page no longer exists."))
            return
        if is_health_page(profile, destination_page):
            QMessageBox.warning(self, translate(self, "Move button"), translate(self, "The computer health page cannot contain buttons."))
            return
        limit = HOME_SIZE if is_home_page(profile, destination_page) else PAGE_SIZE
        try:
            free = profile.pages[destination_page].slots[:limit].index(None)
        except ValueError:
            QMessageBox.warning(self, translate(self, "Move button"), translate(self, "The selected page has no free positions."))
            return
        self.move_button(destination_page * PAGE_SIZE + free)

    def copy_button_to(self) -> None:
        slot, row = self.selected_button_slot(), self.list.currentRow()
        if slot is None or row < 0:
            return
        profile = self.profiles[row]
        current = self.buttons.currentItem()
        if current is None:
            return
        identifier = current.data(Qt.ItemDataRole.UserRole)
        page_index = self.page_selector.currentIndex()
        dialog = MoveButtonDialog(profile, page_index, self, "Copy button", profiles=self.profiles)
        self.localize_dialog(dialog)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            current = self.buttons.currentItem()
            if (self.list.currentRow() != row or row >= len(self.profiles) or self.profiles[row] != profile
                    or self.page_selector.currentIndex() != page_index or current is None
                    or current.data(Qt.ItemDataRole.UserRole) != identifier):
                QMessageBox.warning(self, translate(self, "Copy button"),
                                    translate(self, "The profile or page changed; select the button again."))
                return
            try:
                target_profile_id, target_page_id = dialog.destination_target()
            except ValueError as exc:
                QMessageBox.warning(self, translate(self, "Copy button"), translate(self, str(exc)))
                return
            self.copy_button_to_target(target_profile_id, target_page_id, identifier)

    def copy_button_to_page(self, destination_page: int, button_id: str | None = None) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.profiles):
            return
        profile = self.profiles[row]
        if button_id is None:
            current = self.buttons.currentItem()
            if current is None:
                return
            button_id = current.data(Qt.ItemDataRole.UserRole)
        if not 0 <= destination_page < len(profile.pages):
            QMessageBox.warning(self, translate(self, "Copy button"), translate(self, "The selected page no longer exists."))
            return
        current = self.buttons.currentItem()
        identifier = button_id if button_id is not None else (
            current.data(Qt.ItemDataRole.UserRole) if current is not None else None
        )
        if not isinstance(identifier, str):
            return
        self.copy_button_to_target(profile.id, profile.pages[destination_page].id, identifier)

    def copy_button_to_target(self, destination_profile_id: str, destination_page_id: str, button_id: str) -> None:
        source_row = self.list.currentRow()
        if not 0 <= source_row < len(self.profiles):
            return
        source = self.profiles[source_row]
        destination_row = next(
            (index for index, profile in enumerate(self.profiles) if profile.id == destination_profile_id), -1,
        )
        if destination_row < 0:
            QMessageBox.warning(self, translate(self, "Copy button"), translate(self, "The selected profile no longer exists."))
            return
        destination = self.profiles[destination_row]
        if not destination.enabled:
            QMessageBox.warning(self, translate(self, "Copy button"), translate(self, "The selected profile is disabled."))
            return
        try:
            updated, copied_id = copy_button_between_profiles(
                source, button_id, destination, destination_page_id,
            )
        except ValueError as exc:
            QMessageBox.warning(self, translate(self, "Copy button"), translate(self, str(exc)))
            return
        profiles = self.profiles.copy()
        profiles[destination_row] = updated
        if self.persist(profiles, destination_row):
            page_index = next(index for index, page in enumerate(updated.pages) if page.id == destination_page_id)
            self.page_selector.setCurrentIndex(page_index)
            self.buttons.setCurrentRow(self.button_list_row(updated, copied_id, page_index))

    def edit_button(self) -> None:
        row, button_row = self.list.currentRow(), self.buttons.currentRow()
        if row < 0 or button_row < 0:
            return
        profile = self.profiles[row]
        identifier = self.buttons.item(button_row).data(Qt.ItemDataRole.UserRole)
        buttons = list(profile.buttons)
        target = next(index for index, button in enumerate(buttons) if button.id == identifier)
        dialog = self.create_button_editor(buttons[target])
        self.localize_dialog(dialog)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if (
                self.list.currentRow() != row or self.profiles[row] != profile or self.buttons.currentItem() is None
                or self.buttons.currentItem().data(Qt.ItemDataRole.UserRole) != identifier
            ):
                QMessageBox.warning(self, translate(self, "Edit button"), translate(self, "The profile or selection changed; select the button again."))
                return
            buttons[target] = dialog.value()
            page_index = self.page_selector.currentIndex()
            if self.update_buttons(tuple(buttons)):
                self.buttons.setCurrentRow(self.button_list_row(self.profiles[row], identifier, page_index))

    def add_template(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        preset, accepted = QInputDialog.getItem(
            self, translate(self, "Add button template"),
            translate(self, "Choose a template. Only labels will be added; actions are not configured."),
            list(PRESETS), editable=False,
        )
        if not accepted:
            return
        profile = self.profiles[row]
        updated = append_preset(profile.buttons, preset)
        if len(updated) == len(profile.buttons):
            QMessageBox.information(self, translate(self, "Button template"), translate(self, "All template labels already exist."))
            return
        additions = updated[len(profile.buttons):]
        self.update_buttons(profile.buttons + additions)

    def preview_profile(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            ProfilePreview(
                self.profiles[row], self, icon_base=self.path.parent, initial_page=self.page_selector.currentIndex()
            ).exec()

    def delete_profile(self) -> None:
        row = self.list.currentRow()
        if row < 0:
            return
        if QMessageBox.question(self, translate(self, "Delete profile"), translate(self, "Delete selected profile?")) == QMessageBox.StandardButton.Yes:
            self.persist(self.profiles[:row] + self.profiles[row + 1:], max(0, row - 1))

    def import_profiles(self) -> None:
        if not self.require_page_edit_connection():
            return
        filename, _ = QFileDialog.getOpenFileName(self, translate(self, "Import profiles"), "", translate(self, "JSON (*.json)"))
        if not filename:
            return
        if QMessageBox.question(
            self, translate(self, "Import profiles"),
            translate(self, "Replace all current profiles? Imported profiles may contain shortcuts, macros or script paths."),
        ) != QMessageBox.StandardButton.Yes:
            return
        if not self.require_page_edit_connection():
            return
        self.enable_actions.setChecked(False)
        if self.enable_actions.isChecked():
            return
        try:
            profiles = decode(Path(filename).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            QMessageBox.critical(self, translate(self, "Import error"), translate(self, str(exc)))
            return
        self.persist(profiles, 0)

    def export_profiles(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, translate(self, "Export profiles"), "profiles.json", translate(self, "JSON (*.json)"))
        if filename:
            try:
                save(Path(filename), self.profiles)
            except (OSError, ValueError) as exc:
                QMessageBox.critical(self, translate(self, "Export error"), translate(self, str(exc)))

    def resolve_foreground_profile(self, executable: str | None) -> tuple[Profile | None, Profile | None]:
        matched = match_profile(self.profiles, executable) if executable else None
        defaults = [item for item in self.profiles if item.enabled and item.name.strip().casefold() == "home"]
        return matched, matched if matched is not None else (defaults[0] if len(defaults) == 1 else None)

    def update_foreground(self, *, follow_editor: bool = True) -> None:
        try:
            executable = foreground_executable()
        except OSError as exc:
            self.foreground.setText(f"Foreground unavailable: {exc}")
            return
        matched, profile = self.resolve_foreground_profile(executable)
        if self._navigation_override is not None:
            target_id, foreground_id = self._navigation_override
            current_id = profile.id if profile is not None else None
            if ((self.auto_send_profile.isChecked() and current_id != foreground_id)
                    or not any(item.id == target_id and item.enabled for item in self.profiles)):
                self._navigation_override = None
        page_index = profile.selected_page_index if profile is not None else 0
        page_key = display_page_key(profile, page_index) if profile is not None else None
        if page_key != self._foreground_page_key:
            self._auto_failed_page_key = None
        self.foreground_profile = profile
        self._foreground_page_key = page_key
        status = f"Foreground: {executable or 'none'} — profile: {profile.name if profile else 'none'}"
        if matched is None:
            status += (
                " — fallback" if profile is not None else
                " — Home fallback unavailable: exactly one profile must be named Home"
            )
        editor_profile = profile if executable and executable.casefold() == "explorer.exe" else matched
        row = self.list.currentRow()
        if (follow_editor and self.auto_send_profile.isChecked() and editor_profile is not None
                and editor_profile.auto_switch
                and (row < 0 or self.profiles[row].id != editor_profile.id)):
            if QApplication.activeModalWidget() is not None:
                status += " — editor unchanged while dialog is open"
            elif 0 <= row < len(self.profiles) and self.has_unsaved_profile_edits(self.profiles[row]):
                status += " — editor unchanged due to unsaved changes"
            else:
                target = next(i for i, candidate in enumerate(self.profiles) if candidate.id == editor_profile.id)
                self.list.setCurrentRow(target)
        self.foreground.setText(status)
        self.maybe_auto_send_foreground_profile()

    def connect_usb(self) -> None:
        dialog = SerialPortDialog(self)
        self.localize_dialog(dialog)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.auto_usb_paused = True
            self.manual_usb_port = dialog.selected_port()
            self.page_transfer_status.setText("Profile page display: waiting for firmware capability")
            self.device_probe.open(self.manual_usb_port)
            self.update_page_send_enabled()

    def disconnect_usb(self) -> None:
        self.auto_usb_paused = True
        self.manual_usb_port = None
        self.device_probe.close()
        self.status.setText("Device: not connected")
        self.request_firmware_timing_button.setEnabled(False)
        self.update_page_send_enabled()

    def request_firmware_timing_dump(self) -> None:
        if self.device_probe.request_firmware_timing_dump():
            self.navigation_dump = NavigationDumpCapture()
            if "diagnostic-dump-v2" not in self.device_probe.capabilities:
                self.firmware_dump_transfer = "unverified"
            self.firmware_timing_status.setText("Firmware timing dump requested.")

    def report_firmware_dump_status(self, status: str, reason: str) -> None:
        self.firmware_dump_transfer = status
        if status == "incomplete":
            self.record_firmware_timing_line(f"FIRMWARE_DUMP_ERROR: {reason}")
            self.firmware_timing_status.setText(f"Firmware diagnostic transfer incomplete: {reason}")
        elif status == "complete":
            self.firmware_timing_status.setText("Firmware diagnostic transfer complete.")

    def record_firmware_timing_line(self, line: str) -> None:
        self.navigation_dump.consume(line)
        if len(self.firmware_timing_lines) == _MAX_FIRMWARE_TIMING_LINES:
            self.firmware_timing_lines.popleft()
            self.firmware_timing_dropped += 1
        self.firmware_timing_lines.append(line)
        count = f"Firmware timing messages captured: {len(self.firmware_timing_lines)}"
        if self.firmware_timing_dropped:
            count += f" (older dropped: {self.firmware_timing_dropped})"
        if self.navigation_dump.status in ("incomplete", "invalid"):
            count += " - navigation dump incomplete"
        self.firmware_timing_status.setText(count)
        self.save_firmware_timing_button.setEnabled(True)

    def show_device_routes(self) -> None:
        if self.local_cache_navigation is not None:
            self.local_cache_navigation.request_status()

    def save_firmware_timing_log(self) -> None:
        if not self.firmware_timing_lines:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self,
            translate(self, "Save firmware timing log"),
            "DreamPad-firmware-timing.log",
            translate(self, "Text files (*.log *.txt)"),
        )
        if not filename:
            return
        contents = (
            "# DreamApp firmware timing capture\n"
            f"# Lines retained: {len(self.firmware_timing_lines)}\n"
            f"# Older lines dropped: {self.firmware_timing_dropped}\n"
            f"# Navigation dump: {self.navigation_dump.status if not self.firmware_timing_dropped else 'incomplete'}\n"
            f"# Latest diagnostic transfer: {self.firmware_dump_transfer if not self.firmware_timing_dropped and self.firmware_dump_transfer != 'receiving' else 'incomplete'}\n"
            + "\n".join(self.firmware_timing_lines)
            + "\n"
        )
        try:
            Path(filename).write_text(contents, encoding="utf-8")
        except OSError as exc:
            QMessageBox.critical(
                self, translate(self, "Export error"),
                translate(self, f"Cannot save firmware timing log: {exc}"),
            )
            return
        self.firmware_timing_status.setText(f"Firmware timing log saved: {filename}")

    def on_usb_connected(self, name: str) -> None:
        if self.manual_usb_port != name:
            return
        self.manual_usb_port = None
        matches = [port for port in QSerialPortInfo.availablePorts() if port.portName() == name]
        identity = usb_identity(matches[0]) if len(matches) == 1 else None
        if identity is None:
            self.status.setText(f"Device: connected on {name}; USB identity unavailable for automatic reconnection")
            return
        try:
            save_usb_identity(self.theme_path, identity)
        except OSError as exc:
            self.status.setText(f"Device: connected on {name}; cannot save USB identity: {exc}")
            return
        self.remembered_usb = identity
        self.auto_usb_paused = False

    def try_auto_connect_usb(self) -> None:
        if self.auto_usb_paused:
            return
        matches = [
            port for port in QSerialPortInfo.availablePorts()
            if self.remembered_usb is not None and usb_identity(port) == self.remembered_usb
        ]
        if len(matches) > 1:
            self.status.setText("Device: multiple ports match the remembered USB device; select one manually")
        elif len(matches) == 1:
            if self.device_probe.port.isOpen():
                return
            self.manual_usb_port = None
            self.page_transfer_status.setText("Profile page display: waiting for firmware capability")
            self.device_probe.open(matches[0].portName())
            self.update_page_send_enabled()
        elif self.status.source_text.startswith("Device: multiple ports match"):
            self.status.setText("Device: waiting for remembered USB device")

    def update_page_send_enabled(self, _capabilities: object = None) -> None:
        from .bitmap_boot_probe import BitmapBootProbe

        if hasattr(self, "footer_editor") and hasattr(self, "grid_tiles"):
            self.update_page_edit_controls()
        enabled = (
            self.device_probe.port.isOpen()
            and self.device_probe.connected
            and "page-v1" in self.device_probe.capabilities
            and (not isinstance(self.device_probe, BitmapBootProbe)
                 or not self.device_probe.bitmap_capability_seen or self.device_probe.bitmap_ready)
        )
        self.send_page_button.setEnabled(enabled)
        brightness_available = enabled and "display-dim-v1" in self.device_probe.capabilities
        self.display_brightness.setEnabled(brightness_available)
        self.display_brightness_apply.setEnabled(brightness_available)
        if not brightness_available:
            self._display_brightness_dirty = False
        page_display_available = not self.device_probe.connected or "page-display-v1" in self.device_probe.capabilities
        self.page_display_selector.setEnabled(page_display_available)
        self.page_display_selector.setToolTip("" if page_display_available else
                                              translate(self, "Device page display requires newer firmware."))
        clock_size_available = not self.device_probe.connected or "header-clock-size-v1" in self.device_probe.capabilities
        self.header_clock_size_selector.setEnabled(clock_size_available)
        self.header_clock_size_selector.setToolTip("" if clock_size_available else
                                                   translate(self, "Header clock size requires newer firmware."))
        device_health_available = (not self.device_probe.connected or
                                   "device-health-v1" in self.device_probe.capabilities)
        for checkbox in self.device_health_options.values():
            checkbox.setEnabled(device_health_available)
            checkbox.setToolTip("" if device_health_available else
                                translate(self, "Device health requires newer firmware."))
        actions_available = enabled and "tile-press-v1" in self.device_probe.capabilities
        self.enable_actions.setEnabled(actions_available)
        self.show_routes_button.setEnabled(
            self.local_cache_navigation is not None and self.device_probe.port.isOpen()
            and self.device_probe.connected and "local-cache-status-v1" in self.device_probe.capabilities
        )
        self.update_action_indicator()
        self.update_actions_tooltip()
        self.sync_footer_navigation()
        self._sync_adaptive_cache_runtime()
        if enabled:
            self.maybe_auto_send_foreground_profile()
            self.maybe_send_manual_profile()
            self.refresh_icon_theme()
            self.refresh_integration_icons()
            self.sync_button_states()
            self.sync_profile_meta()
            if self._profile_list_deferred is not None and self.device_probe.pending is None:
                transfer, offset = self._profile_list_deferred
                self._profile_list_deferred = None
                self.on_profile_list_requested(transfer, offset)
            if self._page_list_deferred is not None and self.device_probe.pending is None:
                transfer, offset = self._page_list_deferred
                self._page_list_deferred = None
                self.on_page_list_requested(transfer, offset)
        else:
            self.health_sampler.stop()
            self._navigation_override = None
            self._auto_failed_page_key = None
            self._displayed_page = None
            self._manual_failed_page_key = None
            self._profile_list_deferred = None
            self._profile_menu_snapshot = None
            self._page_list_deferred = None
            self._page_menu_snapshot = None
            self.button_event_status.setText("Device button: unavailable")

    def sync_footer_navigation(self) -> None:
        if not hasattr(self, "footer_navigation"):
            return
        buttons: list[FooterButton] = []
        for config in self.footer_navigation:
            label, icon, enabled = self.footer_button_details(config)
            while len(label.encode("utf-8")) > 64:
                label = label[:-1]
            buttons.append(FooterButton(label, icon, enabled))
        self.refresh_footer_editor()
        self.device_probe.set_footer_navigation((buttons[0], buttons[1]))

    def _is_page_displayed(self, profile: Profile, page_index: int) -> bool:
        displayed = self._displayed_page
        return (
            self.device_probe.port.isOpen() and self.device_probe.connected
            and self.device_probe.pending_transfer is None and displayed is not None
            and displayed[1] == display_page_key(profile, page_index)
            and displayed[2] == len(profile.pages)
        )

    def on_bitmap_footer_requested(self, transfer_id: str, revision: str, slot: int) -> None:
        displayed = self._displayed_page
        if displayed is None or displayed[0] != transfer_id or self.bitmap_bootstrap is None:
            self.page_transfer_status.setText("Ignored stale cached footer request.")
            return
        profile = next((item for item in self.profiles if item.id == displayed[1][0]), None)
        index = displayed[1][1]
        try:
            binding = self.bitmap_bootstrap.slot_for(profile, index) if profile and index < len(profile.pages) else None
        except (ValueError, KeyError) as exc:
            self.page_transfer_status.setText(f"Cannot validate cached footer: {exc}")
            return
        if binding is None or binding[1].footer_revision != revision or not 0 <= slot < 2:
            self.page_transfer_status.setText("Cached footer configuration is unavailable or stale.")
            return
        self.on_footer_navigation_requested(transfer_id, slot, config_override=binding[1].footer[slot])

    def on_footer_navigation_requested(
        self, transfer_id: str, slot: int, *, config_override: FooterNavigationConfig | None = None,
    ) -> None:
        displayed = self._displayed_page
        if (displayed is None or transfer_id != displayed[0] or self.device_probe.pending_transfer is not None
                or not 0 <= slot < 2):
            self.page_transfer_status.setText("Ignored stale or invalid footer navigation request.")
            return
        config = config_override if config_override is not None else self.footer_navigation[slot]
        if config.button is not None:
            _, page_key, page_count = displayed
            profile_id, page_index = page_key[:2]
            profile = next((item for item in self.profiles if item.id == profile_id), None)
            if (profile is None or not profile.enabled or len(profile.pages) != page_count
                    or page_index >= len(profile.pages) or display_page_key(profile, page_index) != page_key):
                self.button_event_status.setText("Device button: displayed profile changed; send the page again")
                return
            self.execute_device_button(
                profile, config.button, transfer_id, required_capability="footer-nav-v1",
            )
            return
        row = next((index for index, profile in enumerate(self.profiles)
                    if profile.id == config.target_profile_id and profile.enabled), -1)
        if row < 0:
            self.page_transfer_status.setText("The selected footer navigation profile is unavailable.")
            return
        profile = self.profiles[row]
        page_index = next((index for index, page in enumerate(profile.pages)
                           if page.id == config.target_page_id), -1)
        if page_index < 0:
            self.page_transfer_status.setText("The selected footer navigation page is unavailable.")
            return
        already_displayed = self._is_page_displayed(profile, page_index)
        profiles = self.profiles.copy()
        profiles[row] = replace(profile, selected_page_index=page_index)
        try:
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            self.page_transfer_status.setText(f"Cannot save footer navigation target: {exc}")
            return
        self.profiles = profiles
        profile = profiles[row]
        if self.list.currentRow() == row:
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(page_index)
            self.page_selector.blockSignals(False)
        foreground_id = self.foreground_profile.id if self.foreground_profile is not None else None
        self._navigation_override = (profile.id, foreground_id)
        if already_displayed:
            self.page_transfer_status.setText("The target page is already displayed.")
            return
        self.page_transfer_status.setText(f"Sending {profile.name} page {page_index + 1}...")
        self.send_profile_page(profile, page_index)
        if self.list.currentRow() == row:
            self.render_page_buttons()
        if self.device_probe.pending_transfer is None:
            self._navigation_override = None
            self.page_transfer_status.setText("Cannot send the selected footer navigation target.")

    def on_display_brightness_changed(self, value: int) -> None:
        if self._display_brightness_dirty and value != self.display_brightness.value():
            return
        if not self.display_brightness.isSliderDown():
            self.display_brightness.blockSignals(True)
            self.display_brightness.setValue(value)
            self.display_brightness.blockSignals(False)
            self.display_brightness_value.setText(f"{value}%")
            self._display_brightness_dirty = False

    def on_display_brightness_edited(self, _value: int) -> None:
        self._display_brightness_dirty = True

    def send_selected_page(self) -> None:
        profile_row = self.list.currentRow()
        page_row = self.page_selector.currentIndex()
        if not (0 <= profile_row < len(self.profiles)):
            self.page_transfer_status.setText("Select a profile and page before sending.")
            return
        profile = self.profiles[profile_row]
        if not profile.enabled:
            self.page_transfer_status.setText("The selected profile is disabled.")
            return
        if not 0 <= page_row < len(profile.pages):
            self.page_transfer_status.setText("Select a profile and page before sending.")
            return
        if self.device_probe.pending_transfer is not None:
            self.page_transfer_status.setText("Wait for the current page transfer to finish.")
            return
        if self.auto_send_profile.isChecked():
            try:
                _, active = self.resolve_foreground_profile(foreground_executable())
            except OSError as exc:
                self.page_transfer_status.setText(f"Cannot check foreground application: {exc}")
                return
            self._navigation_override = (profile.id, active.id if active is not None else None)
        else:
            self._navigation_override = None
        self.page_transfer_status.setText("Sending page labels, colors and icons...")
        self.send_profile_page(profile, page_row)
        if (self.device_probe.pending_transfer is None and self.auto_send_profile.isChecked()
                and (self.local_cache_navigation is None or self.local_cache_navigation.deferred is None)):
            self._navigation_override = None

    def send_profile_page(self, profile: Profile, page_index: int) -> None:
        if not profile.enabled or not any(item.id == profile.id and item.enabled for item in self.profiles):
            self.page_transfer_status.setText("The selected profile is disabled or no longer exists.")
            return
        if self.local_cache_navigation is not None and self.local_cache_navigation.defer_page(profile, page_index):
            return
        self.health_sampler.stop()
        self._profile_menu_snapshot = None
        self._profile_list_deferred = None
        self._page_menu_snapshot = None
        self._page_list_deferred = None
        from .bitmap_boot_probe import BitmapBootProbe

        if (isinstance(self.device_probe, BitmapBootProbe) and self.device_probe.bitmap_capability_seen
                and is_reserved_cache_page(profile, page_index)):
            try:
                binding = self.bitmap_bootstrap.slot_for(profile, page_index) if self.bitmap_bootstrap else None
            except (ValueError, KeyError) as exc:
                self.page_transfer_status.setText(f"Cannot display cached page: {exc}")
                return
            if binding is None or not self.device_probe.send_bitmap_page(
                    binding[0], binding[1].key, binding[1].footer_revision, page_index, len(profile.pages)):
                self.page_transfer_status.setText("Cached page is unavailable or the device is busy.")
                return
            pending = self.device_probe.pending_transfer
            if pending is None:
                self.page_transfer_status.setText("Cached page transfer did not start.")
                return
            transfer_id, _ = pending
            self._pending_display_page = (transfer_id, display_page_key(profile, page_index), len(profile.pages))
            self._pending_default_icon_fallback = False
            return
        try:
            buttons = self.device_page_buttons(profile, page_index)
        except (OSError, ValueError) as exc:
            self.page_transfer_status.setText(f"Cannot prepare page: {exc}")
            return
        page = profile.pages[page_index]
        home = is_home_page(profile, page_index)
        prepared = None
        if self.adaptive_cache_runtime is not None:
            prepared = self.adaptive_cache_runtime.prefetch.prepared_page_for(
                page, page_index, len(profile.pages), buttons, home=home,
            )
        from .experimental_pin_probe import ExperimentalPinProbe

        sent_prepared = (
            prepared is not None and isinstance(self.device_probe, ExperimentalPinProbe)
            and self.device_probe.send_prepared_page(
                page, page_index, len(profile.pages), buttons, prepared, home=home,
            )
        )
        if not sent_prepared:
            self.device_probe.send_page(page, page_index, len(profile.pages), buttons, home=home)
        if self.device_probe.pending_transfer is not None:
            transfer_id, _ = self.device_probe.pending_transfer
            self._pending_display_page = (transfer_id, display_page_key(profile, page_index), len(profile.pages))
            present = set(profile.pages[page_index].slots)
            self._pending_default_icon_fallback = any(
                button.id in present and button.name.strip() and not button.icon.strip()
                and button.action_type in DEFAULT_ACTION_ICONS for button in buttons
            )

    def device_page_buttons(self, profile: Profile, page_index: int) -> tuple[Button, ...]:
        present = set(profile.pages[page_index].slots)
        buttons = []
        for button in profile.buttons:
            integration_text = ""
            if (button.id in present and button.action_type == "integration"
                    and not ("cache-routes-v1" in self.device_probe.capabilities
                             and (profile.id, button.id) in self._integration_jobs)):
                session = self._integration_session_states.get((profile.id, button.id))
                if session and session[0] != button.script_path:
                    session = None
                text = session[4] if session else load_integration_text(self.integration_path, profile.id, button.id)
                integration_text = text
                if text:
                    button = replace(button, name=text, icon="")
                else:
                    icon = session[3] if session else load_integration_icon(self.integration_path, profile.id, button.id)
                    if icon:
                        button = replace(button, name="", icon=icon)
            if (button.id in present and not button.icon.strip()
                    and not integration_text
                    and {"icon-raw-v1", "icon-fit-v1", "page-flow-v1"}.issubset(self.device_probe.capabilities)):
                icon = default_action_icon(button)
                if icon:
                    button = replace(button, icon=icon)
            buttons.append(button)
        return tuple(buttons)

    def refresh_integration_icons(self) -> None:
        if not self._integration_icon_dirty or self.device_probe.pending_transfer is not None:
            return
        displayed = self._displayed_page
        dirty = self._integration_icon_dirty
        self._integration_icon_dirty = set()
        if displayed is None:
            return
        page_key = displayed[1]
        profile = next((item for item in self.profiles if item.id == page_key[0]), None)
        if (profile is None or not profile.enabled or page_key[1] >= len(profile.pages)
                or display_page_key(profile, page_key[1]) != page_key):
            return
        if any((profile.id, identifier) in dirty for identifier in profile.pages[page_key[1]].slots if identifier):
            self.send_profile_page(profile, page_key[1])

    def on_device_page_requested(self, transfer_id: str, page_index: int, *, direct: bool = False) -> None:
        started_ns = time.perf_counter_ns()
        try:
            self._handle_device_page_requested(transfer_id, page_index, direct=direct)
        finally:
            _logger.info(
                "DREAMPAD_PERF event=page_request_callback received_ns=%d duration_us=%d "
                "source_transfer=%s page_index=%d direct=%d",
                started_ns, (time.perf_counter_ns() - started_ns) // 1000, transfer_id, page_index, int(direct),
            )

    def _handle_device_page_requested(
        self, transfer_id: str, page_index: int, *, direct: bool = False,
        local_transfer: str | None = None, defer_local_effects: bool = False,
    ) -> bool:
        displayed = self._displayed_page
        if displayed is None or transfer_id != displayed[0] or self.device_probe.pending_transfer is not None:
            self.page_transfer_status.setText("Ignored stale or busy device page request.")
            return False
        _, page_key, page_count = displayed
        profile_id, current_index = page_key[:2]
        row = next((i for i, profile in enumerate(self.profiles) if profile.id == profile_id), -1)
        if row < 0:
            self.page_transfer_status.setText("The displayed profile no longer exists.")
            return False
        profile = self.profiles[row]
        if (not profile.enabled or len(profile.pages) != page_count or current_index >= len(profile.pages)
                or display_page_key(profile, current_index) != page_key):
            self.page_transfer_status.setText("Displayed profile changed; send it again before navigating.")
            return False
        if not 0 <= page_index < len(profile.pages) or (not direct and abs(page_index - current_index) != 1):
            self.page_transfer_status.setText("Ignored invalid device page request.")
            return False
        if page_index == current_index:
            return False
        if (self.auto_send_profile.isChecked() and self.foreground_profile is not None
                and self.foreground_profile.id != profile_id
                and (self._navigation_override is None or self._navigation_override[0] != profile_id)):
            self.page_transfer_status.setText("Ignored request for an inactive profile.")
            return False
        profiles = self.profiles.copy()
        profiles[row] = replace(profile, selected_page_index=page_index)
        try:
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            self.page_transfer_status.setText(f"Cannot save device page selection: {exc}")
            return False
        self.profiles = profiles
        profile = profiles[row]
        if self.list.currentRow() == row:
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(page_index)
            self.page_selector.blockSignals(False)
        if self.foreground_profile is not None and self.foreground_profile.id == profile_id:
            self.foreground_profile = profile
            self._foreground_page_key = display_page_key(profile, page_index)
            self._auto_failed_page_key = None
            if self.auto_send_profile.isChecked():
                self._auto_pending_page_key = self._foreground_page_key
        if local_transfer is None:
            self.page_transfer_status.setText(f"Sending requested page {page_index + 1}...")
            self.send_profile_page(profile, page_index)
        else:
            self._pending_display_page = (
                local_transfer, display_page_key(profile, page_index), len(profile.pages),
            )
            if defer_local_effects:
                self._displayed_page = self._pending_display_page
                self._pending_display_page = None
            else:
                self.on_page_sent(f"Local page {page_index + 1} displayed.")
        if self.list.currentRow() == row:
            self.render_page_buttons()
        return True

    def apply_local_page(self, profile_id: str, page_id: str, page_index: int, transfer: str) -> None:
        displayed = self._displayed_page
        profile = next((item for item in self.profiles if item.id == profile_id), None)
        if (displayed is None or self._pending_display_page is not None
                or displayed[1][0] != profile_id or profile is None
                or not 0 <= page_index < len(profile.pages) or profile.pages[page_index].id != page_id
                or len(transfer) != 32 or any(ch not in "0123456789abcdef" for ch in transfer)):
            raise ValueError("Local page does not match the displayed profile")
        if not self._handle_device_page_requested(
            displayed[0], page_index, direct=True, local_transfer=transfer,
        ):
            raise ValueError(self.page_transfer_status.text())

    def apply_local_cache_target(
        self, source_transfer: str, profile_id: str, page_index: int, transfer: str, action: str,
    ) -> bool:
        displayed = self._displayed_page
        row = next((i for i, profile in enumerate(self.profiles) if profile.id == profile_id and profile.enabled), -1)
        if (displayed is None or displayed[0] != source_transfer or self.device_probe.pending_transfer is not None
                or row < 0 or not 0 <= page_index < len(self.profiles[row].pages)):
            self.page_transfer_status.setText("Ignored stale local navigation target.")
            return False
        profile = self.profiles[row]
        current = self.list.currentRow()
        unsaved = 0 <= current < len(self.profiles) and self.has_unsaved_profile_edits(self.profiles[current])
        footer_button = (
            action in ("footer0", "footer1")
            and self.footer_navigation[int(action[-1])].button is not None
        )
        button_navigation = action.startswith("tile") or footer_button
        profile_navigation = action.startswith("prof")
        if button_navigation and QApplication.activeModalWidget() is not None:
            self.button_event_status.setText("Device button: navigation blocked while a dialog is open")
            return False
        if (button_navigation and not self.auto_send_profile.isChecked()
                and current != row and unsaved):
            self.button_event_status.setText("Device button: save or restore profile edits before switching profiles")
            return False
        if profile_navigation and current != row and unsaved:
            self.page_transfer_status.setText("Save or restore profile edits before switching profiles.")
            return False
        if profile_navigation and current == row and not self.auto_send_profile.isChecked():
            return False
        profile_active = None
        if profile_navigation and self.auto_send_profile.isChecked():
            try:
                _, profile_active = self.resolve_foreground_profile(foreground_executable())
            except OSError as exc:
                self.page_transfer_status.setText(f"Cannot check foreground application: {exc}")
                return False
        profiles = self.profiles.copy()
        profiles[row] = replace(profile, selected_page_index=page_index)
        try:
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            self.page_transfer_status.setText(f"Cannot save local navigation target: {exc}")
            return False
        self.profiles = profiles
        profile = profiles[row]
        if (action == "home" or button_navigation) and self.foreground_profile is not None:
            if self.foreground_profile.id == profile.id:
                self.foreground_profile = profile
                self._foreground_page_key = display_page_key(profile, page_index)
        self._displayed_page = (transfer, display_page_key(profile, page_index), len(profile.pages))
        self._profile_menu_snapshot = None
        self._page_menu_snapshot = None
        if action == "home":
            if self.auto_send_profile.isChecked() or unsaved:
                active = self.foreground_profile
                if self.auto_send_profile.isChecked():
                    try:
                        _, active = self.resolve_foreground_profile(foreground_executable())
                    except OSError as exc:
                        self.foreground.setText(f"Foreground unavailable: {exc}")
                self._navigation_override = (profile.id, active.id if active is not None else None)
            elif current != row:
                self.list.setCurrentRow(row)
        elif action in ("footer0", "footer1") and not footer_button:
            active = self.foreground_profile
            self._navigation_override = (profile.id, active.id if active is not None else None)
        elif button_navigation:
            self.cancel_layout_confirmation()
            if self.auto_send_profile.isChecked():
                active = self.foreground_profile
                self._navigation_override = (profile.id, active.id if active is not None else None)
            elif current != row:
                self.list.setCurrentRow(row)
            self.button_event_status.setText(
                f"Device button: opening {profile.name} — {profile.pages[page_index].name}"
            )
        elif profile_navigation:
            if self.auto_send_profile.isChecked():
                self._navigation_override = (
                    profile.id, profile_active.id if profile_active is not None else None,
                )
            if current != row:
                self.list.setCurrentRow(row)
        if self.list.currentRow() == row:
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(page_index)
            self.page_selector.blockSignals(False)
            self.render_page_buttons()
        return True

    def select_local_bitmap_page(self, profile_id: str, page_id: str, page_index: int) -> Profile:
        row = next((i for i, profile in enumerate(self.profiles) if profile.id == profile_id), -1)
        if row < 0:
            raise ValueError("Locally displayed bitmap profile no longer exists.")
        profile = self.profiles[row]
        if (not profile.enabled or not 0 <= page_index < len(profile.pages)
                or profile.pages[page_index].id != page_id):
            raise ValueError("Locally displayed bitmap no longer matches the profile.")
        if profile.selected_page_index != page_index:
            profiles = self.profiles.copy()
            profiles[row] = replace(profile, selected_page_index=page_index)
            save(self.path, profiles)
            self.profiles = profiles
            profile = profiles[row]
        if self.list.currentRow() == row:
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(page_index)
            self.page_selector.blockSignals(False)
        if self.foreground_profile is not None and self.foreground_profile.id == profile_id:
            self.foreground_profile = profile
            self._foreground_page_key = display_page_key(profile, page_index)
            self._auto_failed_page_key = None
            if self.auto_send_profile.isChecked():
                self._auto_pending_page_key = self._foreground_page_key
        foreground_id = self.foreground_profile.id if self.foreground_profile is not None else None
        self._navigation_override = (profile_id, foreground_id)
        if self.list.currentRow() == row:
            self.render_page_buttons()
        return profile

    def apply_local_bitmap_page(self, profile_id: str, page_id: str, page_index: int, transfer: str) -> None:
        if (self._pending_display_page is not None or self.device_probe.pending_transfer is not None
                or len(transfer) != 32 or any(ch not in "0123456789abcdef" for ch in transfer)):
            raise ValueError("Cannot synchronize the locally displayed bitmap.")
        profile = self.select_local_bitmap_page(profile_id, page_id, page_index)
        self._pending_display_page = (transfer, display_page_key(profile, page_index), len(profile.pages))
        self.on_page_sent(f"Local page {page_index + 1} displayed.")

    @staticmethod
    def profile_menu_name(name: str) -> str:
        encoded = name.encode("utf-8")
        if not encoded or len(encoded) > 64 or any(ord(char) < 32 or ord(char) == 127 for char in name):
            raise ValueError(f"Profile name cannot be displayed on the device: {name}")
        return encoded.hex()

    def sync_profile_meta(self) -> None:
        displayed = self._displayed_page
        nonce = self.device_probe.session_nonce
        if displayed is None or nonce is None:
            return
        profile = next((p for p in self.profiles if p.id == displayed[1][0]), None)
        if (profile is None or not profile.enabled or displayed[1][1] >= len(profile.pages)
                or display_page_key(profile, displayed[1][1]) != displayed[1]):
            return
        try:
            name = self.profile_menu_name(profile.name)
            self.device_probe.send_profile_menu_frames([
                f"DREAMPAD/1 PROFILE_META {nonce} {displayed[0]} 1 {name}\n"
            ])
        except ValueError as exc:
            self.page_transfer_status.setText(str(exc))

    def prepare_page_menu_revision(self, transfer: str, profile: Profile) -> str | None:
        snapshot = tuple((page.id, page.name) for page in profile.pages)
        binding = (transfer, profile.id, snapshot)
        if (self._page_menu_hint is None or self._page_menu_hint[:3] != binding
                or (self._page_menu_hint[4] and self._page_menu_snapshot is None)):
            self._page_menu_hint = (*binding, uuid4().hex, False)
        return None if self._page_menu_hint[4] else self._page_menu_hint[3]

    def on_page_list_requested(self, transfer: str, offset: int) -> None:
        displayed = self._displayed_page
        if (displayed is None or transfer != displayed[0] or self.device_probe.pending_transfer is not None
                or self.device_probe.session_nonce is None):
            self.page_transfer_status.setText("Ignored stale or unavailable page menu request.")
            return
        profile = next((p for p in self.profiles if p.id == displayed[1][0]), None)
        if (profile is None or not profile.enabled or len(profile.pages) != displayed[2]
                or displayed[1][1] >= len(profile.pages)
                or display_page_key(profile, displayed[1][1]) != displayed[1]
                or not 0 <= offset < len(profile.pages)):
            self.page_transfer_status.setText("Displayed profile changed; send it again before navigating.")
            return
        if self.device_probe.pending is not None:
            self._page_list_deferred = (transfer, offset)
            return
        snapshot = tuple((page.id, page.name) for page in profile.pages)
        count = min(8, len(snapshot) - offset)
        nonce = self.device_probe.session_nonce
        try:
            names = [self.profile_menu_name(name) for _, name in snapshot[offset:offset + count]]
        except ValueError as exc:
            self.page_transfer_status.setText(str(exc))
            return
        hint = self._page_menu_hint
        if hint is not None and hint[:3] == (transfer, profile.id, snapshot) and not hint[4]:
            revision = hint[3]
            self._page_menu_hint = (*hint[:4], True)
        else:
            revision = uuid4().hex
        self._page_menu_snapshot = (transfer, revision, profile.id, snapshot, offset, count)
        prefix = f"DREAMPAD/1 {{}} {nonce} {transfer} {revision}"
        frames = [prefix.format("PAGE_LIST") + f" {offset} {count} {len(snapshot)}\n"]
        frames.extend(prefix.format("PAGE_ITEM") + f" {offset + index} {name}\n"
                      for index, name in enumerate(names))
        self.device_probe.send_profile_menu_frames(frames)

    def on_device_page_menu_closed(self, transfer: str) -> None:
        if self._page_menu_snapshot is not None and self._page_menu_snapshot[0] == transfer:
            self._page_menu_snapshot = None
        if self._page_list_deferred is not None and self._page_list_deferred[0] == transfer:
            self._page_list_deferred = None

    def on_device_page_selected(self, transfer: str, revision: str, index: int) -> None:
        snapshot = self._page_menu_snapshot
        displayed = self._displayed_page
        if snapshot is None or displayed is None or displayed[0] != transfer or snapshot[:2] != (transfer, revision):
            self.page_transfer_status.setText("Ignored stale page selection.")
            return
        profile = next((item for item in self.profiles if item.id == snapshot[2]), None)
        if (profile is None or not profile.enabled or displayed[1][0] != profile.id
                or tuple((page.id, page.name) for page in profile.pages) != snapshot[3]
                or not snapshot[4] <= index < snapshot[4] + snapshot[5]):
            self.page_transfer_status.setText("Ignored stale page selection.")
            return
        self._page_menu_snapshot = None
        self.on_device_page_requested(transfer, index, direct=True)

    def on_profile_list_requested(self, transfer: str, offset: int) -> None:
        displayed = self._displayed_page
        available = tuple((profile.id, profile.name) for profile in self.profiles if profile.enabled)
        if (displayed is None or transfer != displayed[0]
                or self.device_probe.pending_transfer is not None or not 0 <= offset < len(available)
                or self.device_probe.session_nonce is None):
            self.page_transfer_status.setText("Ignored stale or unavailable profile menu request.")
            return
        if self.device_probe.pending is not None:
            self._profile_list_deferred = (transfer, offset)
            return
        snapshot = available
        hint = self._profile_menu_hint
        if hint is not None and hint[:2] == (transfer, snapshot) and not hint[3]:
            revision = hint[2]
            self._profile_menu_hint = (*hint[:3], True)
        else:
            revision = uuid4().hex
        page_size = 8 if "profile-grid-v1" in self.device_probe.capabilities else 6
        count = min(page_size, len(snapshot) - offset)
        nonce = self.device_probe.session_nonce
        try:
            items = [self.profile_menu_name(name) for _, name in snapshot[offset:offset + count]]
        except ValueError as exc:
            self.page_transfer_status.setText(str(exc))
            return
        self._profile_menu_snapshot = (transfer, revision, snapshot, offset, count)
        prefix = f"DREAMPAD/1 {{}} {nonce} {transfer} {revision}"
        frames = [prefix.format("PROFILE_LIST") + f" {offset} {count} {len(snapshot)}\n"]
        frames.extend(prefix.format("PROFILE_ITEM") + f" {offset + index} {name}\n"
                      for index, name in enumerate(items))
        self.device_probe.send_profile_menu_frames(frames)

    def prepare_profile_menu_revision(
        self, transfer: str, snapshot: tuple[tuple[str, str], ...],
    ) -> str | None:
        binding = (transfer, snapshot)
        if (self._profile_menu_hint is None or self._profile_menu_hint[:2] != binding
                or (self._profile_menu_hint[3] and self._profile_menu_snapshot is None)):
            self._profile_menu_hint = (*binding, uuid4().hex, False)
        return None if self._profile_menu_hint[3] else self._profile_menu_hint[2]

    def on_device_profile_requested(self, transfer: str, revision: str, index: int) -> None:
        snapshot = self._profile_menu_snapshot
        displayed = self._displayed_page
        current = tuple((profile.id, profile.name) for profile in self.profiles if profile.enabled)
        if (displayed is None or displayed[0] != transfer
                or self.device_probe.pending_transfer is not None or snapshot is None
                or snapshot[:3] != (transfer, revision, current)
                or not snapshot[3] <= index < snapshot[3] + snapshot[4]):
            self.page_transfer_status.setText("Ignored stale profile selection.")
            return
        self._profile_menu_snapshot = None
        target_id = current[index][0]
        target_row = next(i for i, profile in enumerate(self.profiles) if profile.id == target_id)
        row = self.list.currentRow()
        if (0 <= row < len(self.profiles) and row != target_row
                and self.has_unsaved_profile_edits(self.profiles[row])):
            self.page_transfer_status.setText("Save or restore profile edits before switching profiles.")
            return
        self.list.setCurrentRow(target_row)
        if self.auto_send_profile.isChecked() and self.list.currentRow() == target_row:
            self.send_selected_page()

    def on_device_home_requested(self, transfer: str) -> None:
        displayed = self._displayed_page
        if (displayed is None or displayed[0] != transfer or self.device_probe.pending_transfer is not None):
            self.page_transfer_status.setText("Ignored stale or unavailable Home request.")
            return
        displayed_profile = next((p for p in self.profiles if p.id == displayed[1][0]), None)
        displayed_index = displayed[1][1]
        if (displayed_profile is None or not displayed_profile.enabled or displayed_index >= len(displayed_profile.pages)
                or display_page_key(displayed_profile, displayed_index) != displayed[1]):
            self.page_transfer_status.setText("Displayed profile changed; send it again before returning Home.")
            return
        if self.home_target is None:
            defaults = [index for index, profile in enumerate(self.profiles)
                        if profile.enabled and profile.name.strip().casefold() == "home"]
            if len(defaults) != 1:
                self.page_transfer_status.setText("Home is unavailable: exactly one profile named Home is required.")
                return
            row = defaults[0]
            profile = self.profiles[row]
            home = next((index for index in range(len(profile.pages)) if is_home_page(profile, index)), None)
            if home is None:
                self.page_transfer_status.setText("Home page is unavailable in the Home profile.")
                return
        else:
            profile_id, page_id = self.home_target
            row = next((index for index, item in enumerate(self.profiles) if item.id == profile_id), -1)
            if row < 0 or not self.profiles[row].enabled:
                self.page_transfer_status.setText("Home target profile is unavailable or disabled.")
                return
            profile = self.profiles[row]
            home = next((index for index, page in enumerate(profile.pages) if page.id == page_id), None)
            if home is None:
                self.page_transfer_status.setText("Home target page is unavailable.")
                return
        current = self.list.currentRow()
        unsaved = 0 <= current < len(self.profiles) and self.has_unsaved_profile_edits(self.profiles[current])
        already_displayed = self._is_page_displayed(profile, home)
        if profile.selected_page_index != home:
            profiles = self.profiles.copy()
            profiles[row] = replace(profile, selected_page_index=home)
            try:
                save(self.path, profiles)
            except (OSError, ValueError) as exc:
                self.page_transfer_status.setText(f"Cannot save Home page selection: {exc}")
                return
            self.profiles = profiles
            profile = profiles[row]
            if self.foreground_profile is not None and self.foreground_profile.id == profile.id:
                self.foreground_profile = profile
                self._foreground_page_key = display_page_key(profile, home)
        self._profile_menu_snapshot = None
        if self.auto_send_profile.isChecked() or unsaved:
            if current == row:
                self.page_selector.blockSignals(True)
                self.page_selector.setCurrentIndex(home)
                self.page_selector.blockSignals(False)
                self.render_page_buttons()
            active = self.foreground_profile
            if self.auto_send_profile.isChecked():
                try:
                    _, active = self.resolve_foreground_profile(foreground_executable())
                except OSError as exc:
                    self.foreground.setText(f"Foreground unavailable: {exc}")
            foreground_id = active.id if active is not None else None
            self._navigation_override = (profile.id, foreground_id)
            if already_displayed:
                self.page_transfer_status.setText("The target page is already displayed.")
            else:
                self.page_transfer_status.setText("Sending Home...")
                self.send_profile_page(profile, home)
                if self.device_probe.pending_transfer is None:
                    self._navigation_override = None
        elif current == row:
            self.select_profile(row)
        else:
            self.list.setCurrentRow(row)

    def sync_button_states(self) -> None:
        displayed = self._displayed_page
        if displayed is None or "tile-state-v1" not in self.device_probe.capabilities:
            return
        transfer, page_key, _ = displayed
        profile = next((item for item in self.profiles if item.id == page_key[0]), None)
        if profile is None or page_key[1] >= len(profile.pages) or display_page_key(profile, page_key[1]) != page_key:
            return
        by_id = {button.id: button for button in profile.buttons}
        for slot, identifier in enumerate(profile.pages[page_key[1]].slots):
            button = by_id.get(identifier) if identifier else None
            if button is None or button.action_type not in ("window_layout", "integration"):
                continue
            key = (profile.id, button.id)
            if self._layout_busy == key or key in self._integration_jobs:
                state = "BUSY"
            elif self._layout_confirmation == (*key, transfer):
                state = "CONFIRM"
            elif key in self._layout_errors or key in self._integration_errors:
                state = "ERROR"
            else:
                try:
                    if button.action_type == "window_layout":
                        state = "READY" if load_layout(self.layout_path, *key) is not None else "EMPTY"
                    else:
                        session = self._integration_session_states.get(key)
                        if session and session[0] == button.script_path:
                            state = session[2]
                        else:
                            _, state = load_integration_state(self.integration_path, *key)
                except (OSError, ValueError) as exc:
                    state = "ERROR"
                    errors = self._layout_errors if button.action_type == "window_layout" else self._integration_errors
                    errors[key] = str(exc)
                    self.button_event_status.setText(f"Button state: {exc}")
            self.device_probe.send_tile_state(transfer, slot, state)

    def cancel_layout_confirmation(self) -> None:
        if self._layout_confirmation is None:
            return
        self._layout_confirmation = None
        self._layout_confirm_timer.stop()
        self.sync_button_states()

    def run_layout_action(self, profile_id: str, button_id: str, transfer: str, long_press: bool) -> None:
        key = (profile_id, button_id)
        if (not {"tile-state-v1", "tile-long-v1"}.issubset(self.device_probe.capabilities)
                or not self.device_probe.long_press_subscribed):
            self.button_event_status.setText("Window layout: update firmware for status and long-press support")
            return
        if self._layout_busy is not None:
            self.button_event_status.setText("Window layout: another operation is still running")
            return
        try:
            saved = load_layout(self.layout_path, *key)
            if long_press:
                if saved is None:
                    self.button_event_status.setText("Window layout: nothing to delete")
                    return
                if self._layout_confirmation == (*key, transfer):
                    self.cancel_layout_confirmation()
                    self.button_event_status.setText("Window layout: deletion cancelled")
                    return
                self._layout_confirmation = (*key, transfer)
                self._layout_confirm_timer.start(10000)
                self.button_event_status.setText("Window layout: press the same button to confirm deletion within 10 seconds")
                self.sync_button_states()
                return
            if self._layout_confirmation == (*key, transfer):
                delete_layout(self.layout_path, *key)
                self._layout_errors.pop(key, None)
                self.cancel_layout_confirmation()
                self.button_event_status.setText("Window layout: saved layout deleted")
                return
            self.cancel_layout_confirmation()
        except (OSError, ValueError) as exc:
            self._layout_errors[key] = str(exc)
            self.button_event_status.setText(f"Window layout: {exc}")
            self.sync_button_states()
            return
        self._layout_errors.pop(key, None)
        self._layout_busy = key
        operation = "capture" if saved is None else "restore"
        self.button_event_status.setText(f"Window layout: {operation} in progress")
        self.sync_button_states()
        QThreadPool.globalInstance().start(LayoutOperation(profile_id, button_id, operation, saved, self._layout_signals))

    def on_layout_finished(self, profile_id: str, button_id: str, operation: str,
                           result: object, warnings: object, error: str) -> None:
        key = (profile_id, button_id)
        if self._layout_busy != key:
            return
        self._layout_busy = None
        profile = next((item for item in self.profiles if item.id == profile_id), None)
        if profile is None or not any(button.id == button_id and button.action_type == "window_layout"
                                      for button in profile.buttons):
            self.button_event_status.setText("Window layout: button was removed while the operation was running")
            self.sync_button_states()
            return
        try:
            if error:
                raise OSError(error)
            if not isinstance(warnings, list) or not all(isinstance(item, str) for item in warnings):
                raise ValueError("Invalid window layout result.")
            if operation == "capture":
                if not isinstance(result, list) or not all(isinstance(item, Window) for item in result):
                    raise ValueError("Invalid captured window layout.")
                save_layout(self.layout_path, *key, result)
                message = f"saved {len(result)} windows"
            elif operation == "restore" and isinstance(result, int):
                message = f"restored {result} windows"
            else:
                raise ValueError("Invalid window layout result.")
            if warnings:
                message += f"; {len(warnings)} skipped: " + "; ".join(warnings)
                self._layout_errors[key] = message
            else:
                self._layout_errors.pop(key, None)
            self.button_event_status.setText(f"Window layout: {message}")
        except (OSError, ValueError) as exc:
            self._layout_errors[key] = str(exc)
            self.button_event_status.setText(f"Window layout: {exc}")
        self.sync_button_states()

    def run_integration_action(self, profile_id: str, button: Button, long_press: bool) -> None:
        key = (profile_id, button.id)
        if (not {"tile-state-v1", "tile-long-v1"}.issubset(self.device_probe.capabilities)
                or not self.device_probe.long_press_subscribed):
            self.button_event_status.setText("Integration: update firmware for status and long-press support")
            return
        if key in self._integration_jobs:
            self.button_event_status.setText("Integration: this button is already running")
            return
        self.cancel_layout_confirmation()
        try:
            session = self._integration_session_states.get(key)
            if session and session[0] == button.script_path:
                state = session[1]
            else:
                state, _ = load_integration_state(self.integration_path, *key)
            job = IntegrationJob(button.script_path, self.path.parent,
                                 "long_press" if long_press else "press", state, self)
        except (OSError, ValueError) as exc:
            self._integration_errors[key] = str(exc)
            self.button_event_status.setText(f"Integration: {exc}")
            self.sync_button_states()
            return
        self._integration_errors.pop(key, None)
        self._integration_jobs[key] = job
        job.finished.connect(lambda result, error: self.on_integration_finished(key, job, result, error))
        self.button_event_status.setText("Integration: running")
        self.sync_button_states()
        job.start()

    def on_integration_finished(self, key: tuple[str, str], job: IntegrationJob,
                                result: object, error: str) -> None:
        if self._integration_jobs.get(key) is not job:
            return
        del self._integration_jobs[key]
        job.deleteLater()
        profile = next((item for item in self.profiles if item.id == key[0]), None)
        if profile is None or not any(button.id == key[1] and button.action_type == "integration"
                                      and button.script_path == job.script_path
                                      for button in profile.buttons):
            self.button_event_status.setText("Integration: button changed while the script was running")
            self.sync_button_states()
            return
        try:
            if error:
                raise OSError(error)
            if not isinstance(result, dict):
                raise ValueError("Invalid integration result.")
            icon = result.get("icon")
            text = result.get("text")
            if icon:
                _, icon_error = load_png_image(icon, self.path.parent, QSize(256, 256))
                if icon_error:
                    raise ValueError(f"Integration icon: {icon_error}")
            session = self._integration_session_states.get(key)
            if icon is None and text is None and session and session[0] == job.script_path:
                icon, text = session[3], session[4]
            if result.get("state_storage", "persistent") == "session":
                if icon is None and text is None:
                    icon = load_integration_icon(self.integration_path, *key)
                    text = load_integration_text(self.integration_path, *key)
                save_integration_state(self.integration_path, *key, {}, "EMPTY", "", "")
                self._integration_session_states[key] = (job.script_path, result["state"], result["badge"],
                                                         icon or "", text or "")
            else:
                save_integration_state(self.integration_path, *key, result["state"], result["badge"], icon, text)
                self._integration_session_states.pop(key, None)
            if icon is not None or text is not None or result.get("state_storage") == "session":
                self._integration_icon_dirty.add(key)
            message = result.get("message", "") or "completed"
            self.button_event_status.setText(f"Integration: {message}")
        except (OSError, ValueError, KeyError) as exc:
            self._integration_errors[key] = str(exc)
            self.button_event_status.setText(f"Integration: {exc}")
        self.refresh_integration_icons()
        self.sync_button_states()

    def on_device_tile_long_pressed(self, transfer_id: str, slot: int) -> None:
        self.on_device_tile_pressed(transfer_id, slot, long_press=True)

    def navigate_to_button_target(self, button: Button) -> None:
        row = next((index for index, profile in enumerate(self.profiles)
                    if profile.id == button.target_profile_id), -1)
        if row < 0:
            self.button_event_status.setText("Device button: target profile no longer exists")
            return
        target = self.profiles[row]
        if not target.enabled:
            self.button_event_status.setText("Device button: target profile is disabled")
            return
        page_index = next((index for index, page in enumerate(target.pages) if page.id == button.target_page_id), -1)
        if page_index < 0:
            self.button_event_status.setText("Device button: target page no longer exists")
            return
        already_displayed = self._is_page_displayed(target, page_index)
        current_row = self.list.currentRow()
        if (not self.auto_send_profile.isChecked() and current_row != row
                and 0 <= current_row < len(self.profiles)
                and self.has_unsaved_profile_edits(self.profiles[current_row])):
            self.button_event_status.setText("Device button: save or restore profile edits before switching profiles")
            return
        profiles = self.profiles.copy()
        profiles[row] = replace(target, selected_page_index=page_index)
        try:
            save(self.path, profiles)
        except (OSError, ValueError) as exc:
            self.button_event_status.setText(f"Device button: cannot save target page: {exc}")
            return
        self.profiles = profiles
        target = profiles[row]
        if self.foreground_profile is not None and self.foreground_profile.id == target.id:
            self.foreground_profile = target
            self._foreground_page_key = display_page_key(target, page_index)
        if current_row == row:
            self.page_selector.blockSignals(True)
            self.page_selector.setCurrentIndex(page_index)
            self.page_selector.blockSignals(False)
            self.render_page_buttons()
        self.cancel_layout_confirmation()
        if self.auto_send_profile.isChecked():
            foreground_id = self.foreground_profile.id if self.foreground_profile is not None else None
            self._navigation_override = (target.id, foreground_id)
            if not already_displayed:
                self.page_transfer_status.setText(f"Sending {target.name} page {page_index + 1}...")
                self.send_profile_page(target, page_index)
                if self.device_probe.pending_transfer is None:
                    self._navigation_override = None
                    self.button_event_status.setText("Device button: cannot send target page; check page transfer status")
                    return
        elif current_row == row:
            self._manual_failed_page_key = None
            self.maybe_send_manual_profile()
        else:
            self.list.setCurrentRow(row)
        if already_displayed:
            self.button_event_status.setText("Device button: target page is already displayed")
        else:
            self.button_event_status.setText(f"Device button: opening {target.name} — {target.pages[page_index].name}")

    def on_device_tile_pressed(self, transfer_id: str, slot: int, *, long_press: bool = False) -> None:
        displayed = self._displayed_page
        if (displayed is None or transfer_id != displayed[0] or self.device_probe.pending_transfer is not None
                or not 0 <= slot < PAGE_SIZE):
            self.button_event_status.setText("Device button: ignored stale or busy event")
            return
        _, page_key, page_count = displayed
        profile_id, page_index = page_key[:2]
        profile = next((profile for profile in self.profiles if profile.id == profile_id), None)
        if (profile is None or not profile.enabled or len(profile.pages) != page_count or page_index >= len(profile.pages)
                or display_page_key(profile, page_index) != page_key):
            self.button_event_status.setText("Device button: profile changed; send the page again")
            return
        identifier = profile.pages[page_index].slots[slot]
        if identifier is None:
            self.button_event_status.setText("Device button: ignored empty slot")
            return
        button = next(button for button in profile.buttons if button.id == identifier)
        self.execute_device_button(profile, button, transfer_id, long_press=long_press)

    def execute_device_button(
        self, profile: Profile, button: Button, transfer_id: str, *, long_press: bool = False,
        required_capability: str = "tile-press-v1",
    ) -> None:
        if long_press and button.action_type not in ("window_layout", "integration"):
            return
        button_name = button.name or (button.description if button.icon == FOLDER_ICON else "") or Path(button.icon).name or "Icon"
        if button.action_type == "clock":
            self.button_event_status.setText("Device button: clock has no action")
            return
        if button.action_type == "navigate":
            if (not self.device_probe.port.isOpen() or not self.device_probe.connected
                    or required_capability not in self.device_probe.capabilities):
                self.button_event_status.setText("Device button: navigation unavailable without an active USB connection")
            elif QApplication.activeModalWidget() is not None:
                self.button_event_status.setText("Device button: navigation blocked while a dialog is open")
            else:
                self.navigate_to_button_target(button)
            return
        if not self.enable_actions.isChecked():
            self.button_event_status.setText(f"Device button: {profile.name} — {button_name} (no action executed)")
            return
        if (not self.device_probe.port.isOpen() or not self.device_probe.connected
                or required_capability not in self.device_probe.capabilities):
            self.button_event_status.setText("Device button: actions unavailable without an active USB connection")
            return
        if QApplication.activeModalWidget() is not None:
            self.button_event_status.setText("Device button: action blocked while a dialog is open")
            return
        foreground_error = ""
        try:
            executable = foreground_executable()
        except OSError as exc:
            executable = None
            foreground_error = f"Device button: cannot check foreground application: {exc}"
        active = None
        if executable:
            matched = match_profile(self.profiles, executable)
            defaults = [item for item in self.profiles if item.enabled and item.name.strip().casefold() == "home"]
            active = matched if matched is not None else (defaults[0] if len(defaults) == 1 else None)
        if active is None or active.id != profile.id:
            foreground_independent = False
            if button.action_type == "integration":
                try:
                    foreground_independent = any(
                        action.identifier in ("dreampad.color-picker:sample-screen-color",
                                              "dreampad.text-clipboard:text-clipboard")
                        and Path(action.button.script_path) == Path(button.script_path)
                        for action in installed_actions(self.path)
                    )
                except (OSError, ValueError) as exc:
                    self.button_event_status.setText(f"Integration: cannot verify installed action: {exc}")
                    return
            if not foreground_independent:
                self.button_event_status.setText(
                    foreground_error or ("Device button: no foreground application" if not executable
                                         else "Device button: displayed profile is not active")
                )
                return
        if button.action_type == "window_layout":
            self.run_layout_action(profile.id, button.id, transfer_id, long_press)
            return
        if button.action_type == "integration":
            self.run_integration_action(profile.id, button, long_press)
            return
        self.cancel_layout_confirmation()
        if button.action_type == "shortcut" and button.shortcut.strip().casefold() in SYSTEM_KEY_ICONS:
            if self._system_key_busy:
                self.button_event_status.setText("Device button: a system keyboard action is already running")
                return
            self._system_key_busy = True
            self.button_event_status.setText(f"Device button: running {button_name}")
            QThreadPool.globalInstance().start(SystemKeyOperation(button.shortcut, self._system_key_signals))
            return
        try:
            if button.action_type == "shortcut":
                send_shortcut(button.shortcut)
            elif button.action_type == "macro":
                send_macro(button.shortcut)
            elif button.action_type == "script":
                if self.script_process is not None:
                    self.button_event_status.setText("Device button: a script is already running")
                    return
                command, directory = script_command(button.script_path, self.path.parent)
                self.script_process = subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL, shell=False)
                self.script_timer.start()
                self.button_event_status.setText(f"Device button: started script for {button_name}")
                return
            elif button.action_type == "system":
                open_system_folder(button.shortcut)
            elif button.action_type == "folder":
                open_folder(button.folder_path)
            elif button.action_type == "application":
                if not activate_running_application(button.application_path, self.path.parent):
                    if Path(button.application_path).suffix.casefold() == ".lnk":
                        open_application_shortcut(button.application_path, self.path.parent)
                    else:
                        command, directory = application_command(button.application_path, self.path.parent)
                        subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL, shell=False)
            elif button.action_type == "website":
                open_website(button.url)
            else:
                raise ValueError("Unsupported action type.")
        except (OSError, ValueError) as exc:
            self.button_event_status.setText(f"Device button: action failed: {exc}")
            return
        self.button_event_status.setText(f"Device button: executed {button.action_type} for {button_name}")

    def on_system_key_finished(self, message: str, error: str) -> None:
        self._system_key_busy = False
        self.button_event_status.setText(f"Device button: action failed: {error}" if error
                                         else f"Device button: {message}")

    def displayed_home(self, transfer_id: str) -> Profile | None:
        displayed = self._displayed_page
        if displayed is None or transfer_id != displayed[0] or self.device_probe.pending_transfer is not None:
            return None
        _, page_key, page_count = displayed
        profile_id, page_index = page_key[:2]
        profile = next((item for item in self.profiles if item.id == profile_id), None)
        if (profile is None or not profile.enabled or not is_home_page(profile, page_index) or len(profile.pages) != page_count
                or page_index >= len(profile.pages) or display_page_key(profile, page_index) != page_key):
            return None
        return profile

    def displayed_health(self) -> tuple[str, Profile] | None:
        displayed = self._displayed_page
        if (displayed is None or self.device_probe.pending_transfer is not None
                or not self.device_probe.connected or not self.device_probe.port.isOpen()):
            return None
        transfer, page_key, page_count = displayed
        profile_id, page_index = page_key[:2]
        profile = next((item for item in self.profiles if item.id == profile_id), None)
        if (profile is None or not profile.enabled or len(profile.pages) != page_count or not is_health_page(profile, page_index)
                or display_page_key(profile, page_index) != page_key):
            return None
        return transfer, profile

    def enabled_health_metrics(self) -> frozenset[str]:
        return frozenset(key for key in METRICS if self.health_options[key].isChecked())

    def on_health_options_changed(self) -> None:
        settings = QSettings(str(self.theme_path), QSettings.Format.IniFormat)
        for key, checkbox in self.health_options.items():
            settings.setValue(f"health/{key}", checkbox.isChecked())
        for key, checkbox in self.device_health_options.items():
            settings.setValue(f"device_health/{key}", checkbox.isChecked())
        settings.sync()
        if settings.status() != QSettings.Status.NoError:
            QMessageBox.critical(self, translate(self, "Computer health"), translate(self, f"Cannot save settings: {settings.status().name}"))
            return
        if self.displayed_health() is not None:
            self.health_sampler.start(self.enabled_health_metrics())

    def send_health_sample(self, sample: HealthSample) -> None:
        if self.device_probe.pending_transfer is not None:
            return
        displayed = self.displayed_health()
        if displayed is None:
            self.health_sampler.stop()
            return
        try:
            self.device_probe.send_health(displayed[0], self.enabled_health_metrics(), sample)
            self.device_probe.send_device_health(displayed[0], frozenset(
                key for key, checkbox in self.device_health_options.items() if checkbox.isChecked()
            ))
        except ValueError as exc:
            self.page_transfer_status.setText(f"Computer health unavailable: {exc}")

    def sync_device_volume(self) -> None:
        displayed = self._displayed_page
        if displayed is None or self.displayed_home(displayed[0]) is None:
            return
        try:
            value, muted = get_system_volume()
        except OSError as exc:
            self.device_probe.send_volume(displayed[0], -1, False, False)
            self.button_event_status.setText(f"Windows volume unavailable: {exc}")
            return
        enabled = self.enable_actions.isEnabled() and self.enable_actions.isChecked()
        self.device_probe.send_volume(displayed[0], value, enabled, muted)

    def on_device_volume_requested(self, transfer_id: str, value: int) -> None:
        self._on_device_audio_requested(transfer_id, value, mute=False)

    def on_device_mute_requested(self, transfer_id: str, muted: bool) -> None:
        self._on_device_audio_requested(transfer_id, muted, mute=True)

    def _on_device_audio_requested(self, transfer_id: str, value: int | bool, *, mute: bool) -> None:
        profile = self.displayed_home(transfer_id)
        if (profile is None or not self.enable_actions.isEnabled() or not self.enable_actions.isChecked()
                or not self.device_probe.port.isOpen() or not self.device_probe.connected
                or "home-v1" not in self.device_probe.capabilities or QApplication.activeModalWidget() is not None):
            self.button_event_status.setText("Volume: ignored stale or disabled device request")
            self.sync_device_volume()
            return
        try:
            executable = foreground_executable()
            matched = match_profile(self.profiles, executable) if executable else None
            defaults = [item for item in self.profiles if item.enabled and item.name.strip().casefold() == "home"]
            active = matched if matched is not None else (defaults[0] if executable and len(defaults) == 1 else None)
            if active is None or active.id != profile.id:
                self.button_event_status.setText("Volume: displayed profile is not active")
            elif mute:
                if type(value) is not bool:
                    raise ValueError("Invalid mute request.")
                set_system_mute(value)
                self.button_event_status.setText("Volume: muted" if value else "Volume: unmuted")
            else:
                if type(value) is not int:
                    raise ValueError("Invalid volume request.")
                set_system_volume(value)
                self.button_event_status.setText(f"Volume: set to {value}%")
        except (OSError, ValueError) as exc:
            self.button_event_status.setText(f"Volume: action failed: {exc}")
        self.sync_device_volume()

    def on_actions_toggled(self, enabled: bool) -> None:
        try:
            save_actions_enabled(self.theme_path, enabled)
        except OSError as exc:
            self.enable_actions.blockSignals(True)
            self.enable_actions.setChecked(not enabled)
            self.enable_actions.blockSignals(False)
            if self.tray_icon is not None and not self.isVisible():
                self.restore_window()
            QMessageBox.critical(self, translate(self, "Action settings error"), translate(self, str(exc)))
            return
        self.update_actions_tooltip()
        self.sync_device_volume()

    def update_actions_tooltip(self) -> None:
        if self.tray_icon is not None:
            self.tray_icon.setToolTip(
                translate(self, "DreamApp — device actions enabled")
                if self.enable_actions.isChecked() and self.enable_actions.isEnabled() else "DreamApp"
            )

    def poll_script(self) -> None:
        if self.script_process is None:
            self.script_timer.stop()
            return
        result = self.script_process.poll()
        if result is not None:
            self.script_timer.stop()
            self.script_process = None
            self.button_event_status.setText(f"Device script exited with code {result}")

    def on_auto_send_toggled(self, enabled: bool) -> None:
        self._navigation_override = None
        self._profile_menu_snapshot = None
        self._profile_list_deferred = None
        self.sync_profile_meta()
        if enabled:
            self._auto_failed_page_key = None
            self.maybe_auto_send_foreground_profile()
        else:
            self._auto_pending_page_key = None
            self._manual_failed_page_key = None
            self.maybe_send_manual_profile()

    def maybe_send_manual_profile(self) -> None:
        row = self.list.currentRow()
        if (self.auto_send_profile.isChecked() or self._navigation_override is not None
                or not 0 <= row < len(self.profiles)
                or not self.send_page_button.isEnabled() or self.device_probe.pending_transfer is not None):
            return
        profile = self.profiles[row]
        if not profile.enabled:
            return
        key = display_page_key(profile, profile.selected_page_index)
        if key == self._manual_failed_page_key or (self._displayed_page is not None and self._displayed_page[1] == key):
            return
        self.page_transfer_status.setText(f"Sending {profile.name} page {profile.selected_page_index + 1}...")
        self.send_profile_page(profile, profile.selected_page_index)

    def maybe_auto_send_foreground_profile(self) -> None:
        profile = self.foreground_profile
        if (
            not self.auto_send_profile.isChecked() or profile is None or not profile.enabled or not profile.auto_switch
            or self._navigation_override is not None
            or not self.send_page_button.isEnabled()
            or self.device_probe.pending_transfer is not None
        ):
            return
        page_index = profile.selected_page_index
        page_key = display_page_key(profile, page_index)
        if (page_key in (self._auto_pending_page_key, self._auto_failed_page_key)
                or (self._displayed_page is not None and self._displayed_page[1] == page_key)):
            return
        self._auto_pending_page_key = page_key
        self.page_transfer_status.setText(f"Automatically sending {profile.name} page {page_index + 1}...")
        self.send_profile_page(profile, page_index)

    def on_page_sent(self, message: str) -> None:
        if self._pending_default_icon_fallback:
            message += " Default icons require newer firmware; displaying labels."
        self._pending_default_icon_fallback = False
        self.page_transfer_status.setText(message)
        self._displayed_page = self._pending_display_page
        self._pending_display_page = None
        self.sync_footer_navigation()
        self.sync_profile_meta()
        self.health_sampler.stop()
        if self.displayed_health() is not None:
            self.health_sampler.start(self.enabled_health_metrics())
        self.sync_device_volume()
        if self._auto_pending_page_key is not None:
            self._auto_pending_page_key = None
        self.maybe_auto_send_foreground_profile()
        self.maybe_send_manual_profile()
        self.refresh_icon_theme()
        self.refresh_integration_icons()
        self.sync_button_states()

    def on_page_send_error(self, message: str) -> None:
        self._pending_default_icon_fallback = False
        self.page_transfer_status.setText(message)
        self._navigation_override = None
        if not self.auto_send_profile.isChecked() and self._pending_display_page is not None:
            self._manual_failed_page_key = self._pending_display_page[1]
        self._pending_display_page = None
        self._displayed_page = None
        self.health_sampler.stop()
        if self._auto_pending_page_key is not None:
            self._auto_failed_page_key = self._auto_pending_page_key
            self._auto_pending_page_key = None

    def update_metrics(self, metrics: DeviceMetrics | None) -> None:
        if metrics is None:
            self.metrics.setText("Telemetry: unavailable")
            return
        hours, remainder = divmod(metrics.uptime_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        self.metrics.setText(
            f"Uptime: {hours}:{minutes:02}:{seconds:02} | "
            f"Internal RAM free: {metrics.internal_free / 1024:.1f} / {metrics.internal_total / 1024:.1f} KiB | "
            f"PSRAM free: {metrics.psram_free / 1024:.1f} / {metrics.psram_total / 1024:.1f} KiB"
        )

    def update_device_info(self, info: DeviceInfo | None) -> None:
        if info is None:
            self.device_info.setText("Device info: unavailable")
            return
        temperature = (
            "unavailable" if info.temperature_tenths is None
            else f"{info.temperature_tenths / 10:.1f} °C"
        )
        self.device_info.setText(f"Firmware: {info.firmware_version} | Chip temperature: {temperature}")

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._quit_requested:
            if self.tray_icon is not None and QSystemTrayIcon.isSystemTrayAvailable():
                self._editor_preview_background = True
                self.hide()
                event.ignore()
                return
            if self.isVisible():
                answer = QMessageBox.question(
                    self, translate(self, "System tray unavailable"), translate(self, "The system tray is unavailable. Quit DreamApp?"),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    event.ignore()
                    return
        row = self.list.currentRow()
        if (self._quit_requested or self.isVisible()) and 0 <= row < len(self.profiles) and self.has_unsaved_profile_edits(self.profiles[row]):
            self.restore_window()
            answer = QMessageBox.question(
                self, translate(self, "Unsaved changes"), translate(self, "Discard unsaved profile changes and quit?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self.qt_translator is not None:
            if not QApplication.removeTranslator(self.qt_translator):
                QMessageBox.critical(self, translate(self, "Language"), translate(self, "Cannot remove Qt Polish translations."))
                event.ignore()
                return
            self.qt_translator = None
        self.auto_usb_timer.stop()
        self.health_sampler.stop()
        if self.tray_icon is not None:
            self.tray_icon.hide()
        if self.adaptive_cache_runtime is not None:
            try:
                self.adaptive_cache_runtime.close()
            except (OSError, RuntimeError) as exc:
                self.status.setText(translate(self, f"Adaptive cache shutdown failed: {exc}"))
                self.notify_hidden_error(self.status.text())
                event.ignore()
                return
            self.adaptive_cache_runtime = None
        if self.local_cache_navigation is not None:
            self.local_cache_navigation.close()
        self.device_probe.close()
        super().closeEvent(event)


def main() -> int:
    application = QApplication(sys.argv)
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    try:
        lock = acquire_instance_lock(base / "DreamPad" / "app.lock")
    except (OSError, RuntimeError) as exc:
        QMessageBox.critical(None, translate(None, "Cannot start DreamApp"), translate(None, str(exc)))
        return 1
    try:
        try:
            from .bitmap_boot_probe import BitmapBootProbe

            window = MainWindow(
                base / "DreamPad" / "profiles.json",
                device_probe_factory=BitmapBootProbe,
            )
        except (OSError, UnicodeError, ValueError) as exc:
            QMessageBox.critical(None, translate(None, "Cannot start DreamApp"), translate(None, str(exc)))
            return 1
        application.setWindowIcon(window.windowIcon())
        window.show_at_startup()
        return application.exec()
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
