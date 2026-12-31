import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage
from PySide6.QtWidgets import QApplication, QPushButton

from dreampad.preview import FOLDER_ICON, ICON_LIBRARY, PAGE_SIZE, ProfilePreview, button_icon_reference, load_icon, load_png_image
from dreampad.profiles import APPLICATION_ICON, DEFAULT_ACTION_ICONS, LIBRARY_ICON_NAMES, Button, Page, Profile


@pytest.mark.parametrize(("shortcut", "expected"), [
    ("VolumeUp", "volume-up"), ("VolumeDown", "volume-down"),
    ("VolumeMute", "volume-mute"), ("MediaPlayPause", "play-pause"),
    ("MediaStop", "stop"), ("MediaNext", "next-track"),
    ("MediaPrevious", "previous-track"), ("Ctrl+C", "copy"),
    ("shift+ctrl+s", "save-as"), ("Win+E", "computer"),
    ("Ctrl+Alt+C", "shortcut"), ("not-supported", "shortcut"),
])
def test_shortcuts_choose_unambiguous_icons(shortcut, expected):
    button = Button("b", "Action", shortcut=shortcut)
    assert button_icon_reference(button) == (f"dreampad:{expected}", "Action")
    assert button_icon_reference(Button("b", "Action", shortcut=shortcut, icon="custom.png")) == ("", "")


def test_icon_library_contains_readable_builtin_images(tmp_path):
    app = QApplication.instance() or QApplication([])
    expected = LIBRARY_ICON_NAMES | {item.removeprefix("dreampad:") for item in DEFAULT_ACTION_ICONS.values()}
    assert {path.stem for path in ICON_LIBRARY.glob("*.png")} == expected
    for name in expected:
        assert not QImage(str(ICON_LIBRARY / f"{name}.png")).isNull()
        icon, error = load_icon(f"dreampad:{name}", tmp_path, "Name")
        assert not error and not icon.isNull(), name
    app.processEvents()


@pytest.mark.parametrize("name", ["shortcut", "macro", "script", "integration", "website", "navigate", "window-layout"])
def test_default_action_icon_uses_bundled_artwork(tmp_path, name):
    image, error = load_png_image(f"dreampad:{name}", tmp_path, QSize(320, 256))
    assert not error
    assert image == QImage(str(ICON_LIBRARY / f"{name}.png"))


def test_firmware_home_volume_icons_match_desktop_assets():
    data = (Path(__file__).resolve().parents[1] / "firmware" / "src" / "home_volume_icons.bin").read_bytes()
    size = 60 * 48 * 4
    assert len(data) == 4 * size
    for index, name in enumerate(("volume-up", "volume-down", "volume-mute", "volume-on")):
        image = QImage(str(ICON_LIBRARY / f"{name}.png")).scaled(
            60, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        ).convertToFormat(QImage.Format.Format_ARGB32)
        assert data[index * size:(index + 1) * size] == image.constBits().tobytes()


def test_system_folder_defaults_follow_target():
    assert button_icon_reference(Button("b", "PC", action_type="system", shortcut="this_pc"))[0] == "dreampad:computer"
    assert button_icon_reference(Button("b", "Downloads", action_type="system", shortcut="downloads"))[0] == "dreampad:download"
    assert button_icon_reference(Button("b", "Documents", action_type="system", shortcut="documents"))[0] == FOLDER_ICON


@pytest.mark.parametrize("action", list(DEFAULT_ACTION_ICONS))
def test_default_action_icons_render_with_names_without_changing_configuration(tmp_path, action):
    app = QApplication.instance() or QApplication([])
    button = Button("id", "Action", action_type=action)
    reference, label = button_icon_reference(button)
    assert reference == DEFAULT_ACTION_ICONS[action] and label == "Action"
    preview = ProfilePreview(Profile("id", "CAD", (), (button,)), icon_base=tmp_path)
    assert not preview.tiles[0].icon().isNull()
    assert preview.tiles[0].text() == "" and preview.tiles[0].accessibleName() == "Action"
    assert button.icon == ""
    preview.close()
    app.processEvents()


def test_default_application_uses_dreampad_logo_and_custom_icon_is_preserved(tmp_path):
    app = QApplication.instance() or QApplication([])
    button = Button("id", "App", action_type="application")
    assert button_icon_reference(button) == (APPLICATION_ICON, "App")
    custom = Button("id", "", action_type="application", icon="custom.png")
    assert button_icon_reference(custom) == ("custom.png", "")
    app.processEvents()


def test_preview_paginates_without_losing_or_executing_buttons():
    app = QApplication.instance() or QApplication([])
    buttons = tuple(Button(str(i), f"Button {i}", icon="unused.png") for i in range(PAGE_SIZE + 1))
    preview = ProfilePreview(Profile("id", "CAD", (), buttons))
    assert preview.page_count == 2
    assert preview.tiles[0].text() == "Button 0"
    assert preview.tiles[-1].text() == f"Button {PAGE_SIZE - 1}"
    assert not preview.tiles[0].isEnabled()
    assert not preview.previous.isEnabled()
    preview.next.click()
    assert preview.page_label.text() == "Page 2 / 2"
    assert preview.tiles[0].text() == f"Button {PAGE_SIZE}"
    assert preview.tiles[1].isHidden()
    assert not preview.next.isEnabled()
    preview.previous.click()
    assert preview.tiles[0].text() == "Button 0"
    preview.close()
    app.processEvents()


def test_empty_preview_has_one_empty_page():
    app = QApplication.instance() or QApplication([])
    preview = ProfilePreview(Profile("id", "Empty", ()))
    assert preview.page_label.text() == "Page 1 / 1"
    assert all(tile.isHidden() for tile in preview.tiles)
    assert not preview.previous.isEnabled() and not preview.next.isEnabled()
    preview.close()
    app.processEvents()


def test_folder_preview_shows_icon_with_name_instead_of_text_only(tmp_path):
    app = QApplication.instance() or QApplication([])
    button = Button("id", "Work", icon=FOLDER_ICON, action_type="folder", folder_path=str(tmp_path))
    preview = ProfilePreview(Profile("id", "CAD", (), (button,)), icon_base=tmp_path)
    tile = preview.tiles[0]
    assert tile.text() == "" and not tile.icon().isNull()
    blank, error = load_icon(FOLDER_ICON, tmp_path)
    assert not error
    assert tile.icon().pixmap(QSize(98, 70), QIcon.Mode.Disabled).toImage() != blank.pixmap(
        QSize(98, 70), QIcon.Mode.Disabled).toImage()
    preview.close()
    app.processEvents()


def test_home_preview_has_ten_tiles_and_other_pages_keep_the_regular_grid():
    app = QApplication.instance() or QApplication([])
    profile = Profile("id", "Home", (), (Button("app", "App"),), (
        Page("Home", ("app",) + (None,) * (PAGE_SIZE - 1)),
        Page("Other", (None,) * PAGE_SIZE),
    ))
    preview = ProfilePreview(profile)
    assert not preview.home_clock.isHidden() and not preview.home_volume.isHidden()
    buttons = preview.home_volume.findChildren(QPushButton)
    assert [button.accessibleName() for button in buttons] == ["Volume up", "Volume down", "Mute"]
    assert all(not button.icon().isNull() for button in buttons)
    assert all(not tile.isHidden() for tile in preview.tiles[:10])
    assert all(tile.isHidden() for tile in preview.tiles[10:])
    assert preview.grid.getItemPosition(preview.grid.indexOf(preview.tiles[9]))[:2] == (4, 4)
    assert preview.grid.getItemPosition(preview.grid.indexOf(preview.home_volume))[:2] == (0, 5)
    preview.next.click()
    assert preview.home_clock.isHidden() and preview.home_volume.isHidden()
    assert all(tile.isHidden() for tile in preview.tiles)
    preview.close()
    app.processEvents()


def test_health_preview_shows_metrics_without_tiles():
    app = QApplication.instance() or QApplication([])
    profile = Profile("id", "Home", (), pages=(
        Page("Home", (None,) * PAGE_SIZE),
        Page("Computer health", (None,) * PAGE_SIZE, "health"),
    ))
    preview = ProfilePreview(profile, initial_page=1)
    assert all(not card.isHidden() for card in preview.health_cards)
    assert preview.health_device_heading.parentWidget() is preview.health_device
    assert preview.health_device_heading.parentWidget() is preview.health_cards[-1].parentWidget()
    assert preview.health_device_heading.text() == "DreamPad"
    assert "DreamPad" not in preview.health_cards[-1].text()
    assert all(tile.isHidden() for tile in preview.tiles)
    preview.previous.click()
    assert all(card.isHidden() for card in preview.health_cards)
    assert preview.health_device.isHidden()
    preview.close()
    app.processEvents()


def test_preview_reaches_one_hundred_pages():
    app = QApplication.instance() or QApplication([])
    buttons = tuple(Button(str(i), f"Button {i}", icon="unused.png") for i in range(PAGE_SIZE * 100))
    preview = ProfilePreview(Profile("id", "Large", (), buttons))
    for _ in range(99):
        preview.next.click()
    assert preview.page_label.text() == "Page 100 / 100"
    assert preview.tiles[-1].text() == f"Button {PAGE_SIZE * 100 - 1}"
    assert not preview.next.isEnabled()
    preview.close()
    app.processEvents()


@pytest.mark.parametrize("size", [72, 96, 128, 256])
def test_preview_displays_png_including_disabled_mode(tmp_path, size):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "icon.png"
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(path), "PNG")
    preview = ProfilePreview(Profile("id", "CAD", (), (Button("b", "", icon="icon.png"),)), icon_base=tmp_path)
    icon = preview.tiles[0].icon()
    assert not icon.isNull()
    pixel = icon.pixmap(QSize(24, 24), QIcon.Mode.Disabled).toImage().pixelColor(12, 12)
    assert pixel.red() > 200 and pixel.green() < 30
    assert preview.icon_warning.isHidden()
    preview.close()
    app.processEvents()


def test_preview_reports_icon_failures_and_clears_previous_page(tmp_path):
    app = QApplication.instance() or QApplication([])
    missing = Button("missing", "", icon="missing.png")
    buttons = (missing,) + tuple(Button(str(i), f"Button {i}", icon="unused.png") for i in range(PAGE_SIZE))
    preview = ProfilePreview(Profile("id", "CAD", (), buttons), icon_base=tmp_path)
    assert not preview.icon_warning.isHidden()
    assert "Icon:" in preview.tiles[0].toolTip()
    assert preview.tiles[0].icon().isNull()
    preview.next.click()
    assert preview.icon_warning.isHidden()
    assert preview.tiles[0].icon().isNull()
    assert "Icon:" not in preview.tiles[0].toolTip()
    preview.close()
    app.processEvents()


def test_preview_rejects_non_png_and_oversized_images(tmp_path):
    app = QApplication.instance() or QApplication([])
    bmp = tmp_path / "wrong.png"
    wrong = QImage(20, 20, QImage.Format.Format_ARGB32)
    assert wrong.save(str(bmp), "BMP")
    oversized = tmp_path / "wide.png"
    wide = QImage(4097, 1, QImage.Format.Format_ARGB32)
    assert wide.save(str(oversized), "PNG")
    buttons = (Button("a", "", icon=str(bmp)), Button("b", "", icon=str(oversized)))
    preview = ProfilePreview(Profile("id", "CAD", (), buttons), icon_base=tmp_path)
    assert not preview.icon_warning.isHidden()
    assert "PNG" in preview.tiles[0].toolTip()
    assert "4096" in preview.tiles[1].toolTip()
    assert all(preview.tiles[i].icon().isNull() for i in range(2))
    preview.close()
    app.processEvents()


def test_preview_rejects_network_and_large_files_before_loading(tmp_path):
    app = QApplication.instance() or QApplication([])
    large = tmp_path / "large.png"
    with large.open("wb") as file:
        file.truncate(16 * 1024 * 1024 + 1)
    buttons = (Button("a", "", icon="\\\\server\\share\\icon.png"),
               Button("b", "", icon=str(large)))
    preview = ProfilePreview(Profile("id", "CAD", (), buttons), icon_base=tmp_path)
    assert "Network paths" in preview.tiles[0].toolTip()
    assert "16 MiB" in preview.tiles[1].toolTip()
    preview.close()
    app.processEvents()


def test_preview_removes_old_icon_when_page_changes(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "icon.png"
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    assert image.save(str(path), "PNG")
    buttons = (Button("first", "", icon=str(path)),) + tuple(
        Button(str(i), f"Button {i}", icon="unused.png") for i in range(PAGE_SIZE)
    )
    preview = ProfilePreview(Profile("id", "CAD", (), buttons), icon_base=tmp_path)
    assert not preview.tiles[0].icon().isNull()
    preview.next.click()
    assert preview.tiles[0].icon().isNull()
    preview.close()
    app.processEvents()


def test_preview_prefers_text_over_icon(tmp_path):
    app = QApplication.instance() or QApplication([])
    preview = ProfilePreview(Profile("id", "CAD", (), (Button("b", "Fit", icon="missing.png"),)),
                             icon_base=tmp_path)
    assert preview.tiles[0].text() == "Fit"
    assert preview.tiles[0].icon().isNull()
    assert preview.icon_warning.isHidden()
    preview.close()
    app.processEvents()


def test_preview_preserves_empty_slots_and_named_empty_pages():
    app = QApplication.instance() or QApplication([])
    slots = [None] * PAGE_SIZE
    slots[17] = "b"
    profile = Profile("id", "CAD", (), (Button("b", "Fit", icon="unused.png"),), (
        Page("Empty", (None,) * PAGE_SIZE), Page("Sketch", tuple(slots)),
    ))
    preview = ProfilePreview(profile)
    assert preview.page_count == 2 and "Empty" in preview.page_name.text()
    assert all(tile.isHidden() for tile in preview.tiles)
    preview.next.click()
    assert "Sketch" in preview.page_name.text()
    assert preview.tiles[0].isHidden()
    assert not preview.tiles[17].isHidden() and preview.tiles[17].text() == "Fit"
    preview.close()
    app.processEvents()


def test_preview_navigates_one_hundred_empty_pages():
    app = QApplication.instance() or QApplication([])
    pages = tuple(Page(f"Empty {i}", (None,) * PAGE_SIZE) for i in range(1, 101))
    preview = ProfilePreview(Profile("id", "CAD", (), pages=pages))
    for _ in range(99):
        preview.next.click()
    assert preview.page_label.text() == "Page 100 / 100"
    assert preview.page_name.text() == "Page name: Empty 100"
    assert all(tile.isHidden() for tile in preview.tiles)
    assert not preview.next.isEnabled()
    preview.close()
    app.processEvents()
