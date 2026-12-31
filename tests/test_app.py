import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QIcon, QImage, QMouseEvent, QPainter, QPalette, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QBoxLayout, QColorDialog, QDialog, QFileDialog, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton, QStyleOptionViewItem, QSystemTrayIcon, QWidget

from dreampad import __version__
from PySide6.QtSerialPort import QSerialPortInfo

from dreampad.app import (
    ButtonDialog, FooterNavigationConfig, MainWindow, MoveButtonDialog, SerialPortDialog,
    acquire_instance_lock, display_page_key, main,
    load_footer_navigation, save_footer_navigation,
)
from dreampad.device_probe import DeviceInfo, DeviceMetrics, DeviceProbe
from dreampad.freecad_profile import PROFILE_NAME
from dreampad.preview import PAGE_SIZE, ProfilePreview
from dreampad.preview import FOLDER_ICON, FOLDER_PREVIEW_ICON_SIZE
from dreampad.profiles import HOME_SIZE, Button, Page, Profile, is_health_page, load, save


@pytest.fixture(autouse=True)
def confirm_window_close(monkeypatch):
    original = QMessageBox.question

    def question(parent, title, *args, **kwargs):
        if title in ("System tray unavailable", "Unsaved changes"):
            return QMessageBox.StandardButton.Yes
        return original(parent, title, *args, **kwargs)

    monkeypatch.setattr(QMessageBox, "question", question)


def test_application_version_is_displayed_in_top_right_header(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")

    assert window.version_label.text() == f"v {__version__}"
    assert window.version_label.alignment() & Qt.AlignmentFlag.AlignRight

    window.close()
    app.processEvents()


def test_offline_page_and_footer_edits_are_blocked_but_page_selection_remains_available(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    profile = Profile("p", "Profile", (), pages=(
        Page("First", (None,) * PAGE_SIZE, id="first"),
        Page("Second", (None,) * PAGE_SIZE, id="second"),
    ))
    window.profiles = [profile]
    window.refresh(0)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    assert not window.page_menu_button.isEnabled()
    assert not window.grid_tiles[0].isEnabled()
    assert not window.footer_editor.isEnabled()
    window.page_selector.setCurrentIndex(1)
    assert window.profiles[0].selected_page_index == 1
    assert load(window.path)[0].selected_page_index == 1
    updated = replace(window.profiles[0], pages=(replace(profile.pages[0], name="Changed"), profile.pages[1]))
    assert not window.persist([updated], 0)
    assert load(window.path)[0].pages[0].name == "First"
    assert not window.save_footer_buttons((FooterNavigationConfig("p", "first"), FooterNavigationConfig()))
    assert len(warnings) == 2
    window.close()
    app.processEvents()


def test_page_and_footer_edits_resume_after_device_connects(tmp_path):
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: DeviceProbe(parent, port))
    profile = Profile("p", "Profile", (), pages=(Page("First", (None,) * PAGE_SIZE, id="first"),))
    window.profiles = [profile]
    window.refresh(0)
    port.opened = True
    window.device_probe.connected = True
    window.device_probe.status_changed.emit("Device: connected")
    assert window.page_menu_button.isEnabled()
    assert window.grid_tiles[0].isEnabled()
    assert window.footer_editor.isEnabled()
    updated = replace(profile, pages=(replace(profile.pages[0], name="Changed"),))
    assert window.persist([updated], 0)
    assert load(window.path)[0].pages[0].name == "Changed"
    assert window.save_footer_buttons((FooterNavigationConfig("p", "first"), FooterNavigationConfig()))
    assert load_footer_navigation(window.theme_path)[0].target_page_id == "first"
    window.close()
    app.processEvents()


def test_cache_named_pages_are_editable_only_with_new_firmware_capability(tmp_path):
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: DeviceProbe(parent, port))
    home = Profile("p", "Home", (), pages=(
        Page("Home", (None,) * PAGE_SIZE, kind="home", id="home"),
        Page("Cache 1", (None,) * PAGE_SIZE, id="cache"),
    ))
    window.profiles = [home]
    port.opened = True
    window.device_probe.connected = True
    window.refresh(0)
    window.page_selector.setCurrentIndex(1)
    assert not window.grid_tiles[0].isEnabled()
    assert not window.rename_page_button.isEnabled()
    window.device_probe.capabilities = frozenset({"cache-pages-free-v1"})
    window.update_page_send_enabled()
    assert window.grid_tiles[0].isEnabled()
    assert window.rename_page_button.isEnabled()
    assert window.update_buttons((Button("b", "Button", shortcut="Ctrl+A"),))
    assert window.profiles[0].pages[1].slots[0] == "b"
    window.device_probe.capabilities = frozenset()
    window.update_page_send_enabled()
    assert not window.grid_tiles[0].isEnabled()
    window.close()
    app.processEvents()


def test_button_editor_keeps_draft_until_device_reconnects(tmp_path, monkeypatch):
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: DeviceProbe(parent, port))
    port.opened = True
    window.device_probe.connected = True
    window.update_page_send_enabled()
    dialog = window.create_button_editor(Button("b", "Before", shortcut="Ctrl+A"))
    dialog.name.setText("Unsaved draft")
    assert dialog.save_button.isEnabled()
    port.opened = False
    window.device_probe.connected = False
    window.update_page_send_enabled()
    assert not dialog.save_button.isEnabled()
    assert dialog.name.text() == "Unsaved draft"
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert warnings
    port.opened = True
    window.device_probe.connected = True
    window.update_page_send_enabled()
    assert dialog.save_button.isEnabled()
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().name == "Unsaved draft"
    window.close()
    app.processEvents()


def test_page_name_draft_is_preserved_if_connection_drops_during_dialog(tmp_path, monkeypatch):
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: DeviceProbe(parent, port))
    port.opened = True
    window.device_probe.connected = True
    values = []

    def get_text(*_args, **kwargs):
        values.append(kwargs["text"])
        if len(values) == 1:
            port.opened = False
            window.device_probe.connected = False
            return "Draft page", True
        port.opened = True
        window.device_probe.connected = True
        return kwargs["text"], True

    monkeypatch.setattr(QInputDialog, "getText", get_text)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: None)
    assert window.request_page_name("Rename page", "Original") == "Draft page"
    assert values == ["Original", "Draft page"]
    window.close()
    app.processEvents()


def test_offline_import_and_extension_operations_do_not_start(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: pytest.fail("opened a file dialog"))
    window.import_profiles()
    window.install_extension_file()
    window.install_extension(b"unused")
    window.remove_extension()
    assert len(warnings) == 4
    window.close()
    app.processEvents()


def test_navigation_button_dialog_selects_profile_and_preserves_missing_targets():
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    profile = Profile("p", "CAD", (), pages=(Page("Views", (None,) * PAGE_SIZE),))
    dialog = ButtonDialog(Button("link", "Go"), parent, profiles=[profile])
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("navigate"))
    dialog.target_profile.setCurrentIndex(dialog.target_profile.findData("p"))
    dialog.target_page.setCurrentIndex(dialog.target_page.findData(profile.pages[0].id))
    assert dialog.value().target_profile_id == "p"
    assert dialog.value().target_page_id == profile.pages[0].id
    missing = replace(dialog.value(), target_page_id="deleted")
    dialog.close()
    dialog = ButtonDialog(missing, parent, profiles=[profile])
    assert "Missing page" in dialog.target_page.currentText()
    assert dialog.value().target_page_id == "deleted"
    dialog.close()
    parent.close()
    app.processEvents()


def test_footer_navigation_settings_round_trip_and_reject_malformed_values(tmp_path):
    settings_path = tmp_path / "settings.ini"
    config = (
        FooterNavigationConfig("profile-a", "page-a", "dreampad:color-picker"),
        FooterNavigationConfig(),
    )
    save_footer_navigation(settings_path, config)
    assert load_footer_navigation(settings_path) == config

    settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
    legacy = [
        ["profile-a", "page-a", "dreampad:color-picker"],
        ["", "", ""],
    ]
    settings.setValue("navigation/footer_buttons", json.dumps(legacy))
    settings.sync()
    assert load_footer_navigation(settings_path) == config

    settings_path.write_text("[navigation]\nfooter_buttons=not-json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="footer navigation"):
        load_footer_navigation(settings_path)


def test_footer_navigation_request_selects_and_sends_saved_target(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    source = Profile("source", "Source", (), pages=(Page("Main", (None,) * PAGE_SIZE),))
    target = Profile("target", "CAD", (), pages=(
        Page("Overview", (None,) * PAGE_SIZE),
        Page("Sketch", (None,) * PAGE_SIZE),
    ))
    window.profiles = [source, target]
    window.refresh(0)
    window.footer_navigation = (
        FooterNavigationConfig(target.id, target.pages[1].id),
        FooterNavigationConfig(),
    )
    window.sync_footer_navigation()
    assert window.device_probe.footer_buttons[0].label == "Sketch"
    window._displayed_page = ("a" * 32, display_page_key(source, 0), 1)
    window.foreground_profile = source
    sent = []

    def send_page(profile, index):
        sent.append((profile.id, index))
        window.device_probe.pending_transfer = ("b" * 32, index)

    monkeypatch.setattr(window, "send_profile_page", send_page)

    window.on_footer_navigation_requested("a" * 32, 0)

    assert sent == [(target.id, 1)]
    assert window.profiles[1].selected_page_index == 1
    assert window._navigation_override == (target.id, source.id)
    window.device_probe.pending_transfer = None
    window.close()
    app.processEvents()


@pytest.mark.parametrize("as_action", [False, True])
def test_footer_same_page_does_not_send_it_again(tmp_path, monkeypatch, as_action):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = Profile("p", "Profile", (), pages=(
        Page("First", (None,) * PAGE_SIZE, id="first"),
        Page("Favorites", (None,) * PAGE_SIZE, id="favorites"),
    ))
    window.profiles = [profile]
    window.refresh(0)
    window.auto_send_profile.setChecked(True)

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            return None

    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"footer-nav-v1"})
    link = Button("link", "Favorites", action_type="navigate",
                  target_profile_id=profile.id, target_page_id="favorites")
    target = FooterNavigationConfig(button=link) if as_action else FooterNavigationConfig(profile.id, "favorites")
    window.footer_navigation = (target, FooterNavigationConfig())
    transfer = "a" * 32
    window._displayed_page = (transfer, display_page_key(profile, 1), len(profile.pages))
    sent = []
    monkeypatch.setattr(window, "send_profile_page", lambda selected, index: sent.append((selected.id, index)))

    window.on_footer_navigation_requested(transfer, 0)
    assert sent == []
    assert window.profiles[0].selected_page_index == 1
    assert window._navigation_override == (profile.id, None)

    window.footer_navigation = (FooterNavigationConfig(profile.id, "first"), FooterNavigationConfig())
    window.on_footer_navigation_requested(transfer, 0)
    assert sent == [(profile.id, 0)]
    window.close()
    app.processEvents()


def test_footer_resends_when_displayed_page_content_changed(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    original = Profile("p", "Profile", (), pages=(Page("Before", (None,) * PAGE_SIZE, id="page"),))
    window.profiles = [original]
    window.refresh(0)

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            return None

    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window._displayed_page = ("a" * 32, display_page_key(original, 0), 1)
    window.profiles = [replace(original, pages=(replace(original.pages[0], name="After"),))]
    window.footer_navigation = (FooterNavigationConfig(original.id, "page"), FooterNavigationConfig())
    sent = []
    monkeypatch.setattr(window, "send_profile_page", lambda selected, index: sent.append((selected.id, index)))
    window.on_footer_navigation_requested("a" * 32, 0)
    assert sent == [(original.id, 0)]
    window.close()
    app.processEvents()


def test_home_button_does_not_resend_current_target(tmp_path, monkeypatch):
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: DeviceProbe(parent, port))
    window.timer.stop()
    profile = Profile("p", "Profile", (), pages=(Page("Landing", (None,) * PAGE_SIZE, id="landing"),))
    window.profiles = [profile]
    window.refresh(0)
    window.home_target = (profile.id, "landing")
    window.auto_send_profile.setChecked(True)
    port.opened = True
    window.device_probe.connected = True
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 1)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "")
    monkeypatch.setattr(window, "resolve_foreground_profile", lambda _executable: ("", None))
    sent = []
    monkeypatch.setattr(window, "send_profile_page", lambda selected, index: sent.append((selected.id, index)))
    window.on_device_home_requested("a" * 32)
    assert sent == []
    assert window._navigation_override == (profile.id, None)
    window.close()
    app.processEvents()


def test_device_page_navigation_starts_transfer_before_refreshing_editor(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    source = Profile("source", "Source", (), pages=(
        Page("Main", (None,) * PAGE_SIZE),
        Page("Next", (None,) * PAGE_SIZE),
    ))
    target = Profile("target", "Target", (), pages=(Page("Landing", (None,) * PAGE_SIZE),))
    window.profiles = [source, target]
    window.refresh(0)
    window._displayed_page = ("a" * 32, display_page_key(source, 0), 2)
    window.footer_navigation = (
        FooterNavigationConfig(target.id, target.pages[0].id),
        FooterNavigationConfig(),
    )
    events = []
    monkeypatch.setattr(window, "send_profile_page", lambda *_args: events.append("send"))
    monkeypatch.setattr(window, "render_page_buttons", lambda: events.append("render"))

    window.on_device_page_requested("a" * 32, 1)
    assert events == ["send", "render"]

    window.list.setCurrentRow(1)
    events.clear()
    window._displayed_page = ("b" * 32, display_page_key(source, 0), 2)
    window.on_footer_navigation_requested("b" * 32, 0)
    assert events == ["send", "render"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_footer_actions_are_saved_swappable_and_executable(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    profile = Profile("home", "Home", (), pages=(Page("Main", (None,) * PAGE_SIZE),))
    window.profiles = [profile]
    window.refresh(0)
    buttons = (
        FooterNavigationConfig(button=Button("footer-search", "Search", shortcut="Ctrl+F")),
        FooterNavigationConfig(button=Button("footer-mute", "Mute", shortcut="VolumeMute")),
    )
    assert window.save_footer_buttons(buttons)
    assert load_footer_navigation(window.theme_path) == buttons
    assert window.footer_slots[0].text() == "Search"
    assert window.device_probe.footer_buttons[0].label == "Search"

    window.move_footer_button(0, 1)
    assert window.footer_navigation == (buttons[1], buttons[0])
    assert load_footer_navigation(window.theme_path) == (buttons[1], buttons[0])

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            return None

    executed = []
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "unknown.exe")
    monkeypatch.setattr("dreampad.app.send_shortcut", executed.append)
    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"footer-nav-v1"})
    window.enable_actions.setEnabled(True)
    window.enable_actions.setChecked(True)
    transfer = "a" * 32
    window._displayed_page = (transfer, display_page_key(profile, 0), 1)
    window.on_footer_navigation_requested(transfer, 1)
    assert executed == ["Ctrl+F"]

    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_footer_action_drag_is_allowed_while_health_page_is_selected(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    row = window.list.currentRow()
    profile = window.profiles[row]
    health_page = next(index for index, page in enumerate(profile.pages) if page.kind == "health")
    window.page_selector.setCurrentIndex(health_page)
    template = Button("footer-action", "Footer action", shortcut="Ctrl+F")
    assert is_health_page(profile, health_page)
    assert not window.begin_action_drag(template)
    assert window.begin_action_drag(template, allow_health_page=True)
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_settings_footer_editor_is_resizable_searchable_and_localized(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.resize(1180, 780)
    window.show_workspace_page(3)
    window.show()
    app.processEvents()

    assert window.general_settings_panel.isHidden()
    window.general_settings_button.click()
    assert window.general_settings_panel.isVisible()
    window.general_settings_button.click()
    assert window.general_settings_panel.isHidden()
    assert not window.display_brightness.isVisible()
    window.device_settings_button.click()
    assert window.display_brightness.isVisible()
    window.device_settings_button.click()
    assert not window.footer_editor.isVisible()
    window.footer_settings_button.click()
    assert window.footer_editor.isVisible()
    app.processEvents()

    splitter = window.footer_editor
    assert splitter.count() == 2
    assert splitter.widget(0).isAncestorOf(window.footer_slots[0])
    assert splitter.widget(1).isAncestorOf(window.footer_action_list)
    assert abs(splitter.sizes()[0] - splitter.sizes()[1]) <= 1
    assert window.footer_action_list.height() > 190
    assert [slot.text() for slot in window.footer_slots] == ["+", "+"]
    original_size = splitter.sizes()[0]
    splitter.moveSplitter(original_size + 80, 1)
    assert splitter.sizes()[0] > original_size

    item = window.footer_action_list.item(0)
    assert " / " in item.text()
    window.footer_action_search.setText(item.text())
    assert not item.isHidden()
    assert any(window.footer_action_list.item(row).isHidden()
               for row in range(window.footer_action_list.count()))
    assert window.begin_action_drag(item.data(Qt.ItemDataRole.UserRole), allow_health_page=True)
    assert window.can_drop_footer_action(window.footer_action_list, 0)

    window.display_language = "pl"
    window.retranslate()
    assert window.general_settings_button.text() == "Ustawienia ogólne"
    assert window.footer_settings_button.text() == "Przyciski dolnego paska"
    assert window.footer_fixed_buttons[0].accessibleName() == "Poprzednia"
    window.display_language = "en"
    window.close()
    app.processEvents()


def test_workspace_navigation_and_profile_selector(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    assert window.workspace_pages.currentIndex() == 0
    window.workspace_navigation[1].click()
    assert window.workspace_pages.currentIndex() == 1
    assert window.workspace_navigation[1].isChecked()
    window.profile_selector.setCurrentIndex(1)
    assert window.list.currentRow() == 1
    assert window.name.text() == window.profiles[1].name
    window.list.setCurrentRow(0)
    assert window.profile_selector.currentIndex() == 0
    assert window.action_indicator.text() == "Device actions: unavailable"
    assert all(action.text() != "FreeCAD preset" for action in window.profile_menu.actions())
    window.close()
    app.processEvents()


def test_startup_and_restore_fit_the_available_screen(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    area = app.primaryScreen().availableGeometry()
    window.resize(area.width() + 200, area.height() + 100)
    window.move(area.right() + 500, area.bottom() + 500)
    window.show_at_startup()
    assert window.isVisible() and area.contains(window.frameGeometry())
    window.hide()
    window.move(area.left() - 3000, area.top() - 1000)
    window.restore_window()
    assert area.contains(window.frameGeometry())
    window._quit_requested = True
    window.close()


@pytest.mark.parametrize("available", [True, False])
def test_tray_startup_is_persistent_and_requires_a_tray(tmp_path, monkeypatch, available):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.start_in_tray.click()
    window._quit_requested = True
    window.close()
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: available)
    window = MainWindow(path)
    window.show_at_startup()
    assert window.isVisible() != available
    window.restore_window()
    assert window.isVisible()
    window._quit_requested = True
    window.close()


def test_extensions_workspace_places_marketplace_left_and_installed_right(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.workspace_navigation[4].click()
    assert window.workspace_pages.currentIndex() == 4
    window.resize(1200, 800)
    window.show()
    app.processEvents()
    left = window.extensions_columns.widget(0)
    right = window.extensions_columns.widget(1)
    assert left is not None and left.objectName() == "marketplaceSection"
    assert right is not None and right.objectName() == "installedSection"
    assert window.extensions_columns.orientation() == Qt.Orientation.Horizontal
    previous_sizes = window.extensions_columns.sizes()
    assert abs(previous_sizes[0] - previous_sizes[1]) <= 1
    window.extensions_columns.moveSplitter(previous_sizes[0] - 100, 1)
    app.processEvents()
    assert window.extensions_columns.sizes()[0] < previous_sizes[0]
    assert window.extension_catalog_list.maximumHeight() > 145
    assert window.extensions_list.maximumHeight() > 105
    assert window.extension_catalog_list.height() > 145
    assert window.extensions_list.height() > 105
    window.resize(900, 800)
    app.processEvents()
    assert window.extensions_columns.orientation() == Qt.Orientation.Horizontal
    assert not hasattr(window, "extension_install_freecad")
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_installing_newer_extension_offers_update_and_preserves_profile(tmp_path, monkeypatch):
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile

    from dreampad.freecad_package import build_freecad_package
    from dreampad.plugin_install import installed_plugins

    app = QApplication.instance() or QApplication([])
    questions = []
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda parent, title, message, *args, **kwargs: (
            questions.append((title, message)) or QMessageBox.StandardButton.Yes
        ),
    )
    window = MainWindow(tmp_path / "profiles.json")
    data = build_freecad_package()
    window.install_extension(data)
    created = next(profile for profile in window.profiles if profile.name == PROFILE_NAME)
    new_data = BytesIO()
    with ZipFile(BytesIO(data)) as source, ZipFile(new_data, "w", ZIP_DEFLATED) as archive:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.3"
                contents = json.dumps(manifest).encode()
            archive.writestr(name, contents)
    window.install_extension(new_data.getvalue())
    updated = next(profile for profile in window.profiles if profile.name == PROFILE_NAME)
    assert updated.id == created.id
    assert updated.pages == created.pages
    assert installed_plugins(window.path)[0].version == "1.0.3"
    assert any("1.0.3" in message and "preserved" in message for _, message in questions)
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_marketplace_loads_and_installs_a_reviewed_package(tmp_path, monkeypatch):
    from dreampad.freecad_package import build_freecad_package
    from dreampad.plugin_package import read_package

    data = build_freecad_package()
    plugin = read_package(data)
    catalog = json.dumps({"schema_version": 1, "plugins": [{
        "id": plugin.identifier, "version": plugin.version, "name": plugin.name, "author": plugin.author,
        "description": plugin.description, "license": plugin.license, "package": "packages/1/",
    }]}).encode()

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            payload = catalog if self.path == "/catalog.json" else data
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    app = QApplication.instance() or QApplication([])
    errors = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args, **kwargs: errors.append(str(args[2])))
    window = MainWindow(tmp_path / "profiles.json")
    try:
        window.extension_catalog_url.setText(f"http://127.0.0.1:{server.server_port}/catalog.json")
        window.extension_catalog_refresh.click()
        deadline = time.monotonic() + 10
        while window.extension_catalog_list.count() == 0 and not errors and time.monotonic() < deadline:
            time.sleep(0.02)
            app.processEvents()
        assert window.extension_catalog_list.count() == 1, errors
        assert window.extension_catalog_list.expanded_item is None
        window.extension_catalog_list.setCurrentRow(0)
        assert window.extension_catalog_install.isEnabled()
        assert window.extension_catalog_list.currentRow() == 0
        assert window.extension_catalog_status.isHidden()
        assert not window.extension_catalog_refresh.icon().isNull()
        assert window.extension_catalog_refresh.accessibleDescription() == "Marketplace: loaded"
        window.extension_catalog_search.setText("not present")
        assert window.extension_catalog_list.count() == 0
        assert not window.extension_catalog_install.isEnabled()
        window.extension_catalog_search.setText("freecad")
        assert window.extension_catalog_list.count() == 1
        window.extension_catalog_list.setCurrentRow(0)
        assert plugin.description in window.extension_catalog_details.text()
        assert plugin.description in window.extension_catalog_details.toolTip()
        assert window.extension_catalog_details.wordWrap()
        window.extension_catalog_install.click()
        deadline = time.monotonic() + 10
        while window.extensions_list.count() == 0 and not errors and time.monotonic() < deadline:
            time.sleep(0.02)
            app.processEvents()
        assert window.extensions_list.count() == 1, (errors, requests, window.extension_catalog_status.text(),
                                                     window.extension_catalog_refresh.isEnabled())
        assert any(profile.name == PROFILE_NAME for profile in window.profiles)
    finally:
        window.close()
        app.processEvents()
        server.shutdown()
        server.server_close()
        thread.join()


def test_workspace_navigation_can_be_activated_with_keyboard(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    button = window.workspace_navigation[1]
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert window.workspace_pages.currentIndex() == 1
    window.close()
    app.processEvents()


def test_connection_options_are_available_from_left_navigation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    calls = []
    monkeypatch.setattr(MainWindow, "connect_usb", lambda self: calls.append("usb"))
    monkeypatch.setattr(MainWindow, "disconnect_usb", lambda self: calls.append("disconnect"))
    window = MainWindow(tmp_path / "profiles.json")

    assert window.workspace_navigation[2].text() == "Connections"
    window.workspace_navigation[2].click()
    assert window.workspace_pages.currentIndex() == 2
    window.connect_usb_button.click()
    window.disconnect_usb_button.click()

    assert calls == ["usb", "disconnect"]
    assert not any("Bluetooth" in button.text() for button in window.findChildren(QPushButton))
    assert not any(button.text() == "Connections..." for button in window.findChildren(QPushButton))
    window.close()
    app.processEvents()


def test_profile_selection_does_not_discard_unsaved_edits(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    window.name.setText("Unsaved")
    window.profile_selector.setCurrentIndex(1)
    assert window.list.currentRow() == 0
    assert window.profile_selector.currentIndex() == 0
    assert window.name.text() == "Unsaved"
    window.list.setCurrentRow(1)
    assert window.list.currentRow() == 0
    assert window.name.text() == "Unsaved"
    assert len(warnings) == 2
    window.close()
    app.processEvents()


def test_language_switch_preserves_edits_and_user_names(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.name.setText("Unsaved")
    window.grid_tiles[0].setText("Save")
    current_profile = window.profile_selector.currentText()
    window.language_selector.setCurrentIndex(window.language_selector.findData("pl"))
    assert window.windowTitle() == "DreamApp — menedżer profili"
    assert any(label.text() == "DreamApp" for label in window.findChildren(QLabel))
    assert any(label.text() == "Twoje narzędzia, za dotknięciem" for label in window.findChildren(QLabel))
    assert window.workspace_navigation[0].text() == "Układ"
    assert window.workspace_navigation[2].text() == "Połączenia"
    assert window.connect_usb_button.text() == "Połącz przez USB"
    assert window.name.text() == "Unsaved"
    assert window.profile_selector.currentText() == current_profile
    assert window.grid_tiles[0].text() == "Save"
    assert window.action_indicator.text() == "Akcje urządzenia: niedostępne"
    window.language_selector.setCurrentIndex(window.language_selector.findData("en"))
    assert window.windowTitle() == "DreamApp — Profile Manager"
    assert any(label.text() == "Your tools, at a touch" for label in window.findChildren(QLabel))
    assert window.workspace_navigation[0].text() == "Layout"
    assert window.workspace_navigation[2].text() == "Connections"
    assert window.name.text() == "Unsaved"
    window.close()
    reloaded = MainWindow(path)
    assert reloaded.language == "en"
    reloaded.close()
    app.processEvents()


def test_system_polish_language_translates_status_and_editor(tmp_path, monkeypatch):
    from dreampad import localization

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(localization, "system_language", lambda: "pl")
    window = MainWindow(tmp_path / "profiles.json")
    assert window.workspace_navigation[0].text() == "Układ"
    window.status.setText("Device: cannot open COM3: access denied")
    assert window.status.text() == "Urządzenie: nie można otworzyć COM3: access denied"
    dialog = ButtonDialog(Button("id", "Save"), window, profiles=window.profiles)
    window.localize_dialog(dialog)
    assert dialog.windowTitle() == "Konfiguracja przycisku"
    assert dialog.name.text() == "Save"
    assert dialog.action_type.findData("navigate") >= 0
    assert "Nawigacja" in dialog.action_type.itemText(dialog.action_type.findData("navigate"))
    message = QMessageBox()
    message.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    assert any("Tak" in button.text() for button in message.buttons())
    message.close()
    dialog.close()
    window.language_selector.setCurrentIndex(window.language_selector.findData("en"))
    assert window.status.text() == "Device: cannot open COM3: access denied"
    window.close()
    app.processEvents()


def test_language_save_error_keeps_previous_language_and_edits(tmp_path, monkeypatch):
    from dreampad import localization

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.name.setText("Unsaved")
    errors = []
    monkeypatch.setattr(localization, "save_language", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window.language_selector.setCurrentIndex(window.language_selector.findData("pl"))
    assert window.language == "system"
    assert window.display_language == "en"
    assert window.language_selector.currentData() == "system"
    assert window.name.text() == "Unsaved"
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


def test_language_save_error_restores_qt_translation(tmp_path, monkeypatch):
    from dreampad import localization

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(localization, "system_language", lambda: "pl")
    window = MainWindow(tmp_path / "profiles.json")
    errors = []
    monkeypatch.setattr(localization, "save_language", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window.language_selector.setCurrentIndex(window.language_selector.findData("en"))
    assert window.display_language == "pl"
    assert window.qt_translator is not None
    box = QMessageBox()
    box.setStandardButtons(QMessageBox.StandardButton.Yes)
    assert "Tak" in box.button(QMessageBox.StandardButton.Yes).text()
    box.close()
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


def test_polish_quit_warning_is_localized_and_cancellable(tmp_path, monkeypatch):
    from dreampad import localization

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(localization, "system_language", lambda: "pl")
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    messages = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: messages.append(args) or QMessageBox.StandardButton.No)
    assert not window.close()
    assert messages[0][1] == "Zasobnik systemowy niedostępny"
    assert "Zakończyć DreamApp?" in messages[0][2]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.close()
    app.processEvents()


def test_polish_button_validation_error_is_localized(tmp_path, monkeypatch):
    from dreampad import localization

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(localization, "system_language", lambda: "pl")
    window = MainWindow(tmp_path / "profiles.json")
    dialog = ButtonDialog(Button("id", "Go", action_type="navigate"), window, profiles=window.profiles)
    window.localize_dialog(dialog)
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(args))
    dialog.accept()
    assert messages[-1][1] == "Błąd przycisku"
    assert messages[-1][2] == "Wybierz profil i stronę docelową."
    dialog.close()
    window.close()
    app.processEvents()


def test_shortcut_field_accepts_typing_and_keyboard_presets(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    dialog = ButtonDialog(Button("id", "Test"), window)
    dialog.set_step(1)
    dialog.show()
    app.processEvents()
    assert dialog.shortcut.isHidden()
    assert not dialog.keyboard_preset.isHidden()
    editor = dialog.keyboard_preset.lineEdit()
    editor.selectAll()
    QTest.keyClicks(editor, "Ctrl+S")
    assert dialog.value().shortcut == "Ctrl+S"
    index = dialog.keyboard_preset.findData("VolumeUp")
    assert index > 0
    dialog.keyboard_preset.setCurrentIndex(index)
    assert dialog.value().shortcut == "VolumeUp"
    assert dialog.keyboard_preset.currentText() == "VolumeUp"
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("macro"))
    assert not dialog.shortcut.isHidden()
    assert dialog.keyboard_preset.isHidden()
    assert dialog.shortcut.text() == "VolumeUp"
    dialog.close()
    window.close()
    app.processEvents()


def test_button_wizard_shows_only_action_fields_and_preserves_cancelled_navigation(monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    profile = Profile("p", "CAD", (), pages=(Page("Views", (None,) * PAGE_SIZE),))
    dialog = ButtonDialog(Button("link", "Go", shortcut="Ctrl+S"), parent, profiles=[profile])
    assert dialog.action_form.isRowVisible(dialog.keyboard_preset)
    assert not dialog.action_form.isRowVisible(dialog.shortcut)
    assert not dialog.action_form.isRowVisible(dialog.website_url)
    dialog.set_step(1)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("website"))
    assert dialog.action_form.isRowVisible(dialog.website_url)
    assert not dialog.action_form.isRowVisible(dialog.keyboard_preset)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("script"))
    assert dialog.action_form.isRowVisible(dialog.script_path.parentWidget())
    assert not dialog.action_form.isRowVisible(dialog.website_url)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("navigate"))
    assert dialog.action_form.isRowVisible(dialog.navigation_target)
    dialog.target_profile.setCurrentIndex(dialog.target_profile.findData("p"))
    dialog.target_page.setCurrentIndex(dialog.target_page.findData(profile.pages[0].id))
    def cancel():
        dialog.target_profile.setCurrentIndex(0)
        return QDialog.DialogCode.Rejected
    monkeypatch.setattr(dialog.navigation_dialog, "exec", cancel)
    dialog.choose_navigation_target()
    assert dialog.value().target_profile_id == "p"
    assert dialog.value().target_page_id == profile.pages[0].id
    assert dialog.value().shortcut == "Ctrl+S"
    dialog.close()
    parent.close()
    app.processEvents()


def test_navigation_reports_missing_profile_and_failed_page_preparation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    target = window.profiles[1]
    link = Button("link", "Go", action_type="navigate",
                  target_profile_id="missing", target_page_id=target.pages[0].id)
    window.navigate_to_button_target(link)
    assert "profile no longer exists" in window.button_event_status.text()
    link = replace(link, target_profile_id=target.id)

    def fail_prepare(*_args):
        raise ValueError("icon unavailable")

    monkeypatch.setattr(window, "device_page_buttons", fail_prepare)
    window.navigate_to_button_target(link)
    assert "icon unavailable" in window.page_transfer_status.text()
    assert "cannot send" in window.button_event_status.text()
    assert window._navigation_override is None
    window.close()
    app.processEvents()


def test_serial_port_dialog_selects_detected_or_manual_port_and_refreshes(monkeypatch):
    app = QApplication.instance() or QApplication([])

    class PortInfo:
        def __init__(self, name, description):
            self.name = name
            self.description_text = description

        def portName(self):
            return self.name

        def description(self):
            return self.description_text

    ports = [PortInfo("COM3", "USB Serial"), PortInfo("COM10", "")]
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: ports)
    parent = QWidget()
    dialog = SerialPortDialog(parent)
    assert all("authenticat" not in label.text().lower() for label in dialog.findChildren(QLabel))
    assert dialog.port_name.text() == ""
    assert dialog.detected_ports.count() == 3
    dialog.detected_ports.setCurrentIndex(1)
    assert dialog.port_name.text() == "COM3"
    dialog.port_name.setText("  COM12  ")
    ports.clear()
    dialog.refresh_ports()
    assert dialog.port_name.text() == "  COM12  "
    assert dialog.detected_ports.count() == 1
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_port() == "COM12"
    dialog.close()
    parent.close()
    app.processEvents()


def test_serial_port_dialog_rejects_empty_selection(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: [])
    messages = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: messages.append(args[-1]))
    parent = QWidget()
    dialog = SerialPortDialog(parent)
    dialog.port_name.setText("  ")
    dialog.accept()
    assert dialog.result() != QDialog.DialogCode.Accepted
    assert messages
    dialog.close()
    parent.close()
    app.processEvents()


def test_connect_usb_only_opens_the_confirmed_port(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: [])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    opened = []
    monkeypatch.setattr(window.device_probe, "open", lambda name: opened.append(name))
    monkeypatch.setattr(SerialPortDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    window.connect_usb()
    assert not opened

    def select_manual(dialog):
        dialog.port_name.setText(" COM9 ")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(SerialPortDialog, "exec", select_manual)
    window.connect_usb()
    assert opened == ["COM9"]
    window.close()
    app.processEvents()


def test_instance_lock_prevents_concurrent_access_and_releases(tmp_path):
    path = tmp_path / "DreamPad" / "app.lock"
    first = acquire_instance_lock(path)
    try:
        with pytest.raises(RuntimeError, match="already running"):
            acquire_instance_lock(path)
    finally:
        first.unlock()
    second = acquire_instance_lock(path)
    second.unlock()


def test_instance_lock_recovers_after_process_crash(tmp_path):
    path = tmp_path / "app.lock"
    code = (
        "import os, sys; from PySide6.QtCore import QLockFile; "
        "lock = QLockFile(sys.argv[1]); lock.setStaleLockTime(0); "
        "assert lock.tryLock(0); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    lock = acquire_instance_lock(path)
    lock.unlock()


def test_instance_lock_blocks_another_process(tmp_path):
    path = tmp_path / "app.lock"
    code = (
        "import sys; from PySide6.QtCore import QLockFile; "
        "lock = QLockFile(sys.argv[1]); lock.setStaleLockTime(0); "
        "assert lock.tryLock(0); print('ready', flush=True); input(); lock.unlock()"
    )
    process = subprocess.Popen(
        [sys.executable, "-c", code, str(path)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        assert process.stdout.readline().strip() == "ready"
        with pytest.raises(RuntimeError, match="already running"):
            acquire_instance_lock(path)
    finally:
        process.communicate(input="\n", timeout=10)
    assert process.returncode == 0
    lock = acquire_instance_lock(path)
    lock.unlock()


def test_instance_lock_reports_unwritable_location(tmp_path):
    parent = tmp_path / "not-a-directory"
    parent.write_text("file", encoding="utf-8")
    with pytest.raises(OSError):
        acquire_instance_lock(parent / "app.lock")


def test_main_reports_running_instance_without_opening_profiles(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("dreampad.app.QApplication", lambda _args: app)
    monkeypatch.setattr("dreampad.app.MainWindow", lambda _path: pytest.fail("Opened a second window"))
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    lock = acquire_instance_lock(tmp_path / "DreamPad" / "app.lock")
    try:
        assert main() == 1
        assert errors and "already running" in errors[0]
        assert not (tmp_path / "DreamPad" / "profiles.json").exists()
    finally:
        lock.unlock()


def test_main_releases_instance_lock_when_startup_fails(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("dreampad.app.QApplication", lambda _args: app)

    def fail_startup(_path, **_kwargs):
        raise ValueError("invalid")

    monkeypatch.setattr("dreampad.app.MainWindow", fail_startup)
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    assert main() == 1
    assert errors == ["invalid"]
    lock = acquire_instance_lock(tmp_path / "DreamPad" / "app.lock")
    lock.unlock()


def test_window_uses_packaged_application_icon(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    icon = window.windowIcon()
    assert not icon.isNull()
    expected = QIcon(str(Path(__file__).resolve().parents[1] / "desktop" / "dreampad" / "assets" / "dreampad-small.ico"))
    assert icon.pixmap(16, 16).toImage() == expected.pixmap(16, 16).toImage()
    assert not icon.pixmap(64, 64).toImage().isNull()
    window.close()
    app.processEvents()


def test_missing_application_icon_is_reported(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("dreampad.app.__file__", str(tmp_path / "app.py"))
    with pytest.raises(ValueError, match="Cannot load application icon"):
        MainWindow(tmp_path / "profiles.json")
    app.processEvents()


def test_tray_hide_restore_and_quit(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    app.processEvents()
    assert window.tray_icon is not None
    assert not window.tray_icon.icon().isNull()
    assert window.tray_icon.icon().pixmap(16, 16).toImage() == window.windowIcon().pixmap(16, 16).toImage()
    window.language_selector.setCurrentIndex(window.language_selector.findData("pl"))
    assert window.tray_icon.toolTip() == "DreamApp"
    assert window.tray_icon.contextMenu().actions()[0].text() == "Otwórz DreamApp"
    assert window.tray_icon.contextMenu().actions()[-1].text() == "Zakończ DreamApp"
    window.name.setText("Unsaved")
    window.hide_to_tray_button.click()
    assert not window.isVisible()
    assert window.timer.isActive()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window.update_foreground()
    assert window.foreground_profile.name == "FreeCAD"
    window.tray_icon.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    app.processEvents()
    assert window.isVisible()
    assert window.name.text() == "Unsaved"

    window.hide_to_tray_button.click()
    window.tray_icon.contextMenu().actions()[0].trigger()
    app.processEvents()
    assert window.isVisible()
    closed = []
    quit_requested = []
    monkeypatch.setattr(window.device_probe, "close", lambda: closed.append(True))
    monkeypatch.setattr(QApplication, "quit", lambda: quit_requested.append(True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.hide_to_tray_button.click()
    window.tray_icon.contextMenu().actions()[-1].trigger()
    assert not window.isVisible()
    assert closed == [True]
    assert quit_requested == [True]
    app.processEvents()


@pytest.mark.parametrize("background", ["tray", "close-to-tray", "minimized"])
def test_background_device_navigation_defers_editor_icons_until_restore(tmp_path, monkeypatch, background):
    import dreampad.app as app_module

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    buttons = (Button("first", "First", icon="dreampad:save"),
               Button("second", "Second", icon="dreampad:open"))
    pages = (Page("First", ("first",) + (None,) * (PAGE_SIZE - 1)),
             Page("Second", ("second",) + (None,) * (PAGE_SIZE - 1)))
    profile = Profile("p", "Profile", (), buttons, pages)
    window.profiles = [profile]
    window.refresh(0)
    window.show()
    app.processEvents()
    window.name.setText("Unsaved")
    if background == "tray":
        window.hide_to_tray()
    elif background == "close-to-tray":
        window.close()
    else:
        window.showMinimized()
    app.processEvents()
    calls = []
    original_load_icon = app_module.load_icon

    def load_icon(*args, **kwargs):
        calls.append(args[0])
        return original_load_icon(*args, **kwargs)

    sent = []
    monkeypatch.setattr(app_module, "load_icon", load_icon)
    monkeypatch.setattr(window, "send_profile_page", lambda selected, index: sent.append((selected.id, index)))
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)
    window.on_device_page_requested("a" * 32, 1)
    window.footer_navigation = (FooterNavigationConfig(profile.id, pages[0].id), FooterNavigationConfig())
    window._displayed_page = ("b" * 32, display_page_key(window.profiles[0], 1), 2)
    window.on_footer_navigation_requested("b" * 32, 0)
    assert sent == [("p", 1), ("p", 0)]
    assert not calls
    assert window._editor_preview_dirty

    window.restore_window()
    app.processEvents()
    assert calls == ["dreampad:save"]
    assert window.buttons.item(0).text() == "First"
    assert window.page_selector.currentIndex() == 0
    assert window.name.text() == "Unsaved"
    assert not window._editor_preview_dirty
    window.quit_from_tray()
    app.processEvents()


def test_tray_unavailable_after_start_does_not_hide_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    errors = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[-1]))
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    window.hide_to_tray_button.click()
    assert window.isVisible()
    assert errors
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.close()
    app.processEvents()


def test_close_to_tray_and_quick_settings(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    app.processEvents()
    window.name.setText("Unsaved")
    assert not window.close()
    assert not window.isVisible()
    assert window.timer.isActive()
    window.update_tray_menu()
    quick_menu = window.tray_icon.contextMenu().actions()[1].menu()
    assert any("USB" in action.text() for action in quick_menu.actions())
    assert not any("Bluetooth" in action.text() for action in quick_menu.actions())
    assert window.tray_auto_send.isChecked() == window.auto_send_profile.isChecked()
    window.tray_auto_send.trigger()
    assert not window.auto_send_profile.isChecked()
    assert not window.tray_actions.isEnabled()
    window.restore_window()
    assert window.name.text() == "Unsaved"
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.quit_from_tray()
    app.processEvents()


def test_close_without_tray_can_be_cancelled(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    app.processEvents()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    assert not window.close()
    assert window.isVisible()
    assert window.timer.isActive()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.close()
    app.processEvents()


def test_hidden_device_errors_are_reported_in_tray(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    messages = []
    monkeypatch.setattr(window.tray_icon, "showMessage", lambda *args: messages.append(args))
    window.show()
    window.hide_to_tray()
    window.device_probe.status_changed.emit("Device: cannot open COM3: access denied")
    assert len(messages) == 1
    assert "COM3" in messages[0][1]
    window.device_probe.page_send_error.emit("Page transfer timed out; device did not acknowledge it.")
    assert len(messages) == 2
    window.quit_from_tray()
    app.processEvents()


def test_tray_unavailable_keeps_normal_window_close(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: False)
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    app.processEvents()
    assert window.tray_icon is None
    assert not window.hide_to_tray_button.isEnabled()
    assert window.hide_to_tray_button.toolTip()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.close()
    assert not window.isVisible()
    app.processEvents()


def test_header_clock_size_setting_persists_and_reports_save_errors(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    assert window.header_clock_size_selector.currentData() == "100"
    window.header_clock_size_selector.setCurrentIndex(window.header_clock_size_selector.findData("50"))
    assert window.device_probe.header_clock_size == "50"
    window.close()
    restored = MainWindow(path)
    assert restored.header_clock_size_selector.currentData() == "50"
    errors = []
    def fail_save(*_args):
        raise OSError("disk full")
    monkeypatch.setattr("dreampad.app.save_header_clock_size", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    restored.header_clock_size_selector.setCurrentIndex(restored.header_clock_size_selector.findData("75"))
    assert restored.header_clock_size_selector.currentData() == "50"
    assert restored.device_probe.header_clock_size == "50"
    assert errors == ["disk full"]
    restored.device_probe.connected = True
    restored.device_probe.capabilities = frozenset({"page-v1"})
    restored.update_page_send_enabled()
    assert not restored.header_clock_size_selector.isEnabled()
    assert "firmware" in restored.header_clock_size_selector.toolTip()
    restored.language_selector.setCurrentIndex(restored.language_selector.findData("pl"))
    assert "nowszego firmware" in restored.header_clock_size_selector.toolTip()
    restored.close()
    app.processEvents()


def test_adaptive_cache_setting_can_be_disabled_without_capability(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("device/local_navigation_enabled", True)
    settings.sync()
    window = MainWindow(path)
    assert window.adaptive_cache_checkbox.isChecked()
    assert window.adaptive_cache_checkbox.isEnabled()
    assert window.adaptive_cache_runtime is None
    window.adaptive_cache_checkbox.click()
    assert not window.adaptive_cache_enabled
    window.close()

    restored = MainWindow(path)
    assert not restored.adaptive_cache_checkbox.isChecked()
    assert not restored.adaptive_cache_checkbox.isEnabled()
    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save_adaptive_cache_enabled", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *_args: None)
    restored.adaptive_cache_checkbox.setChecked(True)
    assert not restored.adaptive_cache_checkbox.isChecked()
    assert not restored.adaptive_cache_enabled
    restored.close()
    app.processEvents()


def test_page_display_setting_persists_and_reports_save_errors(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    assert window.page_display_selector.currentData() == "both"
    window.page_display_selector.setCurrentIndex(window.page_display_selector.findData("name"))
    assert window.device_probe.page_display == "name"
    window.close()
    restored = MainWindow(path)
    assert restored.page_display_selector.currentData() == "name"
    errors = []
    def fail_save(*_args):
        raise OSError("disk full")
    monkeypatch.setattr("dreampad.app.save_page_display", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    restored.page_display_selector.setCurrentIndex(restored.page_display_selector.findData("number"))
    assert restored.page_display_selector.currentData() == "name"
    assert restored.device_probe.page_display == "name"
    assert errors == ["disk full"]
    restored.close()
    app.processEvents()


def test_page_display_unavailable_on_older_firmware(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"page-v1"})
    window.update_page_send_enabled()
    assert not window.page_display_selector.isEnabled()
    assert "firmware" in window.page_display_selector.toolTip()
    window.device_probe.connected = False
    window.update_page_send_enabled()
    assert window.page_display_selector.isEnabled()
    window.close()
    app.processEvents()


def test_theme_changes_preserve_edits_and_survive_restart(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.show()
    app.processEvents()
    assert window.theme_selector.currentData() == "system"
    window.name.setText("Unsaved")
    window.theme_selector.setCurrentIndex(window.theme_selector.findData("dark"))
    app.processEvents()
    dark_text = window.name.palette().text().color().lightness()
    dark_background = window.name.palette().base().color().lightness()
    assert dark_text > dark_background
    assert window.name.text() == "Unsaved"
    dialog = ButtonDialog(Button("id", "Fit"), window)
    dialog.show()
    app.processEvents()
    assert dialog.name.palette().base().color() == window.name.palette().base().color()
    dialog.close()
    window.close()

    reloaded = MainWindow(path)
    reloaded.show()
    app.processEvents()
    assert reloaded.theme_selector.currentData() == "dark"
    reloaded.theme_selector.setCurrentIndex(reloaded.theme_selector.findData("light"))
    app.processEvents()
    light_text = reloaded.name.palette().text().color().lightness()
    light_background = reloaded.name.palette().base().color().lightness()
    assert light_text < light_background
    reloaded.close()
    final = MainWindow(path)
    assert final.theme_selector.currentData() == "light"
    final.theme_selector.setCurrentIndex(final.theme_selector.findData("system"))
    assert final.styleSheet()
    final.close()
    restored = MainWindow(path)
    assert restored.theme_selector.currentData() == "system"
    restored.close()
    app.processEvents()


def test_theme_save_failure_keeps_previous_theme(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    errors = []
    initial_style = window.styleSheet()

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save_theme", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window.theme_selector.setCurrentIndex(window.theme_selector.findData("dark"))
    assert window.theme_selector.currentData() == "system"
    assert window.styleSheet() == initial_style
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_system_theme_updates_without_losing_edits_or_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    system_theme = ["light"]
    monkeypatch.setattr("dreampad.app.resolved_theme", lambda theme: system_theme[0] if theme == "system" else theme)
    window = MainWindow(tmp_path / "profiles.json")
    window.update_buttons((Button("fit", "Fit", color="#AABBCC", icon="unused.png"),))
    window.buttons.setCurrentRow(0)
    window.name.setText("Unsaved")
    assert window.grid_tiles[0].isChecked()
    assert window.name.palette().base().color().lightness() > 128
    old_empty = window.grid_tiles[1].palette().button().color()
    system_theme[0] = "dark"
    window.on_system_color_scheme_changed(Qt.ColorScheme.Dark)
    app.processEvents()
    assert window.name.palette().base().color().lightness() < 128
    assert window.name.text() == "Unsaved"
    assert window.grid_tiles[0].isChecked()
    assert window.grid_tiles[1].palette().button().color() != old_empty
    assert "#aabbcc" in window.grid_tiles[0].styleSheet().lower()
    window.close()
    app.processEvents()


@pytest.mark.parametrize(("scheme", "window_color", "expected"), [
    (Qt.ColorScheme.Light, "#000000", "light"),
    (Qt.ColorScheme.Dark, "#ffffff", "dark"),
    (Qt.ColorScheme.Unknown, "#f0f0f0", "light"),
    (Qt.ColorScheme.Unknown, "#202020", "dark"),
])
def test_system_theme_resolves_color_scheme_and_palette(monkeypatch, scheme, window_color, expected):
    from dreampad.app import resolved_theme

    class Hints:
        def colorScheme(self):
            return scheme

    class Application:
        @staticmethod
        def styleHints():
            return Hints()

        @staticmethod
        def palette():
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window, QColor(window_color))
            return palette

    monkeypatch.setattr("dreampad.app.QApplication", Application)
    assert resolved_theme("system") == expected


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_theme_text_and_accent_are_readable(theme):
    from dreampad.app import THEME_COLORS

    def luminance(value):
        channels = [int(value[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
                  for channel in channels]
        return sum(weight * channel for weight, channel in zip((0.2126, 0.7152, 0.0722), linear))

    colors = THEME_COLORS[theme]
    for foreground, background in (("text", "background"), ("text", "surface"), ("text", "input"),
                                   ("text", "selection"), ("muted", "surface"), ("accent_text", "accent")):
        light, dark = sorted((luminance(colors[foreground]), luminance(colors[background])), reverse=True)
        assert (light + 0.05) / (dark + 0.05) >= 4.5


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_theme_preserves_preview_tile_color(tmp_path, theme):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.theme_selector.setCurrentIndex(window.theme_selector.findData(theme))
    button = Button("id", "Fit", color="#a12b3c", icon="unused.png")
    profile = replace(
        window.profiles[0], buttons=(button,),
        pages=(Page("Page", ("id",) + (None,) * (PAGE_SIZE - 1)),),
    )
    preview = ProfilePreview(profile, window)
    preview.show()
    app.processEvents()
    assert preview.tiles[0].palette().button().color().name() == "#a12b3c"
    preview.close()
    window.close()
    app.processEvents()


def test_unknown_saved_theme_is_reported(tmp_path):
    app = QApplication.instance() or QApplication([])
    (tmp_path / "settings.ini").write_text("[appearance]\ntheme=unknown\n", encoding="utf-8")
    with pytest.raises(ValueError, match="theme"):
        MainWindow(tmp_path / "profiles.json")
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_window_saves_profile_and_displays_active_application(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.list.setCurrentRow(1)
    window.name.setText("CAD")
    window.executables.setText("freecad.exe, freecadcmd.exe")
    window.save_profile()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "FREECAD.EXE")
    window.update_foreground()
    assert "profile: CAD" in window.foreground.text()
    reloaded = MainWindow(tmp_path / "profiles.json")
    assert reloaded.profiles[1].name == "CAD"
    window.close()
    reloaded.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_duplicate_profile_copies_saved_pages_and_buttons_without_executables(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(1)
    button = Button("fit", "Fit", "Fit view", "#ABCDEF", "fit.png", "V, F")
    source = replace(
        window.profiles[1], buttons=(button,),
        pages=(Page("Empty", (None,) * PAGE_SIZE), Page("Views", (None, "fit") + (None,) * (PAGE_SIZE - 2))),
        selected_page_index=1,
    )
    assert window.persist_current_profile(source)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("CAD copy", True))
    window.duplicate_profile()
    duplicate = window.profiles[-1]
    assert duplicate.id != source.id
    assert duplicate.name == "CAD copy"
    assert duplicate.executables == ()
    assert duplicate.buttons == source.buttons
    assert duplicate.pages == source.pages
    assert duplicate.selected_page_index == 1
    assert window.list.currentRow() == len(window.profiles) - 1
    assert window.profiles[1] == source
    reloaded = MainWindow(path)
    assert reloaded.profiles[-1] == duplicate
    assert reloaded.profiles[1] == source
    window.update_buttons((replace(button, name="Changed"),))
    assert window.profiles[1] == source
    window.close()
    reloaded.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_renaming_a_profile_to_default_adds_health_page(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    window.name.setText("Home")
    window.save_profile()
    assert window.profiles[1].name == "Home"
    assert window.profiles[1].pages[1].kind == "health"
    window.close()
    app.processEvents()


def test_profile_order_is_saved_and_retains_selection(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(2)
    selected = window.profiles[2].id
    before = [profile.id for profile in window.profiles]
    window.move_profile(-1)
    assert [profile.id for profile in window.profiles][:3] == [before[0], before[2], before[1]]
    assert window.list.currentRow() == 1
    assert window.profiles[1].id == selected
    window.close()
    restored = MainWindow(path)
    restored.timer.stop()
    assert [profile.id for profile in restored.profiles][:3] == [before[0], before[2], before[1]]
    restored.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_reorder_special_pages_preserves_selected_page_and_home_layout(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    before = window.profiles[0]
    window.move_page(1)
    assert window.page_selector.currentIndex() == 1
    assert window.profiles[0].pages == (before.pages[1], before.pages[0])
    assert window.profiles[0].selected_page_index == 1
    assert not window.home_clock_preview.isHidden()
    window.close()
    restored = MainWindow(path)
    restored.timer.stop()
    assert restored.profiles[0].pages == (before.pages[1], before.pages[0])
    assert restored.page_selector.currentIndex() == 1
    restored.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_drag_pages_reorders_and_keeps_selected_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    profile = window.profiles[0]
    pages = profile.pages + (Page("Third", (None,) * PAGE_SIZE), Page("Fourth", (None,) * PAGE_SIZE))
    assert window.persist_current_profile(replace(profile, pages=pages, selected_page_index=1))
    window.name.setText("Unsaved name")
    window.show()
    app.processEvents()
    view = window.page_selector.view()
    destination = [3, True]
    cancel = [False]

    class SourceMixin:
        def source(self):
            return view

    class Enter(SourceMixin, QDragEnterEvent):
        pass

    class Move(SourceMixin, QDragMoveEvent):
        pass

    class Drop(SourceMixin, QDropEvent):
        pass

    class FakeDrag:
        def __init__(self, source):
            self.source = source

        def setMimeData(self, mime):
            self.mime = mime

        def exec(self, _actions):
            if cancel[0]:
                return Qt.DropAction.IgnoreAction
            rect = view.visualRect(view.model().index(destination[0], 0))
            y = rect.bottom() if destination[1] else rect.top()
            point = QPoint(rect.center().x(), y)
            args = (Qt.DropAction.MoveAction, self.mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            enter = Enter(point, *args)
            view.dragEnterEvent(enter)
            assert enter.isAccepted()
            move = Move(point, *args)
            view.dragMoveEvent(move)
            assert move.isAccepted()
            drop = Drop(QPointF(point), *args)
            view.dropEvent(drop)
            return Qt.DropAction.MoveAction if drop.isAccepted() else Qt.DropAction.IgnoreAction

    monkeypatch.setattr("dreampad.app.QDrag", FakeDrag)

    def drag_from(row):
        window.page_selector.showPopup()
        app.processEvents()
        viewport = view.viewport()
        start = view.visualRect(view.model().index(row, 0)).center()
        QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
        end = start + QPoint(0, QApplication.startDragDistance() + 5)
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(end), QPointF(viewport.mapToGlobal(end)),
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(viewport, move)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
        app.processEvents()

    drag_from(0)
    assert window.profiles[0].pages == (pages[1], pages[2], pages[3], pages[0])
    assert window.profiles[0].selected_page_index == 0
    assert window.page_selector.currentIndex() == 0
    assert window.name.text() == "Unsaved name"
    assert load(path)[0].pages == window.profiles[0].pages

    destination[:] = [0, False]
    drag_from(3)
    assert window.profiles[0].pages == pages
    assert window.profiles[0].selected_page_index == 1
    assert load(path)[0].selected_page_index == 1

    cancel[0] = True
    drag_from(2)
    assert window.profiles[0].pages == pages
    assert window.page_selector.currentIndex() == 1
    cancel[0] = False
    destination[:] = [2, False]
    drag_from(2)
    assert window.profiles[0].pages == pages
    assert window.page_selector.currentIndex() == 1

    errors = []

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    monkeypatch.setattr("dreampad.app.QMessageBox.critical", lambda *args: errors.append(args[-1]))
    destination[:] = [3, True]
    drag_from(0)
    assert window.profiles[0].pages == pages
    assert window.page_selector.currentIndex() == 1
    assert load(path)[0].pages == pages
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_reorder_page_noop_and_save_failure_keep_state(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    before = window.profiles[0]
    window.reorder_page(0, 0)
    assert window.profiles[0] == before
    errors = []

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    monkeypatch.setattr("dreampad.app.QMessageBox.critical", lambda *args: errors.append(args[-1]))
    window.reorder_page(0, 1)
    assert window.profiles[0] == before
    assert window.page_selector.currentIndex() == before.selected_page_index
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_home_target_is_persistent_and_follows_page_identity(tmp_path, monkeypatch):
    from dreampad.app import display_page_key

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    profile = window.profiles[1]
    pages = profile.pages + (Page("Target", (None,) * PAGE_SIZE),)
    profiles = window.profiles.copy()
    profiles[1] = replace(profile, pages=pages)
    assert window.persist(profiles, 1)
    target = (profile.id, pages[1].id)
    target_index = next(i for i in range(window.home_target_selector.count())
                        if window.home_target_selector.itemData(i) == target)
    window.home_target_selector.setCurrentIndex(target_index)
    assert window.home_target == target
    window.move_page(1)
    source = window.profiles[0]
    window._displayed_page = ("a" * 32, display_page_key(source, 0), len(source.pages))
    sent = []
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    monkeypatch.setattr(window, "send_profile_page", lambda profile, index: sent.append((profile.id, index)))
    window.on_device_home_requested("a" * 32)
    assert sent[-1] == (profile.id, 0)
    assert window.name.text() == profile.name
    window.close()

    restored = MainWindow(path)
    restored.timer.stop()
    assert restored.home_target == target
    assert restored.home_target_selector.currentData() == target
    restored.profiles[1] = replace(restored.profiles[1], enabled=False)
    restored.refresh_home_targets()
    assert restored.home_target_selector.currentData() == target
    assert restored.home_target_selector.currentText() == "Unavailable saved target"
    source = restored.profiles[0]
    restored._displayed_page = ("b" * 32, display_page_key(source, 0), len(source.pages))
    restored.on_device_home_requested("b" * 32)
    assert "unavailable or disabled" in restored.page_transfer_status.text()
    restored.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_new_default_keeps_home_identity_after_reordering(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.profiles = [replace(window.profiles[0], name="Other"), *window.profiles[1:]]
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Home", True))
    window.add_profile()
    window.move_page(1)
    profile = window.profiles[window.list.currentRow()]
    assert [page.kind for page in profile.pages] == ["health", "home"]
    assert not window.home_clock_preview.isHidden()
    window.close()
    app.processEvents()


def test_manual_mode_does_not_follow_foreground_editor(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(2)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window.update_foreground()
    assert window.list.currentRow() == 2
    window.close()
    app.processEvents()


def test_health_metric_options_persist_independently(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    assert window.enabled_health_metrics() == frozenset({"cpu", "ram", "disk", "gpu", "network"})
    window.health_options["gpu"].setChecked(False)
    window.health_options["disk"].setChecked(False)
    window.device_health_options["cpu"].setChecked(False)
    window.device_health_options["sd"].setChecked(False)
    assert window.enabled_health_metrics() == frozenset({"cpu", "ram", "network"})
    window.close()
    restored = MainWindow(path)
    restored.timer.stop()
    assert restored.enabled_health_metrics() == frozenset({"cpu", "ram", "network"})
    assert not restored.device_health_options["cpu"].isChecked()
    assert restored.device_health_options["memory"].isChecked()
    assert not restored.device_health_options["sd"].isChecked()
    restored.close()
    app.processEvents()


def test_unsaved_brightness_survives_device_status_updates(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.on_display_brightness_changed(80)
    window.display_brightness.setValue(45)
    window.on_display_brightness_changed(80)
    assert window.display_brightness.value() == 45
    window.on_display_brightness_changed(45)
    window.on_display_brightness_changed(70)
    assert window.display_brightness.value() == 70
    window.close()
    app.processEvents()


@pytest.mark.parametrize(("field", "text"), [("name", "Unsaved"), ("executables", "other.exe")])
def test_duplicate_profile_refuses_unsaved_fields(tmp_path, monkeypatch, field, text):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    getattr(window, field).setText(text)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: pytest.fail("Unexpected input dialog"))
    count = len(window.profiles)
    window.duplicate_profile()
    assert len(window.profiles) == count
    assert getattr(window, field).text() == text
    assert warnings
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_duplicate_profile_cancel_or_save_failure_leaves_source_unchanged(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    before = path.read_bytes()
    before_profiles = window.profiles.copy()
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("", False))
    window.duplicate_profile()
    assert path.read_bytes() == before
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("  ", True))
    window.duplicate_profile()
    assert errors and path.read_bytes() == before
    errors.clear()
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Copy", True))

    def fail_save(*args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    window.duplicate_profile()
    assert errors == ["disk full"]
    assert path.read_bytes() == before
    assert window.list.currentRow() == 0
    assert window.profiles == before_profiles
    window.close()
    app.processEvents()


def test_foreground_profile_updates_editor_and_restores_its_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("route", "Route")
    window.profiles[2] = replace(
        window.profiles[2], buttons=(button,),
        pages=(Page("One", (None,) * PAGE_SIZE), Page("PCB", ("route",) + (None,) * (PAGE_SIZE - 1))),
        selected_page_index=1,
    )
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window.update_foreground()
    assert window.list.currentRow() == 1
    executable[0] = "kicad.exe"
    window.update_foreground()
    assert window.list.currentRow() == 2
    assert window.page_selector.currentIndex() == 1
    assert window.buttons.item(0).text() == "Route"
    executable[0] = "unknown.exe"
    window.update_foreground()
    assert window.list.currentRow() == 2
    window.close()
    app.processEvents()


def test_desktop_focus_selects_default_in_editor_but_dreampad_focus_does_not(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window.update_foreground()
    assert window.list.currentRow() == 1
    executable[0] = "EXPLORER.EXE"
    window.update_foreground()
    assert window.list.currentRow() == 0
    assert window.foreground_profile.id == window.profiles[0].id
    window.list.setCurrentRow(2)
    executable[0] = "python.exe"
    window.update_foreground()
    assert window.list.currentRow() == 2
    window.close()
    app.processEvents()


@pytest.mark.parametrize("blocked", ["draft", "dialog"])
def test_desktop_focus_defers_editor_fallback_for_unsaved_work(tmp_path, monkeypatch, blocked):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "explorer.exe")
    if blocked == "draft":
        window.name.setText("Unsaved CAD")
    else:
        monkeypatch.setattr(QApplication, "activeModalWidget", lambda: window)
    window.update_foreground()
    assert window.list.currentRow() == 1
    assert window.foreground_profile.id == window.profiles[0].id
    assert "editor unchanged" in window.foreground.text()
    if blocked == "draft":
        assert window.name.text() == "Unsaved CAD"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
@pytest.mark.parametrize(("field", "text"), [("name", "Unsaved"), ("executables", "unsaved.exe")])
def test_foreground_switch_preserves_unsaved_editor_changes(tmp_path, monkeypatch, field, text):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    getattr(window, field).setText(text)
    window.update_foreground()
    assert window.list.currentRow() == 0
    assert getattr(window, field).text() == text
    assert window.foreground_profile.id == window.profiles[1].id
    assert "unsaved" in window.foreground.text().lower()
    window.save_profile()
    window.update_foreground()
    assert window.list.currentRow() == 1
    if field == "executables":
        assert window.profiles[0].executables == (text,)
    else:
        assert window.profiles[0].name == text
    window.close()
    app.processEvents()


def test_foreground_switch_waits_for_profile_dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    dialog_open = [True]
    monkeypatch.setattr(QApplication, "activeModalWidget", lambda: window if dialog_open[0] else None)
    window.update_foreground()
    assert window.list.currentRow() == 0
    assert "dialog" in window.foreground.text().lower()
    dialog_open[0] = False
    window.update_foreground()
    assert window.list.currentRow() == 1
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_page_edit_does_not_apply_unsaved_fields_to_foreground_profile(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window.name.setText("Unsaved")
    window.update_buttons((Button("a", "One"),))
    window.update_foreground()
    assert window.list.currentRow() == 0
    assert window.name.text() == "Unsaved"
    assert window.profiles[1].name == "FreeCAD"
    assert "unsaved" in window.foreground.text().lower()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_button_changes_survive_profile_edits_and_reload(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.list.setCurrentRow(1)
    window.name.setText("Unsaved CAD")
    button = Button("fit", "Fit view", shortcut="V, F")
    window.update_buttons((button,))
    assert window.name.text() == "Unsaved CAD"
    window.save_profile()
    reloaded = MainWindow(path)
    assert reloaded.profiles[1].buttons == (button,)
    assert reloaded.profiles[1].name == "Unsaved CAD"
    reloaded.list.setCurrentRow(1)
    reloaded.update_buttons(())
    final_window = MainWindow(path)
    assert final_window.profiles[1].buttons == ()
    window.close()
    reloaded.close()
    final_window.close()
    app.processEvents()


def test_button_dialog_preserves_input_when_validation_fails(monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", ""), parent)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.name.setText("Fit")
    dialog.color.setText("red")
    dialog.accept()
    assert warnings and dialog.result() != QDialog.DialogCode.Accepted
    assert dialog.name.text() == "Fit"
    dialog.color.setText("#ABC123")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_browses_for_png_and_preserves_cancelled_path(monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Fit", icon="old.png"), parent)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("C:\\icons\\new.png", "PNG (*.png)"))
    dialog.browse_icon()
    assert dialog.value().icon == "C:\\icons\\new.png"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: ("", ""))
    dialog.browse_icon()
    assert dialog.value().icon == "C:\\icons\\new.png"
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_color_picker_and_live_preview(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    image = QImage(10, 10, QImage.Format.Format_ARGB32)
    image.fill(QColor("#00aa00"))
    assert image.save(str(tmp_path / "icon.png"))
    dialog = ButtonDialog(Button("id", "Fit", icon="icon.png"), parent, icon_base=tmp_path)
    assert dialog.tile_preview.text() == "Fit"
    assert dialog.tile_preview.icon().isNull()
    assert not dialog.preview_warning.text()
    dialog.name.clear()
    assert not dialog.tile_preview.icon().isNull()
    dialog.name.setText("New name")
    assert dialog.tile_preview.text() == "New name"
    assert dialog.tile_preview.icon().isNull()
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor("#a12b3c"))
    dialog.choose_color()
    assert dialog.color.text().lower() == "#a12b3c"
    assert "#a12b3c" in dialog.tile_preview.styleSheet().lower()
    monkeypatch.setattr(QColorDialog, "getColor", lambda *_args: QColor())
    dialog.choose_color()
    assert dialog.color.text().lower() == "#a12b3c"
    dialog.color.setText("invalid")
    assert "color" in dialog.preview_warning.text().lower()
    dialog.color.setText("#0078D4")
    dialog.icon.setText("missing.png")
    assert dialog.tile_preview.icon().isNull()
    assert "icon" in dialog.preview_warning.text().lower()
    dialog.close()
    parent.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_icon_only_button_requires_valid_png_and_appears_in_grid(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "", icon="missing.png"), parent, icon_base=tmp_path)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.accept()
    assert warnings and dialog.result() != QDialog.DialogCode.Accepted
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"))
    dialog.icon.setText("icon.png")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    window = MainWindow(tmp_path / "profiles.json")
    window.update_buttons((dialog.value(),))
    assert window.grid_tiles[0].text() == ""
    assert not window.grid_tiles[0].icon().isNull()
    assert window.grid_tiles[0].isEnabled()
    window.close()
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_action_fields_preserve_values_when_type_changes():
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Fit", shortcut="Ctrl+F", script_path="task.bat"), parent)
    assert dialog.shortcut.isEnabled()
    assert not dialog.script_path.isEnabled()
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("script"))
    assert not dialog.shortcut.isEnabled()
    assert dialog.script_path.isEnabled()
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("macro"))
    assert dialog.shortcut.isEnabled()
    assert not dialog.script_path.isEnabled()
    assert dialog.value().shortcut == "Ctrl+F"
    assert dialog.value().script_path == "task.bat"
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_selects_application_executable(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Launch"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    assert dialog.application_path.isEnabled() and dialog.browse_application_button.isEnabled()
    assert not dialog.script_path.isEnabled()
    executable = str(tmp_path / "Application.exe")
    (tmp_path / "Application.exe").touch()
    warnings = []
    monkeypatch.setattr("dreampad.app.has_application_icon", lambda _path: True)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (executable, "Applications (*.exe)"))
    dialog.browse_application()
    assert not warnings
    assert dialog.value().application_path == executable
    dialog.accept()
    assert not warnings
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert not dialog.value().name
    assert dialog.value().description == "Launch"
    assert not QImage(dialog.value().icon).isNull()
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_copies_shortcut_icon_only_after_accept(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    shortcut = tmp_path / "Application.lnk"
    shortcut.touch()
    parent = QWidget()
    warnings = []
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    icon = QIcon(QPixmap.fromImage(image))
    monkeypatch.setattr("dreampad.app.application_icon_source", lambda filename, base: shortcut)
    monkeypatch.setattr("dreampad.app.has_application_icon", lambda _path: True)
    monkeypatch.setattr("dreampad.app.QFileIconProvider", lambda: type("Provider", (), {"icon": lambda self, info: icon})())
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(shortcut), ""))
    dialog = ButtonDialog(Button("id", "Application"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    dialog.browse_application()
    assert not warnings and dialog.pending_application_icon is not None
    assert not (tmp_path / "icons").exists()
    dialog.reject()
    assert not (tmp_path / "icons").exists()

    dialog = ButtonDialog(Button("id", "Application"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    dialog.application_path.setText(str(shortcut))
    dialog.accept()
    assert not warnings and dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().application_path == str(shortcut)
    assert not QImage(dialog.value().icon).isNull()
    assert dialog.value().description == "Application"
    dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_selects_arbitrary_folder(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Folder"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("folder"))
    assert dialog.icon.text() == FOLDER_ICON and dialog.name.text() == "Folder"
    assert dialog.description.text() == "" and not dialog.tile_preview.icon().isNull()
    assert dialog.tile_preview.iconSize() == FOLDER_PREVIEW_ICON_SIZE
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args: str(tmp_path))
    dialog.browse_folder()
    assert dialog.value().folder_path == str(tmp_path)
    dialog.name.setText("Work")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().name == "Work" and dialog.value().description == ""
    dialog.close()
    parent.close()
    app.processEvents()


def test_website_icon_is_fetched_and_saved_only_on_accept(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    jobs = []
    monkeypatch.setattr("dreampad.app.QThreadPool", type("Pool", (), {
        "globalInstance": staticmethod(lambda: type("Queue", (), {"start": lambda self, job: jobs.append(job)})())
    }))
    dialog = ButtonDialog(Button("id", "Website"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("website"))
    dialog.website_url.setText("https://example.com")
    dialog.prepare_website_icon()
    assert len(jobs) == 1 and not (tmp_path / "icons").exists()
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    dialog.website_icon_fetched(jobs[0].request_id, image, "")
    assert dialog.preview_icon and dialog.value().description == "Website"
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().url == "https://example.com"
    assert not QImage(dialog.value().icon).isNull()
    dialog.close()
    parent.close()
    app.processEvents()


def test_website_icon_ignores_response_for_previous_address(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    jobs = []
    monkeypatch.setattr("dreampad.app.QThreadPool", type("Pool", (), {
        "globalInstance": staticmethod(lambda: type("Queue", (), {"start": lambda self, job: jobs.append(job)})())
    }))
    dialog = ButtonDialog(Button("id", "Website"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("website"))
    dialog.website_url.setText("https://example.com")
    dialog.prepare_website_icon()
    dialog.website_url.setText("https://other.example")
    image = QImage(16, 16, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    dialog.website_icon_fetched(jobs[0].request_id, image, "")
    assert dialog.pending_website_icon is None and dialog.value().name == "Website"
    dialog.reject()
    parent.close()
    app.processEvents()


def test_folder_icon_preserves_custom_icons_and_is_applied_to_existing_text_buttons(tmp_path):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    original = Button("id", "Work", action_type="folder", folder_path=str(tmp_path))
    dialog = ButtonDialog(original, parent, icon_base=tmp_path)
    assert dialog.value().icon == FOLDER_ICON and dialog.value().description == ""
    assert dialog.value().name == "Work"
    custom = Button("id", "Custom", icon="custom.png", action_type="folder", folder_path=str(tmp_path))
    custom_dialog = ButtonDialog(custom, parent, icon_base=tmp_path)
    assert custom_dialog.value() == custom
    assert not (tmp_path / "icons").exists()
    dialog.reject()
    custom_dialog.reject()
    parent.close()
    app.processEvents()


def test_windows_folder_is_available_only_for_existing_legacy_buttons(tmp_path):
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "New"), parent, icon_base=tmp_path)
    assert dialog.action_type.findData("system") == -1
    assert dialog.action_type.findData("folder") >= 0
    legacy = Button("id", "This device", action_type="system", shortcut="this_pc")
    old_dialog = ButtonDialog(legacy, parent, icon_base=tmp_path)
    assert old_dialog.action_type.currentData() == "system"
    assert old_dialog.value() == legacy
    old_dialog.accept()
    assert old_dialog.result() == QDialog.DialogCode.Accepted
    old_dialog.action_type.setCurrentIndex(old_dialog.action_type.findData("folder"))
    old_dialog.folder_path.setText(str(tmp_path))
    assert old_dialog.value().action_type == "folder"
    dialog.close()
    old_dialog.close()
    parent.close()
    app.processEvents()


def test_button_dialog_preserves_user_selected_application_icon(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    executable = tmp_path / "Application.exe"
    executable.touch()
    existing = tmp_path / "existing.png"
    existing.write_bytes(b"existing icon")
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Application", icon=str(existing)), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    dialog.application_path.setText(str(executable))
    warnings = []
    monkeypatch.setattr("dreampad.app.QFileIconProvider", lambda: type("Provider", (), {"icon": lambda self, info: QIcon()})())
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.accept()
    assert not warnings
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().icon == str(existing)
    assert existing.read_bytes() == b"existing icon"
    assert not (tmp_path / "icons").exists()
    dialog.close()
    parent.close()
    app.processEvents()


@pytest.mark.parametrize("suffix", [".exe", ".lnk"])
def test_missing_application_icon_uses_dreampad_fallback(tmp_path, monkeypatch, suffix):
    from dreampad.preview import button_icon_reference
    from dreampad.profiles import APPLICATION_ICON

    app = QApplication.instance() or QApplication([])
    filename = tmp_path / f"Application{suffix}"
    filename.touch()
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Application"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    monkeypatch.setattr("dreampad.app.application_icon_source", lambda *_args: filename)
    monkeypatch.setattr("dreampad.app.has_application_icon", lambda _path: False)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.application_path.setText(str(filename))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert warnings and "default DreamApp icon" in warnings[0]
    assert button_icon_reference(dialog.value()) == (APPLICATION_ICON, "Application")
    assert not dialog.tile_preview.icon().isNull()
    assert not (tmp_path / "icons").exists()
    dialog.close()
    parent.close()
    app.processEvents()


def test_unreadable_embedded_application_icon_uses_fallback(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    executable = tmp_path / "Application.exe"
    executable.touch()
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Application"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    monkeypatch.setattr("dreampad.app.has_application_icon", lambda _path: True)
    monkeypatch.setattr("dreampad.app.QFileIconProvider", lambda: type("Provider", (), {"icon": lambda self, info: QIcon()})())
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog.application_path.setText(str(executable))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert warnings and "default DreamApp icon" in warnings[0]
    assert dialog.value().icon == ""
    dialog.close()
    parent.close()
    app.processEvents()


def test_default_icon_changes_with_action_without_overwriting_custom_icon(tmp_path):
    from dreampad.preview import button_icon_reference
    from dreampad.profiles import DEFAULT_ACTION_ICONS

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Go"), parent, icon_base=tmp_path)
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("folder"))
    assert dialog.value().icon == FOLDER_ICON
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("navigate"))
    assert dialog.value().icon == ""
    assert button_icon_reference(dialog.value())[0] == DEFAULT_ACTION_ICONS["navigate"]
    dialog.icon.setText("custom.png")
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("script"))
    assert dialog.value().icon == "custom.png"
    dialog.close()
    parent.close()
    app.processEvents()


def test_library_browse_updates_preview_and_preserves_choice_across_actions(tmp_path, monkeypatch):
    from dreampad.preview import ICON_LIBRARY, button_icon_reference
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Action", shortcut="VolumeUp"), parent, icon_base=tmp_path)
    assert button_icon_reference(dialog.value())[0] == "dreampad:volume-up"
    dialog.shortcut.setText("VolumeDown")
    assert button_icon_reference(dialog.value())[0] == "dreampad:volume-down"
    previous = dialog.tile_preview.icon().pixmap(FOLDER_PREVIEW_ICON_SIZE).toImage()
    dialog.shortcut.setText("VolumeUp")
    assert dialog.tile_preview.icon().pixmap(FOLDER_PREVIEW_ICON_SIZE).toImage() != previous
    requests = []
    def choose(*args):
        requests.append(args)
        return str(ICON_LIBRARY / "recycle-bin.png"), "PNG (*.png)"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", choose)
    dialog.browse_icon()
    assert requests[0][2] == str(ICON_LIBRARY)
    assert dialog.value().icon == "dreampad:recycle-bin"
    dialog.shortcut.setText("MediaPlayPause")
    assert button_icon_reference(dialog.value())[0] == "dreampad:recycle-bin"
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("website"))
    dialog.website_url.setText("https://example.com")
    dialog.prepare_website_icon()
    assert not dialog.website_fetching
    assert dialog.value().icon == "dreampad:recycle-bin"
    dialog.action_type.setCurrentIndex(dialog.action_type.findData("application"))
    dialog.application_path.setText(str(tmp_path / "App.exe"))
    monkeypatch.setattr(dialog, "try_prepare_application_icon", lambda *_args: pytest.fail("overwrote chosen icon"))
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.value().icon == "dreampad:recycle-bin"
    dialog.close()
    parent.close()
    app.processEvents()


@pytest.mark.parametrize("name", [
    "new-project", "open-project", "import", "export", "save-all", "duplicate",
    "delete", "rename", "zoom-in", "zoom-out", "replace", "preferences",
    "tools", "properties", "filter", "help",
])
def test_common_library_icons_are_portable_and_render_on_device(tmp_path, monkeypatch, name):
    from dreampad.device_probe import encode_page_frames
    from dreampad.preview import ICON_LIBRARY, button_icon_reference
    from dreampad.profiles import decode, encode

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Action", shortcut="Ctrl+S"), parent, icon_base=tmp_path)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(ICON_LIBRARY / f"{name}.png"), "PNG (*.png)"))
    dialog.browse_icon()
    button = dialog.value()
    assert button_icon_reference(button) == (f"dreampad:{name}", "Action")
    assert not dialog.tile_preview.icon().isNull()
    profile = Profile("p", "Profile", (), (button,))
    restored = decode(encode([profile]))[0]
    assert restored.buttons[0].icon == f"dreampad:{name}"
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, restored.pages[0], restored.buttons)
    assert frames[1].split()[-1].startswith(b"I")
    dialog.close()
    parent.close()
    app.processEvents()


def test_keyboard_action_selector_sets_shortcut_and_icon_without_overriding_user_choice(tmp_path):
    from dreampad.preview import button_icon_reference
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    dialog = ButtonDialog(Button("id", "Volume"), parent, icon_base=tmp_path)
    dialog.keyboard_preset.setCurrentIndex(dialog.keyboard_preset.findData("BrightnessUp"))
    assert dialog.value().shortcut == "BrightnessUp"
    assert button_icon_reference(dialog.value())[0] == "dreampad:brightness-up"
    assert not dialog.tile_preview.icon().isNull()
    dialog.shortcut.setText("MicrophoneMute")
    assert dialog.keyboard_preset.currentData() == "MicrophoneMute"
    assert button_icon_reference(dialog.value())[0] == "dreampad:microphone-mute"
    dialog.icon.setText("custom.png")
    dialog.keyboard_preset.setCurrentIndex(dialog.keyboard_preset.findData("MediaPlayPause"))
    assert dialog.value().shortcut == "MediaPlayPause" and dialog.value().icon == "custom.png"
    dialog.shortcut.setText("Ctrl+Alt+K")
    assert dialog.keyboard_preset.currentData() == ""
    dialog.close()
    parent.close()
    app.processEvents()


def test_shortcut_default_icon_is_sent_to_compatible_device(tmp_path):
    from dreampad.device_probe import encode_page_frames
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("vol", "Louder", shortcut="VolumeUp")
    profile = replace(window.profiles[1], buttons=(button,), pages=(Page("Page", ("vol",) + (None,) * (PAGE_SIZE - 1)),))
    window.device_probe.capabilities = frozenset({"icon-raw-v1", "icon-fit-v1", "page-flow-v1"})
    buttons = window.device_page_buttons(profile, 0)
    assert buttons[0].icon == "dreampad:volume-up"
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, profile.pages[0], buttons)
    assert frames[1].split()[-1].startswith(b"I")
    assert any(b"ICON_DATA" in frame for frame in frames)
    assert button.icon == ""
    window.close()
    app.processEvents()


def test_integration_text_replaces_icon_with_full_width_device_label(tmp_path):
    from dreampad.device_probe import encode_page_frames
    from dreampad.integration import save_state

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("color", "Pick screen color", action_type="integration", icon="dreampad:color-picker")
    page = Page("Page", ("color",) + (None,) * (PAGE_SIZE - 1))
    profile = replace(window.profiles[1], buttons=(button,), pages=(page,))
    save_state(window.integration_path, profile.id, button.id, {"color": "#12ABFE"}, "READY", text="12ABFE")
    window.device_probe.capabilities = frozenset({"icon-raw-v1", "icon-fit-v1", "page-flow-v1"})

    device_buttons = window.device_page_buttons(profile, 0)
    assert device_buttons[0].name == "12ABFE"
    assert device_buttons[0].icon == ""
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, device_buttons)
    assert any(frame.endswith(b" 0 0078D4 313241424645\n") for frame in frames)
    assert not any(b"ICON_DATA" in frame or b"ICON_BLOB" in frame for frame in frames)
    window.close()
    app.processEvents()


@pytest.mark.parametrize("session_state", [False, True])
def test_local_cache_uses_base_integration_icon_while_job_is_running(tmp_path, session_state):
    from dreampad.integration import IntegrationJob, load_state, save_state

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("color", "Pick screen color", action_type="integration", icon="dreampad:color-picker")
    page = Page("Page", ("color",) + (None,) * (PAGE_SIZE - 1))
    profile = replace(window.profiles[1], buttons=(button,), pages=(page,))
    key = (profile.id, button.id)
    state = {"color": "#12ABFE"}
    save_state(window.integration_path, *key, state, "READY", text="12ABFE")
    if session_state:
        window._integration_session_states[key] = (button.script_path, state, "READY", "", "12ABFE")
    window._integration_jobs[key] = Mock(spec=IntegrationJob)
    window.device_probe.capabilities = frozenset({"icon-raw-v1", "icon-fit-v1", "page-flow-v1"})
    assert window.device_page_buttons(profile, 0)[0].name == "12ABFE"

    window.device_probe.capabilities |= {"cache-routes-v1"}
    assert window.device_page_buttons(profile, 0)[0] == button
    assert load_state(window.integration_path, *key) == (state, "READY")
    del window._integration_jobs[key]
    assert window.device_page_buttons(profile, 0)[0].name == "12ABFE"
    if session_state:
        assert window._integration_session_states[key][1] == state
    window.close()
    app.processEvents()


def test_marketplace_groups_versions_shows_updates_and_stays_vertical(tmp_path):
    from PySide6.QtWidgets import QGroupBox, QVBoxLayout

    from dreampad.plugin_catalog import CatalogEntry
    from dreampad.plugin_install import InstalledPlugin

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window._catalog_entries = [
        CatalogEntry("dreampad.demo", version, "Demo Extension", "DreamApp", "Example", "MIT",
                     f"https://example.test/{version}.zip")
        for version in ("1.2.0", "1.10.0", "1.0.0")
    ]
    window._installed_extensions = {
        "dreampad.demo": InstalledPlugin("dreampad.demo", "1.2.0", "Demo Extension", "action", "a" * 32, "action"),
    }

    window.filter_catalog()

    assert window.extension_catalog_list.count() == 1
    item = window.extension_catalog_list.item(0)
    assert "1.10.0" in item.text() and "Installed 1.2.0" in item.text()
    assert not item.icon().isNull()
    window.extension_catalog_list.setCurrentRow(0)
    assert [window.extension_catalog_versions.itemText(i)
            for i in range(window.extension_catalog_versions.count())] == ["1.10.0", "1.2.0", "1.0.0"]
    assert not window.extension_catalog_update_banner.isHidden()
    assert "Update available" in window.extension_catalog_update_banner.text()
    assert window.extension_catalog_install.isEnabled()

    window.extension_catalog_versions.setCurrentIndex(1)
    assert not window.extension_catalog_install.isEnabled()
    assert "Installed version" in window.extension_catalog_update_banner.text()

    sections = {group.title(): group.layout() for group in window.findChildren(QGroupBox)}
    assert isinstance(sections["Marketplace"], QVBoxLayout)
    assert isinstance(sections["Installed"], QVBoxLayout)
    window.close()
    app.processEvents()


def test_marketplace_success_indicator_resets_on_url_change_and_error(tmp_path, monkeypatch):
    from dreampad.plugin_catalog import CatalogEntry

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window._catalog_url = "https://example.test/catalog.json"
    window._catalog_request_id = 1
    window.on_marketplace_finished(1, "catalog", [
        CatalogEntry("dreampad.demo", "1.0.0", "Demo", "DreamApp", "Long description " * 50,
                     "MIT", "https://example.test/demo.zip")
    ], "")
    assert window.extension_catalog_status.isHidden()
    icon = window.extension_catalog_refresh.icon()
    assert not icon.isNull()
    image = icon.pixmap(16, 16).toImage()
    assert any(image.pixelColor(x, y).green() > image.pixelColor(x, y).red()
               and image.pixelColor(x, y).alpha() > 0
               for x in range(image.width()) for y in range(image.height()))
    window.extension_catalog_list.setCurrentRow(0)
    assert "Long description" in window.extension_catalog_details.toolTip()
    assert window.extension_catalog_details.wordWrap()

    window.extension_catalog_url.setText("https://other.test/catalog.json")
    assert window.extension_catalog_refresh.icon().isNull()
    assert not window.extension_catalog_status.isHidden()
    window.on_marketplace_finished(1, "", None, "Network error")
    assert window.extension_catalog_refresh.icon().isNull()
    assert window.extension_catalog_status.text() == "Marketplace: failed"
    assert errors == ["Network error"]
    window.close()
    app.processEvents()


def test_extension_rows_expand_and_collapse_details_in_both_lists(tmp_path, monkeypatch):
    from dreampad.plugin_catalog import CatalogEntry
    from dreampad.plugin_install import InstalledPlugin

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    records = [
        InstalledPlugin("dreampad.demo", "1.0.0", "Demo", "action", "a" * 32, "action"),
        InstalledPlugin("dreampad.other", "1.0.0", "Other", "action", "b" * 32, "action"),
    ]
    monkeypatch.setattr("dreampad.app.installed_plugins", lambda _path: records)
    monkeypatch.setattr("dreampad.app.installed_actions", lambda _path: [])
    window._catalog_entries = [
        CatalogEntry(record.identifier, record.version, record.name, "DreamApp",
                     f"Description of {record.name}", "MIT", "https://example.test/plugin.zip")
        for record in records
    ]
    window.refresh_extensions()
    window.workspace_navigation[4].click()
    window.resize(1200, 800)
    window.show()
    app.processEvents()

    for items, details in (
        (window.extension_catalog_list, window.extension_catalog_details),
        (window.extensions_list, window.installed_extension_details),
    ):
        assert items.expanded_item is None
        first = items.item(0)
        QTest.mouseClick(items.viewport(), Qt.MouseButton.LeftButton, pos=items.visualItemRect(first).center())
        app.processEvents()
        assert items.expanded_item is first
        assert "Description of Demo" in details.text()
        row = items.itemWidget(first)
        assert row is not None
        row.findChild(QPushButton).click()
        assert items.expanded_item is None
        QTest.mouseClick(items.viewport(), Qt.MouseButton.LeftButton, pos=items.visualItemRect(first).center())
        app.processEvents()
        assert items.expanded_item is first
        second = items.item(1)
        QTest.mouseClick(items.viewport(), Qt.MouseButton.LeftButton, pos=items.visualItemRect(second).center())
        app.processEvents()
        assert items.expanded_item is second
        assert "Description of Other" in details.text()
    window.filter_catalog()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.extension_catalog_list.setCurrentRow(0)
    assert "Description of Demo" in window.extension_catalog_details.text()
    window.close()
    app.processEvents()


def test_expanded_extension_delegate_does_not_paint_title_under_details(tmp_path, monkeypatch):
    from dreampad.plugin_catalog import CatalogEntry
    from dreampad.plugin_install import InstalledPlugin

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    record = InstalledPlugin("dreampad.demo", "1.0.0", "Demo", "action", "a" * 32, "action")
    monkeypatch.setattr("dreampad.app.installed_plugins", lambda _path: [record])
    monkeypatch.setattr("dreampad.app.installed_actions", lambda _path: [])
    window._catalog_entries = [
        CatalogEntry(record.identifier, record.version, record.name, "DreamApp",
                     "Description", "MIT", "https://example.test/plugin.zip")
    ]
    window.refresh_extensions()
    window.show_workspace_page(4)
    window.show()
    app.processEvents()

    for items in (window.extension_catalog_list, window.extensions_list):
        item = items.item(0)
        items.setCurrentRow(0)
        app.processEvents()
        option = QStyleOptionViewItem()
        option.initFrom(items)
        option.rect = QRect(0, 0, 600, 200)

        def paint_item():
            image = QImage(600, 200, QImage.Format.Format_ARGB32)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            items.itemDelegate().paint(painter, option, items.indexFromItem(item))
            painter.end()
            return image

        title, icon = item.text(), item.icon()
        expanded = paint_item()
        item.setText("A different title that must not appear below the expanded row")
        item.setIcon(QIcon())
        assert paint_item() == expanded
        item.setText(title)
        item.setIcon(icon)
        items.collapse_details()
        collapsed = paint_item()
        item.setText("A different title")
        assert paint_item() != collapsed

    window.close()
    app.processEvents()


def test_marketplace_settings_shortcut_and_empty_address(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    window.workspace_navigation[4].click()
    window.marketplace_settings_button.click()
    assert window.workspace_pages.currentIndex() == 3
    assert window.general_settings_button.isChecked()
    assert not window.general_settings_panel.isHidden()
    window.workspace_navigation[4].click()
    window.extension_catalog_refresh.click()
    assert window.workspace_pages.currentIndex() == 3
    assert warnings == ["Set the marketplace address in Settings first."]
    window.close()
    app.processEvents()


def test_expanded_marketplace_description_fits_after_resize(tmp_path):
    from dreampad.plugin_catalog import CatalogEntry

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window._catalog_entries = [
        CatalogEntry("dreampad.demo", "1.0.0", "Demo", "DreamApp",
                     "Detailed example description " * 30, "MIT", "https://example.test/demo.zip")
    ]
    window.filter_catalog()
    window.workspace_navigation[4].click()
    window.resize(1200, 800)
    window.show()
    window.extension_catalog_list.setCurrentRow(0)
    app.processEvents()
    app.processEvents()
    details = window.extension_catalog_details
    assert details.height() >= details.heightForWidth(details.width())
    window.extensions_columns.moveSplitter(window.extensions_columns.sizes()[0] - 100, 1)
    app.processEvents()
    app.processEvents()
    assert details.height() >= details.heightForWidth(details.width())
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_copy_button_to_another_profile_preserves_action_references(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    source_button = Button("source", "Build", shortcut="Ctrl+B", icon="dreampad:save")
    source_page = Page("Source", ("source",) + (None,) * (PAGE_SIZE - 1))
    target_page = Page("Target", (None,) * PAGE_SIZE)
    source = replace(window.profiles[1], buttons=(source_button,), pages=(source_page,))
    destination = replace(window.profiles[2], buttons=(), pages=(target_page,))
    profiles = window.profiles.copy()
    profiles[1] = source
    profiles[2] = destination
    assert window.persist(profiles, 1)

    window.copy_button_to_target(destination.id, target_page.id, "source")

    saved = next(profile for profile in load(path) if profile.id == destination.id)
    copied_id = saved.pages[0].slots[0]
    assert copied_id and copied_id != source_button.id
    assert next(button for button in saved.buttons if button.id == copied_id) == replace(
        source_button, id=copied_id,
    )
    assert saved.buttons[0].icon == "dreampad:save"
    assert window.list.currentRow() == 2
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_dragged_action_dialog_starts_after_action_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = replace(window.profiles[1], buttons=(), pages=(
        Page("Empty", (None,) * PAGE_SIZE),
    ))
    profiles = window.profiles.copy()
    profiles[1] = profile
    assert window.persist(profiles, 1)
    steps = []
    monkeypatch.setattr(
        ButtonDialog, "exec",
        lambda dialog: (steps.append(dialog.steps.currentIndex()), QDialog.DialogCode.Rejected)[1],
    )

    window.apply_action_to_tile((1, 0, profile, Button("template", "Example")), 0)

    assert steps == [1]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_button_editor_resolves_relative_icon_from_profile_directory(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    image = QImage(10, 10, QImage.Format.Format_ARGB32)
    image.fill(QColor("#00aa00"))
    assert image.save(str(tmp_path / "icon.png"))
    window = MainWindow(tmp_path / "profiles.json")
    window.update_buttons((Button("fit", "", icon="icon.png"),))
    window.buttons.setCurrentRow(0)
    previews = []

    def inspect_preview(dialog):
        previews.append(not dialog.tile_preview.icon().isNull())
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ButtonDialog, "exec", inspect_preview)
    window.edit_button()
    assert previews == [True]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_profile_grid_edits_occupied_tile_without_executing_action(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.update_buttons((Button("fit", "Fit", color="#AABBCC", shortcut="Ctrl+F"),))
    window.name.setText("Unsaved")
    assert len(window.grid_tiles) == PAGE_SIZE
    assert window.grid_tiles[0].text() == "" and not window.grid_tiles[0].icon().isNull()
    assert "Fit" in window.grid_tiles[0].accessibleName()
    assert window.grid_tiles[0].property("tileColor") == "#AABBCC"
    assert "transparent" in window.grid_tiles[0].styleSheet()
    assert "empty" in window.grid_tiles[1].toolTip().lower()
    assert window.grid_tiles[1].property("tileColor") == ""
    monkeypatch.setattr("dreampad.app.send_shortcut", lambda *_args: pytest.fail("Action must not execute"))

    def edit(dialog):
        assert dialog.value().id == "fit"
        dialog.name.setText("Fit view")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ButtonDialog, "exec", edit)
    window.grid_tiles[0].click()
    assert window.profiles[0].buttons[0].name == "Fit view"
    assert window.name.text() == "Unsaved"
    assert "Fit view" in window.grid_tiles[0].accessibleName()
    assert window.grid_tiles[0].isChecked()
    reloaded = MainWindow(path)
    assert reloaded.profiles[0].buttons[0].name == "Fit view"
    reloaded.close()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_profile_grid_adds_to_clicked_empty_slot_and_cancel_is_noop(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    profile = replace(
        window.profiles[0], buttons=(),
        pages=(Page("First", (None,) * PAGE_SIZE), Page("Second", (None,) * PAGE_SIZE)),
    )
    assert window.persist_current_profile(profile)
    window.page_selector.setCurrentIndex(1)
    before = window.profiles[0]
    monkeypatch.setattr(ButtonDialog, "exec", lambda _dialog: QDialog.DialogCode.Rejected)
    window.grid_tiles[9].click()
    assert window.profiles[0] == before

    def add(dialog):
        dialog.name.setText("Target")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ButtonDialog, "exec", add)
    window.grid_tiles[9].click()
    profile = window.profiles[0]
    assert profile.pages[1].slots[9] == profile.buttons[0].id
    assert profile.pages[1].slots[0] is None
    assert "Target" in window.grid_tiles[9].accessibleName()
    reloaded = MainWindow(path)
    assert reloaded.profiles[0].pages[1].slots[9] == profile.buttons[0].id
    reloaded.close()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_profile_grid_reports_save_failure_without_adding_a_button(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    before = window.profiles[0]
    errors = []

    def add(dialog):
        dialog.name.setText("Target")
        return QDialog.DialogCode.Accepted

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(ButtonDialog, "exec", add)
    monkeypatch.setattr("dreampad.app.save", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window.grid_tiles[9].click()
    assert window.profiles[0] == before
    assert window.grid_tiles[9].text() == ""
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_profile_grid_rejects_edit_if_page_changes_during_dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.update_buttons((Button("fit", "Fit"),))
    profile = window.profiles[0]
    assert window.persist_current_profile(replace(profile, pages=profile.pages + (Page("Second", (None,) * PAGE_SIZE),)))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))

    def edit_after_page_change(dialog):
        dialog.name.setText("Changed")
        window.page_selector.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ButtonDialog, "exec", edit_after_page_change)
    window.grid_tiles[0].click()
    assert window.profiles[0].buttons[0].name == "Fit"
    assert warnings and "changed" in warnings[0].lower()
    window.close()
    app.processEvents()


def test_profile_grid_remains_accessible_in_a_short_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.list.setCurrentRow(1)
    window.resize(750, 500)
    window.show()
    app.processEvents()
    assert window.height() <= 500
    assert window.centralWidget().verticalScrollBar().maximum() > 0
    window.centralWidget().ensureWidgetVisible(window.grid_tiles[-1])
    assert window.grid_tiles[-1].isVisible()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_default_editor_matches_ten_home_tiles_and_moves_between_pages(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.show()
    app.processEvents()
    assert window.home_clock_preview.isVisible() and window.home_volume_preview.isVisible()
    assert all(tile.isVisible() for tile in window.grid_tiles[:10])
    assert all(tile.isHidden() for tile in window.grid_tiles[10:])
    assert window.tile_grid.getItemPosition(window.tile_grid.indexOf(window.grid_tiles[9]))[:2] == (4, 4)
    assert window.tile_grid.getItemPosition(window.tile_grid.indexOf(window.home_volume_preview))[:2] == (0, 5)
    window.update_buttons(tuple(Button(str(i), f"App {i}") for i in range(11)))
    window.page_selector.setCurrentIndex(2)
    window.buttons.setCurrentRow(0)
    window.move_button(9)
    assert window.profiles[0].pages[0].slots[9] == "10"
    assert window.profiles[0].pages[2].slots[0] == "9"
    window.list.setCurrentRow(1)
    assert window.home_clock_preview.isHidden() and all(not tile.isHidden() for tile in window.grid_tiles)
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_layout_reflows_without_losing_editor_state(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.update_buttons((Button("fit", "Fit"),))
    window.buttons.setCurrentRow(0)
    window.name.setText("Unsaved")
    window.resize(750, 700)
    window.show()
    app.processEvents()
    assert window.content_layout.direction() == QBoxLayout.Direction.TopToBottom
    assert window.header_layout.direction() == QBoxLayout.Direction.TopToBottom
    assert window.grid_tiles[0].isChecked()
    window.resize(1180, 780)
    app.processEvents()
    assert window.content_layout.direction() == QBoxLayout.Direction.LeftToRight
    assert window.header_layout.direction() == QBoxLayout.Direction.LeftToRight
    assert window.name.text() == "Unsaved"
    assert window.grid_tiles[0].isChecked()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_add_edit_and_delete_button_through_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    assert window.update_buttons(())

    def accept_with_name(dialog):
        dialog.name.setText("Fit")
        dialog.shortcut.setText("V, F")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ButtonDialog, "exec", accept_with_name)
    window.grid_tiles[0].click()
    assert window.buttons.item(0).text() == "Fit"
    window.buttons.setCurrentRow(0)

    def edit_name(dialog):
        dialog.name.setText("Fit view")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ButtonDialog, "exec", edit_name)
    window.grid_tiles[0].click()
    assert window.profiles[0].buttons[0].name == "Fit view"
    assert window.profiles[0].buttons[0].shortcut == "V, F"
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    def choose_delete():
        menu = QApplication.activePopupWidget()
        menu.setActiveAction(menu.actions()[0])
        QTest.keyClick(menu, Qt.Key.Key_Return)

    QTimer.singleShot(0, choose_delete)
    window.grid_tiles[0].customContextMenuRequested.emit(QPoint(1, 1))
    assert not window.profiles[0].buttons
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_context_menu_deletes_right_clicked_button_only(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.update_buttons((Button("a", "One"), Button("b", "Two")))
    window.buttons.setCurrentRow(0)
    window.name.setText("Unsaved name")
    labels = {button.text() for button in window.findChildren(QPushButton)}
    assert labels.isdisjoint({"Move earlier", "Move later", "Add button", "Edit button", "Delete button"})
    opened = []

    def choose_delete():
        menu = QApplication.activePopupWidget()
        assert isinstance(menu, QMenu)
        opened.append([action.text() for action in menu.actions()])
        menu.setActiveAction(menu.actions()[0])
        QTest.keyClick(menu, Qt.Key.Key_Return)

    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    window.grid_tiles[2].customContextMenuRequested.emit(QPoint(1, 1))
    assert not opened
    QTimer.singleShot(0, choose_delete)
    window.grid_tiles[1].customContextMenuRequested.emit(QPoint(1, 1))
    assert opened == [["Delete button", "Move to page", "Copy to page"]]
    assert tuple(button.id for button in window.profiles[0].buttons) == ("a", "b")
    assert window.buttons.currentItem().data(Qt.ItemDataRole.UserRole) == "b"
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    QTimer.singleShot(0, choose_delete)
    window.grid_tiles[1].customContextMenuRequested.emit(QPoint(1, 1))
    assert tuple(button.id for button in window.profiles[0].buttons) == ("a",)
    assert tuple(button.id for button in load(path)[0].buttons) == ("a",)
    assert window.name.text() == "Unsaved name"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_context_menu_does_not_delete_after_page_changes(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.update_buttons((Button("a", "One"),))
    profile = window.profiles[0]
    assert window.persist_current_profile(replace(profile, pages=profile.pages + (Page("Second", (None,) * PAGE_SIZE),)))
    def choose_delete():
        menu = QApplication.activePopupWidget()
        menu.setActiveAction(menu.actions()[0])
        QTest.keyClick(menu, Qt.Key.Key_Return)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    def change_page(*_):
        window.page_selector.setCurrentIndex(1)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", change_page)
    QTimer.singleShot(0, choose_delete)
    window.grid_tiles[0].customContextMenuRequested.emit(QPoint(1, 1))
    assert tuple(button.id for button in window.profiles[0].buttons) == ("a",)
    assert warnings and "changed" in warnings[0]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_context_menu_moves_right_clicked_button_to_first_free_slot(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(1)
    buttons = (Button("a", "One"), Button("b", "Two"), Button("c", "Three"))
    profile = replace(window.profiles[1], buttons=buttons, pages=(
        Page("First", ("a", "b") + (None,) * (PAGE_SIZE - 2)),
        Page("Second", ("c", None) + (None,) * (PAGE_SIZE - 2)),
    ))
    assert window.persist_current_profile(profile)
    window.buttons.setCurrentRow(0)
    window.name.setText("Unsaved name")

    def choose_page():
        menu = QApplication.activePopupWidget()
        submenu = menu.actions()[1].menu()
        assert [action.text() for action in submenu.actions()] == ["1: First", "2: Second"]
        menu.setActiveAction(menu.actions()[1])
        QTest.keyClick(menu, Qt.Key.Key_Right)
        submenu.setActiveAction(submenu.actions()[1])
        QTest.keyClick(submenu, Qt.Key.Key_Return)

    QTimer.singleShot(0, choose_page)
    window.grid_tiles[1].customContextMenuRequested.emit(QPoint(1, 1))
    result = load(path)[1]
    assert result.pages[0].slots[:2] == ("a", None)
    assert result.pages[1].slots[:2] == ("c", "b")
    assert window.name.text() == "Unsaved name"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_context_menu_copies_button_to_selected_page_in_same_profile(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(1)
    original = Button("source", "Build", shortcut="ctrl+b", color="#123456", description="Compile")
    profile = replace(window.profiles[1], buttons=(original,), pages=(
        Page("First", ("source",) + (None,) * (PAGE_SIZE - 1)),
        Page("Second", (None,) * PAGE_SIZE),
    ))
    assert window.persist_current_profile(profile)

    def choose_copy_target():
        menu = QApplication.activePopupWidget()
        submenu = menu.actions()[2].menu()
        assert [action.text() for action in submenu.actions()] == ["1: First", "2: Second"]
        menu.setActiveAction(menu.actions()[2])
        QTest.keyClick(menu, Qt.Key.Key_Right)
        submenu.setActiveAction(submenu.actions()[1])
        QTest.keyClick(submenu, Qt.Key.Key_Return)

    QTimer.singleShot(0, choose_copy_target)
    window.grid_tiles[0].customContextMenuRequested.emit(QPoint(1, 1))
    result = load(path)[1]
    copied_id = result.pages[1].slots[0]
    assert result.pages[0].slots[0] == original.id
    assert copied_id and copied_id != original.id
    assert next(button for button in result.buttons if button.id == copied_id) == replace(original, id=copied_id)
    assert window.list.currentRow() == 1
    assert window.page_selector.currentIndex() == 1
    assert window.buttons.currentItem().data(Qt.ItemDataRole.UserRole) == copied_id
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_copy_button_dialog_targets_only_current_profile_and_rejects_stale_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(1)
    original = Button("source", "Build")
    profile = replace(window.profiles[1], buttons=(original,), pages=(
        Page("First", ("source",) + (None,) * (PAGE_SIZE - 1)),
        Page("Second", (None,) * PAGE_SIZE),
    ))
    assert window.persist_current_profile(profile)
    warnings = []

    def change_profile(dialog):
        assert dialog.windowTitle() == "Copy button"
        assert [dialog.page.itemText(i) for i in range(dialog.page.count())] == ["1: First", "2: Second"]
        dialog.page.setCurrentIndex(1)
        window.list.setCurrentRow(2)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MoveButtonDialog, "exec", change_profile)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    window.buttons.setCurrentRow(0)
    assert window.copy_to.isEnabled()
    window.copy_button_to()
    assert "changed" in warnings[-1]
    assert window.profiles[1] == profile
    assert window.profiles[2] != profile
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_copy_button_control_copies_to_another_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.list.setCurrentRow(1)
    original = Button("source", "Build", shortcut="ctrl+b")
    profile = replace(window.profiles[1], buttons=(original,), pages=(
        Page("First", ("source",) + (None,) * (PAGE_SIZE - 1)),
        Page("Second", (None,) * PAGE_SIZE),
    ))
    assert window.persist_current_profile(profile)
    window.buttons.setCurrentRow(0)

    def choose_second_page(dialog):
        dialog.page.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MoveButtonDialog, "exec", choose_second_page)
    window.copy_button_to()
    result = load(path)[1]
    copied_id = result.pages[1].slots[0]
    assert result.pages[0].slots[0] == original.id
    assert copied_id and copied_id != original.id
    assert next(button for button in result.buttons if button.id == copied_id) == replace(original, id=copied_id)
    assert window.page_selector.currentIndex() == 1
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_context_move_ignores_changed_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    window.update_buttons((Button("a", "One"), Button("b", "Two")))
    profile = window.profiles[1]
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    def select_after_selection_changes():
        menu = QApplication.activePopupWidget()
        submenu = menu.actions()[1].menu()
        window.buttons.setCurrentRow(1)
        menu.setActiveAction(menu.actions()[1])
        QTest.keyClick(menu, Qt.Key.Key_Right)
        submenu.setActiveAction(submenu.actions()[0])
        QTest.keyClick(submenu, Qt.Key.Key_Return)

    QTimer.singleShot(0, select_after_selection_changes)
    window.grid_tiles[0].customContextMenuRequested.emit(QPoint(1, 1))
    assert window.profiles[1] == profile and "changed" in warnings[-1]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_move_to_page_rejects_full_home_health_and_stale_dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(HOME_SIZE + 1))
    profile = replace(window.profiles[0], buttons=buttons, pages=(
        Page("Home", tuple(str(i) for i in range(HOME_SIZE)) + (None,) * (PAGE_SIZE - HOME_SIZE), "home"),
        Page("Health", (None,) * PAGE_SIZE, "health"),
        Page("Other", (str(HOME_SIZE),) + (None,) * (PAGE_SIZE - 1)),
    ), selected_page_index=2)
    assert window.persist_current_profile(profile)
    window.buttons.setCurrentRow(0)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    target = [0]
    monkeypatch.setattr(MoveButtonDialog, "exec", lambda dialog: (
        dialog.page.setCurrentIndex(target[0]) or QDialog.DialogCode.Accepted))
    window.move_button_to()
    assert warnings[-1] == "The selected page has no free positions."
    target[0] = 1
    window.move_button_to()
    assert "health page" in warnings[-1]
    assert load(path)[0] == profile

    def change_page(dialog):
        dialog.page.setCurrentIndex(0)
        window.page_selector.setCurrentIndex(0)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MoveButtonDialog, "exec", change_page)
    window.move_button_to()
    assert "changed" in warnings[-1]
    assert window.profiles[0].pages == profile.pages
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_move_to_home_uses_first_free_home_position(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    buttons = (Button("a", "One"), Button("b", "Two"), Button("c", "Three"))
    profile = replace(window.profiles[0], buttons=buttons, pages=(
        Page("Home", ("a", None, "b") + (None,) * (PAGE_SIZE - 3), "home"),
        Page("Other", ("c",) + (None,) * (PAGE_SIZE - 1)),
    ), selected_page_index=1)
    assert window.persist_current_profile(profile)
    window.buttons.setCurrentRow(0)
    monkeypatch.setattr(MoveButtonDialog, "exec", lambda dialog: (
        dialog.page.setCurrentIndex(0) or QDialog.DialogCode.Accepted))
    window.move_button_to()
    assert window.profiles[0].pages[0].slots[:3] == ("a", "c", "b")
    assert window.profiles[0].pages[1].slots[0] is None
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_drag_tiles_swaps_and_moves_to_empty_slot_without_editing(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.update_buttons((Button("a", "One"), Button("b", "Two")))
    window.name.setText("Unsaved name")
    window.show()
    app.processEvents()
    edit_dialogs = []
    monkeypatch.setattr(ButtonDialog, "exec", lambda _: edit_dialogs.append(True) or QDialog.DialogCode.Rejected)
    destination = [1]

    class Drop:
        def __init__(self, drag):
            self.drag = drag
            self.accepted = False

        def mimeData(self):
            return self.drag.mimeData()

        def source(self):
            return self.drag.source()

        def acceptProposedAction(self):
            self.accepted = True

        def ignore(self):
            self.accepted = False

    def perform_drop(drag, *_):
        event = Drop(drag)
        target = window.grid_tiles[destination[0]]
        target.dragEnterEvent(event)
        assert event.accepted
        target.dropEvent(event)
        assert event.accepted
        return Qt.DropAction.MoveAction

    class FakeDrag:
        def __init__(self, source):
            self._source = source

        def source(self):
            return self._source

        def setMimeData(self, mime):
            self._mime = mime

        def mimeData(self):
            return self._mime

        def setPixmap(self, _pixmap):
            pass

        def exec(self, *_):
            return perform_drop(self)

    monkeypatch.setattr("dreampad.app.QDrag", FakeDrag)

    def drag_from(index):
        tile = window.grid_tiles[index]
        QTest.mousePress(tile, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        move = QMouseEvent(QEvent.Type.MouseMove, QPointF(25, 5), QPointF(tile.mapToGlobal(QPoint(25, 5))), Qt.MouseButton.NoButton,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(tile, move)
        QTest.mouseRelease(tile, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))

    drag_from(0)
    assert window.profiles[0].pages[0].slots[:3] == ("b", "a", None)
    destination[0] = 2
    drag_from(1)
    assert window.profiles[0].pages[0].slots[:3] == ("b", None, "a")
    assert load(path)[0].pages[0].slots[:3] == ("b", None, "a")
    assert not edit_dialogs
    assert window.name.text() == "Unsaved name"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_tile_drag_rejects_empty_foreign_and_stale_sources(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.update_buttons((Button("a", "One"),))
    profile = window.profiles[0]
    assert window.persist_current_profile(replace(profile, pages=profile.pages + (Page("Second", (None,) * PAGE_SIZE),)))
    assert not window.begin_tile_drag(1)
    assert window.begin_tile_drag(0)
    assert not window.can_drop_tile(object(), 1)
    assert not window.can_drop_tile(window.grid_tiles[0], HOME_SIZE)
    assert window.can_drop_tile(window.grid_tiles[0], 1)
    window.page_selector.setCurrentIndex(1)
    assert not window.can_drop_tile(window.grid_tiles[0], 1)
    window.end_tile_drag()
    assert window.profiles[0].pages[0].slots[0] == "a"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_action_drag_configures_replaces_and_rejects_stale_targets(tmp_path, monkeypatch, counter_action_package):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    window.install_extension(counter_action_package)
    assert window.list.currentRow() == 0
    window.action_search.setText("counter")
    item = next(window.action_list.item(i) for i in range(window.action_list.count())
                if "Counter" in window.action_list.item(i).text())
    assert not item.isHidden()
    template = item.data(Qt.ItemDataRole.UserRole)
    assert window.begin_action_drag(template)
    assert not window.can_drop_action(object(), 0)
    assert not window.can_drop_action(window.action_list, HOME_SIZE)
    assert window.can_drop_action(window.action_list, 3)
    class Drop:
        def __init__(self):
            from PySide6.QtCore import QMimeData
            self.mime = QMimeData()
            self.mime.setData(window.action_list.mime_type, b"")
            self.accepted = False
        def mimeData(self):
            return self.mime
        def source(self):
            return window.action_list
        def acceptProposedAction(self):
            self.accepted = True
        def ignore(self):
            self.accepted = False
    monkeypatch.setattr(ButtonDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    class FakeDrag:
        def __init__(self, source):
            assert source is window.action_list
        def setMimeData(self, mime):
            self.mime = mime
        def exec(self, *_):
            event = Drop()
            event.mime = self.mime
            window.grid_tiles[3].dragEnterEvent(event)
            assert event.accepted
            window.grid_tiles[3].dropEvent(event)
            assert event.accepted
            return Qt.DropAction.CopyAction
    monkeypatch.setattr("dreampad.app.QDrag", FakeDrag)
    window.action_list.setCurrentItem(item)
    window.action_list.startDrag(Qt.DropAction.CopyAction)
    assert window.dragged_action is None
    app.processEvents()
    profile = window.profiles[0]
    identifier = profile.pages[0].slots[3]
    button = next(button for button in profile.buttons if button.id == identifier)
    assert button.action_type == "integration" and Path(button.script_path).exists()
    assert load(path)[0] == profile

    before = profile
    assert window.begin_action_drag(template)
    snapshot = window.dragged_action
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.No)
    window.apply_action_to_tile(snapshot, 3)
    assert window.profiles[0] == before
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ButtonDialog, "exec", lambda _dialog: QDialog.DialogCode.Rejected)
    window.apply_action_to_tile(snapshot, 3)
    assert window.profiles[0] == before
    monkeypatch.setattr(ButtonDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    window.apply_action_to_tile(snapshot, 3)
    assert window.profiles[0].pages[0].slots[3] != identifier
    assert len(window.profiles[0].buttons) == len(before.buttons)
    assert window.begin_action_drag(template)
    stale = window.dragged_action
    window.page_selector.setCurrentIndex(1)
    assert not window.can_drop_action(window.action_list, 0)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    window.apply_action_to_tile(stale, 0)
    assert warnings
    assert not window.begin_action_drag(template)
    window.page_selector.setCurrentIndex(0)
    before = window.profiles[0]
    assert window.begin_action_drag(template)
    def switch_page_during_dialog(_dialog):
        window.page_selector.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted
    monkeypatch.setattr(ButtonDialog, "exec", switch_page_during_dialog)
    window.apply_action_to_tile(window.dragged_action, 4)
    assert window.profiles[0].buttons == before.buttons
    assert window.profiles[0].pages == before.pages
    assert len(warnings) == 2
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_action_palette_displays_builtin_and_extension_icons(tmp_path, monkeypatch, counter_action_package):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    builtins = {
        window.action_list.item(index).data(Qt.ItemDataRole.UserRole).action_type:
        window.action_list.item(index)
        for index in range(window.action_list.count())
    }
    assert set(builtins) == {
        "shortcut", "macro", "script", "integration", "clock",
        "application", "folder", "window_layout", "website", "navigate",
    }
    assert all(not item.icon().isNull() for item in builtins.values())
    assert window.action_list.iconSize().width() == 32
    for index in range(window.action_list.count()):
        normal = window.action_list.item(index)
        footer = window.footer_action_list.item(index)
        assert normal.icon().cacheKey() == footer.icon().cacheKey()
        assert normal.data(Qt.ItemDataRole.UserRole) == footer.data(Qt.ItemDataRole.UserRole)

    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    window.install_extension(counter_action_package)
    extension_item = next(
        window.action_list.item(index) for index in range(window.action_list.count())
        if "Counter" in window.action_list.item(index).text()
    )
    assert not extension_item.icon().isNull()
    assert extension_item.toolTip() == "Count presses; long press resets."
    footer_item = next(
        window.footer_action_list.item(index) for index in range(window.footer_action_list.count())
        if "Counter" in window.footer_action_list.item(index).text()
    )
    assert footer_item.icon().cacheKey() == extension_item.icon().cacheKey()
    assert footer_item.toolTip() == extension_item.toolTip()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_action_extension_uninstall_keeps_buttons_and_removes_list_entry(tmp_path, monkeypatch, counter_action_package):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: QMessageBox.StandardButton.Yes)
    window.install_extension(counter_action_package)
    item = next(window.action_list.item(i) for i in range(window.action_list.count())
                if "Counter" in window.action_list.item(i).text())
    template = item.data(Qt.ItemDataRole.UserRole)
    assert window.begin_action_drag(template)
    monkeypatch.setattr(ButtonDialog, "exec", lambda _dialog: QDialog.DialogCode.Accepted)
    window.apply_action_to_tile(window.dragged_action, 0)
    before = window.profiles[:]
    window.extensions_list.setCurrentRow(0)
    window.extension_remove.click()
    assert window.profiles == before
    assert all("Counter" not in window.action_list.item(i).text() for i in range(window.action_list.count()))
    assert Path(window.profiles[0].buttons[0].script_path).exists()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_adding_template_persists_without_losing_unsaved_profile_fields(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.name.setText("Unsaved")
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kwargs: ("KiCad", True))
    window.add_template()
    assert window.name.text() == "Unsaved"
    assert "Route" in [button.name for button in window.profiles[0].buttons]
    saved = MainWindow(path)
    assert saved.profiles[0].buttons == window.profiles[0].buttons
    window.close()
    saved.close()
    app.processEvents()


def test_device_metrics_are_displayed_and_cleared_on_disconnect(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.device_probe.metrics = DeviceMetrics(3661, 1024, 2048, 4096, 8192)
    window.device_probe.metrics_changed.emit(window.device_probe.metrics)
    assert "1:01:01" in window.metrics.text()
    assert "1.0 / 2.0 KiB" in window.metrics.text()
    assert "4.0 / 8.0 KiB" in window.metrics.text()
    window.disconnect_usb()
    assert window.metrics.text() == "Telemetry: unavailable"
    window.close()
    app.processEvents()


def test_device_info_displays_temperature_unavailability_and_disconnect(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.device_probe.info = DeviceInfo("0.1.0-dev", -25)
    window.device_probe.info_changed.emit(window.device_probe.info)
    assert "0.1.0-dev" in window.device_info.text()
    assert "-2.5 °C" in window.device_info.text()
    window.device_probe.info = DeviceInfo("0.1.0-dev", None)
    window.device_probe.info_changed.emit(window.device_probe.info)
    assert "Chip temperature: unavailable" in window.device_info.text()
    window.disconnect_usb()
    assert window.device_info.text() == "Device info: unavailable"
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_reorder_crosses_page_boundary_and_persists(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.list.setCurrentRow(1)
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(PAGE_SIZE + 1))
    window.update_buttons(buttons)
    window.name.setText("Unsaved name")
    window.page_selector.setCurrentIndex(1)
    window.buttons.setCurrentRow(0)
    window.move_button(PAGE_SIZE - 1)
    assert window.page_selector.currentIndex() == 0
    assert window.buttons.currentRow() == PAGE_SIZE - 1
    assert window.profiles[1].buttons[PAGE_SIZE - 1] == buttons[-1]
    assert window.name.text() == "Unsaved name"
    reloaded = MainWindow(path)
    preview = ProfilePreview(reloaded.profiles[1])
    assert preview.tiles[-1].accessibleName() == buttons[-1].name
    preview.next.click()
    assert preview.tiles[0].accessibleName() == buttons[-2].name
    preview.close()
    reloaded.close()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_move_to_page_uses_first_free_position(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.list.setCurrentRow(1)
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(PAGE_SIZE + 3))
    window.update_buttons(buttons)
    window.page_selector.setCurrentIndex(0)
    window.buttons.setCurrentRow(0)

    def choose_last_page(dialog):
        assert dialog.page.itemText(1).startswith("2:")
        dialog.page.setCurrentIndex(1)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(MoveButtonDialog, "exec", choose_last_page)
    window.move_button_to()
    assert window.page_selector.currentIndex() == 1
    assert window.buttons.currentRow() == 3
    assert window.profiles[1].pages[1].slots[:4] == tuple(str(PAGE_SIZE + i) for i in range(3)) + ("0",)
    assert window.profiles[1].pages[0].slots[0] is None
    assert len(window.profiles[1].buttons) == len(buttons)
    assert "Page 2" in window.button_position.text()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_reorder_save_failure_keeps_original_order_and_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    original = (Button("a", "One"), Button("b", "Two"))
    window.update_buttons(original)
    window.buttons.setCurrentRow(1)
    errors = []
    monkeypatch.setattr("dreampad.app.save", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    window.move_button(0)
    assert errors and "disk full" in errors[-1]
    assert window.profiles[0].buttons == original
    assert window.buttons.currentRow() == 1
    window.close()
    app.processEvents()


def test_move_dialog_lists_page_names():
    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    pages = tuple(Page(f"Page {i + 1}", (None,) * PAGE_SIZE) for i in range(101))
    dialog = MoveButtonDialog(Profile("id", "CAD", (), pages=pages), 0, parent)
    assert dialog.page.count() == 101 and dialog.page.itemText(100) == "101: Page 101"
    dialog.page.setCurrentIndex(100)
    assert dialog.destination() == 100
    dialog.close()
    parent.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_cancel_move_does_not_change_profile(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    original = (Button("a", "One"), Button("b", "Two"))
    window.update_buttons(original)
    window.buttons.setCurrentRow(0)
    monkeypatch.setattr(MoveButtonDialog, "exec", lambda _: QDialog.DialogCode.Rejected)
    window.move_button_to()
    assert window.profiles[0].buttons == original
    assert window.buttons.currentRow() == 0
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_create_rename_and_delete_page_preserves_other_pages(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.update_buttons((Button("a", "One"),))
    window.name.setText("Unsaved")
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Sketch", True))
    window.add_page()
    assert window.page_selector.currentIndex() == 2
    assert window.name.text() == "Unsaved"
    window.update_buttons(window.profiles[0].buttons + (Button("b", "Two"),))
    assert window.profiles[0].pages[2].slots[0] == "b"
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Drawing", True))
    window.rename_page()
    assert window.profiles[0].pages[2].name == "Drawing"
    questions = []
    monkeypatch.setattr(QMessageBox, "question", lambda *args: questions.append(args[2]) or QMessageBox.StandardButton.No)
    window.delete_page()
    assert len(window.profiles[0].pages) == 3 and "1 button" in questions[-1]
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    window.delete_page()
    assert [button.id for button in window.profiles[0].buttons] == ["a"]
    assert len(window.profiles[0].pages) == 2
    assert not window.delete_page_button.isEnabled()
    reloaded = MainWindow(path)
    assert reloaded.profiles[0] == window.profiles[0]
    reloaded.close()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_reserved_cache_pages_are_read_only_in_editor(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    button = Button("cached", "Cached action")
    profile = Profile("home", "Home", (), (button,), (
        Page("Home", (None,) * PAGE_SIZE, "home"),
        Page("Cache 1", (button.id,) + (None,) * (PAGE_SIZE - 1)),
        Page("Cache 2", (None,) * PAGE_SIZE),
    ))
    save(path, [profile])
    window = MainWindow(path)
    window.page_selector.setCurrentIndex(1)
    assert not window.rename_page_button.isEnabled()
    assert not window.delete_page_button.isEnabled()
    assert not window.add_template_button.isEnabled()
    assert all(not tile.isEnabled() for tile in window.grid_tiles)
    assert "protected cache page" in window.grid_tiles[0].property("tooltipSource")
    assert not window.begin_tile_drag(0)
    assert not window.begin_action_drag(button)
    assert window.begin_action_drag(button, allow_health_page=True)
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    modified = replace(profile, buttons=(replace(button, name="Changed"),))
    assert not window.persist([modified], 0)
    assert not window.persist([], 0)
    assert len(errors) == 2 and load(path)[0] == window.profiles[0]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_page_selector_scopes_button_list_and_templates(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    first = Button("first", "Route")
    window.update_buttons((first,))
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Second", True))
    window.add_page()
    assert window.buttons.count() == 0
    window.update_buttons(window.profiles[0].buttons + (Button("second", "Fit"),))
    assert [window.buttons.item(i).text() for i in range(window.buttons.count())] == ["Fit"]
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kwargs: ("KiCad", True))
    window.add_template()
    route_buttons = [button for button in window.profiles[0].buttons if button.name.casefold() == "route"]
    assert len(route_buttons) == 1
    assert window.buttons.count() > 1
    window.page_selector.setCurrentIndex(0)
    assert [window.buttons.item(i).text() for i in range(window.buttons.count())] == ["Route"]
    window.close()
    app.processEvents()


def test_selected_page_persists_when_profile_editor_reopens(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    profile = replace(
        window.profiles[1],
        pages=(
            Page("CAD", (None,) * PAGE_SIZE),
            Page("Sketch", (None,) * PAGE_SIZE),
        ),
    )
    profiles = window.profiles.copy()
    profiles[1] = profile
    save(path, profiles)
    window.profiles = profiles
    window.refresh(1)

    window.name.setText("Unsaved name")
    window.executables.setText("unsaved.exe")
    window.page_selector.setCurrentIndex(1)
    assert window.profiles[1].selected_page_index == 1
    assert window.name.text() == "Unsaved name"
    assert window.executables.text() == "unsaved.exe"
    assert window.profiles[1].name == profile.name
    assert window.profiles[1].executables == profile.executables
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["profiles"][1]["selected_page_index"] == 1

    reloaded = MainWindow(path)
    reloaded.list.setCurrentRow(1)
    assert reloaded.page_selector.currentIndex() == 1
    window.close()
    reloaded.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_page_selection_save_failure_restores_previous_selection(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = replace(
        window.profiles[1],
        pages=(
            Page("CAD", (None,) * PAGE_SIZE),
            Page("Sketch", (None,) * PAGE_SIZE),
        ),
    )
    profiles = window.profiles.copy()
    profiles[1] = profile
    assert window.persist(profiles, 1)
    errors = []

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    monkeypatch.setattr("dreampad.app.QMessageBox.critical", lambda *args: errors.append(args[-1]))

    window.page_selector.setCurrentIndex(1)

    assert window.page_selector.currentIndex() == 0
    assert window.profiles[1].selected_page_index == 0
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


def test_send_selected_page_targets_only_the_selected_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.list.setCurrentRow(1)
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"page-v1"})
    window.update_page_send_enabled()
    assert not window.send_page_button.isEnabled()

    sent = []
    monkeypatch.setattr(window.device_probe, "send_page", lambda *args, **_kwargs: sent.append(args))
    window.send_selected_page()
    assert sent == [(window.profiles[1].pages[0], 0, 1, window.profiles[1].buttons)]
    assert "Sending page" in window.page_transfer_status.text()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_device_page_navigation_uses_displayed_profile_and_rejects_stale_requests(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    profile = replace(
        window.profiles[1],
        pages=(Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", (None,) * PAGE_SIZE)),
    )
    profiles = window.profiles.copy()
    profiles[1] = profile
    assert window.persist(profiles, 1)
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = (f"{len(sent):032x}", args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.send_selected_page()
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.list.setCurrentRow(2)
    window.name.setText("Unsaved")
    window.on_device_page_requested("0" * 32, 1)
    window.on_device_page_requested(f"{1:032x}", 2)
    assert len(sent) == 1
    window.on_device_page_requested(f"{1:032x}", 1)
    assert sent[-1] == (profile.pages[1], 1, 2, ())
    assert window.list.currentRow() == 2 and window.name.text() == "Unsaved"
    assert json.loads(path.read_text(encoding="utf-8"))["profiles"][1]["selected_page_index"] == 1
    window.on_device_page_requested(f"{1:032x}", 1)
    assert len(sent) == 2
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.profiles[1] = replace(window.profiles[1], pages=(profile.pages[0],))
    window.on_device_page_requested(f"{2:032x}", 0)
    assert len(sent) == 2
    assert "changed" in window.page_transfer_status.text()
    window.profiles[1] = replace(window.profiles[1], pages=profile.pages)
    window.on_device_page_requested(f"{1:032x}", 0)
    assert len(sent) == 2
    window.on_device_page_requested(f"{2:032x}", 0)
    assert sent[-1] == (profile.pages[0], 0, 2, ())
    window.device_probe.pending_transfer = None
    window.close()
    app.processEvents()


def test_device_page_navigation_updates_followed_editor(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("fit", "Fit")
    profile = replace(
        window.profiles[1], buttons=(button,),
        pages=(Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", ("fit",) + (None,) * (PAGE_SIZE - 1))),
    )
    window.profiles[1] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    monkeypatch.setattr(window.device_probe, "send_page", lambda *_args, **_kwargs: None)
    window.update_foreground()
    assert window.list.currentRow() == 1
    window.on_device_page_requested("a" * 32, 1)
    assert window.page_selector.currentIndex() == 1
    assert window.buttons.item(0).text() == "Fit"
    window.close()
    app.processEvents()


def test_device_page_navigation_reports_save_failure_without_sending(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = replace(
        window.profiles[1],
        pages=(Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", (None,) * PAGE_SIZE)),
    )
    window.profiles[1] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    window.on_device_page_requested("a" * 32, 1)
    assert window.profiles[1].selected_page_index == 0
    assert "disk full" in window.page_transfer_status.text()
    window.close()
    app.processEvents()


def test_device_button_diagnostic_matches_only_current_occupied_page(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("fit", "Fit", shortcut="Ctrl+F")
    profile = replace(
        window.profiles[1], buttons=(button,),
        pages=(Page("CAD", ("fit",) + (None,) * (PAGE_SIZE - 1)),),
    )
    window.profiles[1] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 1)
    window.on_device_tile_pressed("a" * 32, 0)
    assert "FreeCAD" in window.button_event_status.text()
    assert "Fit" in window.button_event_status.text()
    assert "no action" in window.button_event_status.text().lower()
    window.on_device_tile_pressed("b" * 32, 0)
    assert "ignored" in window.button_event_status.text().lower()
    window.on_device_tile_pressed("a" * 32, 1)
    assert "ignored" in window.button_event_status.text().lower()
    window.device_probe.pending_transfer = ("c" * 32, 0)
    window.on_device_tile_pressed("a" * 32, 0)
    assert "ignored" in window.button_event_status.text().lower()
    window.device_probe.pending_transfer = None
    window.profiles[1] = replace(profile, buttons=(replace(button, name="Changed"),))
    window.on_device_tile_pressed("a" * 32, 0)
    assert "changed" in window.button_event_status.text().lower()
    window.close()
    app.processEvents()


def test_device_page_navigation_updates_automatic_profile_without_duplicate_send(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = replace(
        window.profiles[1],
        pages=(Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", (None,) * PAGE_SIZE)),
    )
    window.profiles[1] = profile
    window.foreground_profile = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)
    window.send_page_button.setEnabled(True)
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = ("b" * 32, args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.on_device_page_requested("a" * 32, 1)
    assert sent == [(profile.pages[1], 1, 2, ())]
    assert window.foreground_profile.selected_page_index == 1
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.maybe_auto_send_foreground_profile()
    assert len(sent) == 1
    window.close()
    app.processEvents()


@pytest.mark.parametrize("supports_icons", [False, True])
def test_page_status_reports_default_icon_compatibility(tmp_path, monkeypatch, supports_icons):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("navigate", "Next", action_type="navigate")
    page = Page("Page", ("navigate",) + (None,) * (PAGE_SIZE - 1))
    profile = replace(window.profiles[1], buttons=(button,), pages=(page,))
    window.profiles[1] = profile
    if supports_icons:
        window.device_probe.capabilities = frozenset({"icon-raw-v1", "icon-fit-v1", "page-flow-v1"})

    def send_page(*args, **_kwargs):
        window.device_probe.pending_transfer = ("a" * 32, args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.send_profile_page(profile, 0)
    window.device_probe.pending_transfer = None
    window.on_page_sent("Sent.")
    assert ("newer firmware" in window.page_transfer_status.text()) is not supports_icons
    window.close()
    app.processEvents()


def test_auto_send_tracks_foreground_profile_and_uses_its_first_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            pass

    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    freecad_button = Button("fit", "Fit", color="#123456")
    freecad_page = Page("CAD", ("fit",) + (None,) * (PAGE_SIZE - 1))
    kicad_button = Button("route", "Route", color="#654321")
    kicad_page = Page("PCB", ("route",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(window.profiles[1], buttons=(freecad_button,), pages=(freecad_page,))
    window.profiles[2] = replace(window.profiles[2], buttons=(kicad_button,), pages=(kicad_page,))
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = ("test-transfer", args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)

    window.auto_send_profile.setChecked(False)
    window.update_foreground()
    assert not sent
    window.auto_send_profile.setChecked(True)
    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"page-v1"})
    window.update_page_send_enabled()
    assert sent == [(freecad_page, 0, 1, (freecad_button,))]
    window.update_foreground()
    assert len(sent) == 1

    executable[0] = "kicad.exe"
    window.update_foreground()
    assert len(sent) == 1
    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")
    assert sent[-1] == (kicad_page, 0, 1, (kicad_button,))
    assert "profile: KiCad" in window.foreground.text()

    window.device_probe.pending_transfer = None
    window.on_page_send_error("Transfer failed.")
    window.update_foreground()
    window.update_page_send_enabled()
    assert len(sent) == 2
    window.device_probe.connected = False
    window.update_page_send_enabled()
    assert not window.send_page_button.isEnabled()
    window.device_probe.connected = True
    window.update_page_send_enabled()
    assert sent[-1] == (kicad_page, 0, 1, (kicad_button,))
    assert len(sent) == 3

    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")
    executable[0] = "unknown.exe"
    window.update_foreground()
    assert "profile: Home" in window.foreground.text()
    assert sent[-1] == (window.profiles[0].pages[0], 0, 2, window.profiles[0].buttons)
    assert len(sent) == 4
    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")
    window.close()
    app.processEvents()


@pytest.mark.parametrize("unmatched", ["unknown.exe", None])
def test_fallback_waits_for_transfer_and_restores_last_default_page(tmp_path, monkeypatch, unmatched):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    default = replace(
        window.profiles[0], buttons=(),
        pages=(Page("Home", (None,) * PAGE_SIZE), Page("Other", (None,) * PAGE_SIZE)),
        selected_page_index=1,
    )
    window.profiles[0] = default
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window.send_page_button.setEnabled(True)
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = (f"{len(sent):032x}", args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.update_foreground()
    assert sent[-1][0] == window.profiles[1].pages[0]
    assert window.list.currentRow() == 1
    window.name.setText("Unsaved CAD")
    executable[0] = unmatched
    window.update_foreground()
    assert len(sent) == 1
    assert window.list.currentRow() == 1 and window.name.text() == "Unsaved CAD"
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    assert sent[-1] == (default.pages[1], 1, 2, ())
    assert "fallback" in window.foreground.text().lower()
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.update_foreground()
    assert len(sent) == 2
    executable[0] = "freecad.exe"
    window.update_foreground()
    assert sent[-1][0] == window.profiles[1].pages[0]
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.close()
    app.processEvents()


@pytest.mark.parametrize("ambiguous", [False, True])
def test_missing_or_ambiguous_default_is_reported_without_sending(tmp_path, monkeypatch, ambiguous):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    if ambiguous:
        window.profiles[1] = replace(window.profiles[1], name="HOME")
    else:
        window.profiles[0] = replace(window.profiles[0], name="Renamed")
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "unknown.exe")
    sent = []
    monkeypatch.setattr(window.device_probe, "send_page", lambda *args, **_kwargs: sent.append(args))
    window.send_page_button.setEnabled(True)
    window.update_foreground()
    assert not sent
    assert "home" in window.foreground.text().lower()
    assert "unavailable" in window.foreground.text().lower()
    window.close()
    app.processEvents()


def test_default_fallback_respects_auto_toggle_and_reports_foreground_errors(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.send_page_button.setEnabled(True)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "unknown.exe")
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = ("a" * 32, args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.update_foreground()
    assert not sent
    window.auto_send_profile.setChecked(True)
    assert sent == [(window.profiles[0].pages[0], 0, 2, window.profiles[0].buttons)]
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")

    def fail_foreground():
        raise OSError("access denied")

    monkeypatch.setattr("dreampad.app.foreground_executable", fail_foreground)
    window.update_foreground()
    assert "access denied" in window.foreground.text()
    assert len(sent) == 1
    window.close()
    app.processEvents()


def test_device_can_navigate_default_fallback_pages(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = replace(
        window.profiles[0], buttons=(),
        pages=(Page("Home", (None,) * PAGE_SIZE), Page("Second", (None,) * PAGE_SIZE)),
    )
    window.profiles[0] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "unknown.exe")
    window.update_foreground()
    window.send_page_button.setEnabled(True)
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = ("b" * 32, args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.on_device_page_requested("a" * 32, 1)
    assert sent == [(profile.pages[1], 1, 2, ())]
    assert window.foreground_profile.selected_page_index == 1
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.update_foreground()
    assert len(sent) == 1
    window.close()
    app.processEvents()


@pytest.mark.parametrize("change_during_transfer", [False, True])
def test_auto_send_updates_page_count_when_other_pages_change(tmp_path, monkeypatch, change_during_transfer):
    app = QApplication.instance() or QApplication([])

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            pass

    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"page-v1"})
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = (f"{len(sent):032x}", args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.update_foreground()
    window.update_page_send_enabled()
    assert len(sent) == 1 and sent[0][2] == 1
    if not change_during_transfer:
        window.device_probe.pending_transfer = None
        window.on_page_sent("sent")

    profiles = window.profiles.copy()
    profile = profiles[1]
    profiles[1] = replace(profile, pages=profile.pages + (Page("Second", (None,) * PAGE_SIZE),))
    assert window.persist(profiles, 1)

    if change_during_transfer:
        assert len(sent) == 1
        window.device_probe.pending_transfer = None
        window.on_page_sent("sent")
    assert len(sent) == 2 and sent[-1][1:3] == (0, 2)
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")

    profiles = window.profiles.copy()
    profiles[1] = replace(profiles[1], pages=profiles[1].pages[:1])
    assert window.persist(profiles, 1)
    assert len(sent) == 3 and sent[-1][1:3] == (0, 1)
    window.device_probe.pending_transfer = None
    window.on_page_sent("sent")
    window.close()
    app.processEvents()


def test_auto_send_uses_each_profiles_last_selected_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])

    class OpenPort:
        def isOpen(self):
            return True

        def close(self):
            pass

    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    fit_button = Button("fit", "Fit", color="#123456")
    sketch_button = Button("sketch", "Sketch", color="#654321")
    freecad_pages = (
        Page("CAD", ("fit",) + (None,) * (PAGE_SIZE - 1)),
        Page("Sketch", ("sketch",) + (None,) * (PAGE_SIZE - 1)),
    )
    route_button = Button("route", "Route", color="#abcdef")
    kicad_page = Page("PCB", ("route",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(
        window.profiles[1], buttons=(fit_button, sketch_button), pages=freecad_pages
    )
    window.profiles[2] = replace(window.profiles[2], buttons=(route_button,), pages=(kicad_page,))
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window.refresh(1)
    window.page_selector.setCurrentIndex(1)

    window.device_probe.port = OpenPort()
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"page-v1"})
    sent = []

    def send_page(*args, **_kwargs):
        sent.append(args)
        window.device_probe.pending_transfer = ("test-transfer", args[1])

    monkeypatch.setattr(window.device_probe, "send_page", send_page)
    window.update_page_send_enabled()
    window.update_foreground()
    assert sent == [(freecad_pages[1], 1, 2, (fit_button, sketch_button))]

    window.list.setCurrentRow(2)
    assert window.page_selector.currentIndex() == 0
    executable[0] = "kicad.exe"
    window.update_foreground()
    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 2 sent.")
    assert sent[-1] == (kicad_page, 0, 1, (route_button,))

    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")
    executable[0] = "freecad.exe"
    window.update_foreground()
    assert sent[-1] == (freecad_pages[1], 1, 2, (fit_button, sketch_button))

    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 2 sent.")
    executable[0] = "dreampad.exe"
    window.update_foreground()
    assert sent[-1] == (window.profiles[0].pages[0], 0, 2, window.profiles[0].buttons)
    window.device_probe.pending_transfer = None
    window.on_page_sent("Default sent.")
    window.list.setCurrentRow(1)
    assert window.page_selector.currentIndex() == 1
    window.page_selector.setCurrentIndex(0)
    assert len(sent) == 4
    executable[0] = "freecad.exe"
    window.update_foreground()
    assert sent[-1] == (freecad_pages[0], 0, 2, (fit_button, sketch_button))
    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")

    window.device_probe.connected = False
    window.update_page_send_enabled()
    window.device_probe.connected = True
    window.update_page_send_enabled()
    assert sent[-1] == (freecad_pages[0], 0, 2, (fit_button, sketch_button))
    window.device_probe.pending_transfer = None
    window.on_page_sent("Page 1 sent.")
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_move_to_empty_slot_keeps_source_empty_and_survives_reload(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.list.setCurrentRow(1)
    window.update_buttons((Button("a", "One"), Button("b", "Two")))
    window.buttons.setCurrentRow(0)
    window.move_button(17)
    page = window.profiles[1].pages[0]
    assert page.slots[0] is None and page.slots[1] == "b" and page.slots[17] == "a"
    assert "position 18" in window.button_position.text()
    reloaded = MainWindow(path)
    assert reloaded.profiles[1].pages[0].slots == page.slots
    reloaded.close()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_preview_opens_selected_named_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Sketch", True))
    window.add_page()
    seen = []
    monkeypatch.setattr(ProfilePreview, "exec", lambda dialog: seen.append((dialog.page, dialog.page_name.text())))
    window.preview_profile()
    assert seen == [(2, "Page name: Sketch")]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_failed_page_edit_does_not_overwrite_legacy_profile(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    legacy = json.dumps({"schema_version": 2, "profiles": [
        {"id": "p", "name": "CAD", "executables": [], "buttons": []}
    ]})
    path.write_text(legacy, encoding="utf-8")
    window = MainWindow(path)
    migrated = path.read_text(encoding="utf-8")
    assert next(tmp_path.glob("profiles.json.before-grid20-*.bak")).read_text(encoding="utf-8") == legacy
    window.name.setText("Unsaved")
    errors = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *args, **kwargs: ("Sketch", True))
    monkeypatch.setattr("dreampad.app.save", lambda *_: (_ for _ in ()).throw(OSError("disk full")))
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[2]))
    window.add_page()
    assert errors and "disk full" in errors[-1]
    assert path.read_text(encoding="utf-8") == migrated
    assert len(window.profiles[0].pages) == 1 and window.name.text() == "Unsaved"
    window.close()
    app.processEvents()


def test_firmware_timing_capture_can_be_saved(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    line = "I (100) main: PAGE_DIAG cache=miss transfer_us=84"
    output = tmp_path / "firmware-timing.log"
    window.record_firmware_timing_line(line)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(output), "Text files (*.log *.txt)"))

    window.save_firmware_timing_log()

    contents = output.read_text(encoding="utf-8")
    assert "# Lines retained: 1" in contents
    assert "# Older lines dropped: 0" in contents
    assert line in contents
    window.close()
    app.processEvents()


def test_firmware_timing_request_button_triggers_device_dump(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    requested = []
    monkeypatch.setattr(window.device_probe, "request_firmware_timing_dump", lambda: requested.append(True) or True)

    assert not window.request_firmware_timing_button.isEnabled()
    window.request_firmware_timing_button.setEnabled(True)
    window.request_firmware_timing_button.click()

    assert requested == [True]
    assert window.firmware_timing_status.source_text == "Firmware timing dump requested."
    window.close()
    app.processEvents()


def test_firmware_dump_reports_full_transfer_separately_and_saves_failures(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    output = tmp_path / "firmware-timing.log"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(output), "Text files (*.log *.txt)"))
    window.device_probe.firmware_dump_status.emit("receiving", "")
    window.record_firmware_timing_line("NAV_TIMING_BUFFER count=0 dropped=0")
    window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=0")
    assert window.navigation_dump.status == "complete"
    window.save_firmware_timing_log()
    assert "# Latest diagnostic transfer: incomplete" in output.read_text(encoding="utf-8")
    window.device_probe.firmware_dump_status.emit("incomplete", "Diagnostic dump retry limit exceeded")
    assert "retry limit exceeded" in window.firmware_timing_status.source_text
    window.save_firmware_timing_log()
    contents = output.read_text(encoding="utf-8")
    assert "# Navigation dump: complete" in contents
    assert "# Latest diagnostic transfer: incomplete" in contents
    assert "FIRMWARE_DUMP_ERROR: Diagnostic dump retry limit exceeded" in contents
    window.device_probe.firmware_dump_status.emit("receiving", "")
    window.device_probe.firmware_dump_status.emit("complete", "")
    window.save_firmware_timing_log()
    assert "# Latest diagnostic transfer: complete" in output.read_text(encoding="utf-8")
    window.close()
    app.processEvents()


def navigation_record(index: int) -> str:
    return (
        f"NAV_TIMING index={index} kind=home page=1 request_transfer= page_transfer= "
        "irq=1 press=2 lvgl_pressed=3 release=4 clicked=5 request=6 tx_start=7 sent=8 "
        "response=9 cache_lookup_start=10 cache_lookup_end=11 cache=hit first_page_frame=-1 "
        "commit=12 setup=13 refresh=14 first_flush=15 swap=16 wait_start=17 vsync1=18 "
        "vsync2=19 ready=20 path=normal staged_prepared=-1 staged_presented=-1"
    )


def test_firmware_navigation_dump_reports_missing_and_duplicate_records(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.record_firmware_timing_line("NAV_TIMING_BUFFER count=2 dropped=0")
    window.record_firmware_timing_line(navigation_record(0))
    window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=2")
    assert window.navigation_dump.status == "incomplete"
    assert "navigation dump incomplete" in window.firmware_timing_status.source_text

    window.record_firmware_timing_line("NAV_TIMING_BUFFER count=2 dropped=0")
    window.record_firmware_timing_line(navigation_record(0))
    window.record_firmware_timing_line(navigation_record(0))
    window.record_firmware_timing_line(navigation_record(1))
    window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=2")
    assert window.navigation_dump.status == "incomplete"
    window.close()
    app.processEvents()


def test_firmware_navigation_dump_accepts_complete_records_but_not_firmware_drops(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    for dropped, expected in ((0, "complete"), (1, "incomplete")):
        window.record_firmware_timing_line(f"NAV_TIMING_BUFFER count=1 dropped={dropped}")
        window.record_firmware_timing_line(navigation_record(0))
        window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=1")
        assert window.navigation_dump.status == expected
    window.close()
    app.processEvents()


@pytest.mark.parametrize("damage", [
    lambda line: line.replace(" response=9", ""),
    lambda line: line.replace(" commit=12", " commit=broken"),
    lambda line: line.replace(" cache=hit", " cache=hit cache=miss"),
    lambda line: line + " E (10) task_wdt: interrupted",
])
def test_firmware_navigation_dump_rejects_corrupted_record_with_ready_marker(tmp_path, damage):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.record_firmware_timing_line("NAV_TIMING_BUFFER count=1 dropped=0")
    window.record_firmware_timing_line(damage(navigation_record(0)))
    window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=1")
    assert window.navigation_dump.status == "incomplete"
    window.close()
    app.processEvents()


def test_firmware_navigation_dump_rejects_serial_overflow(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.record_firmware_timing_line("NAV_TIMING_BUFFER count=1 dropped=0")
    window.record_firmware_timing_line(navigation_record(0))
    window.record_firmware_timing_line("FIRMWARE_TIMING_OVERFLOW: serial line exceeded 1024 bytes and was discarded")
    window.record_firmware_timing_line("NAV_TIMING_DUMP_DONE count=1")
    assert window.navigation_dump.status == "incomplete"
    window.close()
    app.processEvents()
