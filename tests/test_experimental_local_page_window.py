from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.app import MainWindow, display_page_key
from dreampad.profiles import PAGE_SIZE, Page


@pytest.fixture
def local_window(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    profile = replace(
        window.profiles[1],
        pages=(Page("First", (None,) * PAGE_SIZE, id="first"),
               Page("Second", (None,) * PAGE_SIZE, id="second")),
        selected_page_index=0,
    )
    window.profiles[1] = profile
    window.select_profile(1)
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 2)
    yield window, profile
    window._quit_requested = True
    window.close()
    app.processEvents()


def test_local_page_updates_display_without_sending_again(local_window, monkeypatch):
    window, profile = local_window
    monkeypatch.setattr(window, "send_profile_page", lambda *_args: pytest.fail("unexpected page transfer"))
    window.apply_local_page(profile.id, "second", 1, "b" * 32)
    assert window.profiles[1].selected_page_index == 1
    assert window._displayed_page == ("b" * 32, display_page_key(window.profiles[1], 1), 2)
    assert window.page_selector.currentIndex() == 1
    assert window.path.is_file()


def test_local_page_rejects_stale_profile_and_page(local_window):
    window, profile = local_window
    with pytest.raises(ValueError):
        window.apply_local_page(profile.id, "wrong", 1, "b" * 32)
    window.profiles[1] = replace(profile, pages=(replace(profile.pages[0], name="Changed"), profile.pages[1]))
    with pytest.raises(ValueError):
        window.apply_local_page(profile.id, "second", 1, "b" * 32)
    assert window._displayed_page[0] == "a" * 32


def test_local_page_does_not_accept_failed_selection_save(local_window, monkeypatch):
    window, profile = local_window

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save", fail_save)
    with pytest.raises(ValueError, match="disk full"):
        window.apply_local_page(profile.id, "second", 1, "b" * 32)
    assert window.profiles[1].selected_page_index == 0
    assert window._displayed_page[0] == "a" * 32
