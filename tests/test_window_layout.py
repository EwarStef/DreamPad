import json

import pytest

from dreampad.window_layout import WindowsDesktop, Window, delete_layout, load_layout, restore_layout, save_layout


def window(title="Editor", x=10):
    return Window("C:\\Program Files\\Editor.exe", "EditorClass", title, x, 20, 800, 600, False)


def test_activate_restores_minimized_window_and_reports_foreground_denial():
    class User:
        def __init__(self):
            self.calls = []
            self.minimized = True
            self.allowed = True

        def IsIconic(self, handle):
            return self.minimized

        def ShowWindow(self, handle, mode):
            self.calls.append(("show", handle, mode))

        def SetForegroundWindow(self, handle):
            self.calls.append(("focus", handle))
            return self.allowed

    desktop = WindowsDesktop.__new__(WindowsDesktop)
    desktop.user = User()
    desktop.activate(10)
    assert desktop.user.calls == [("show", 10, 9), ("focus", 10)]
    desktop.user.calls.clear()
    desktop.user.minimized = False
    desktop.user.allowed = False
    with pytest.raises(OSError, match="refused"):
        desktop.activate(10)
    assert desktop.user.calls == [("focus", 10)]


def test_layouts_are_isolated_by_profile_and_button_and_survive_reload(tmp_path):
    path = tmp_path / "layouts.json"
    save_layout(path, "profile-a", "one", [window()])
    save_layout(path, "profile-a", "two", [window("CAD", -500)])
    save_layout(path, "profile-b", "one", [window("Other")])
    assert load_layout(path, "profile-a", "one") == [window()]
    delete_layout(path, "profile-a", "one")
    assert load_layout(path, "profile-a", "one") is None
    assert load_layout(path, "profile-a", "two") == [window("CAD", -500)]
    assert load_layout(path, "profile-b", "one") == [window("Other")]
    with pytest.raises(ValueError, match="no saved layout"):
        delete_layout(path, "profile-a", "one")


def test_bad_layout_file_is_reported_without_replacement(tmp_path):
    path = tmp_path / "layouts.json"
    path.write_text(json.dumps({"version": 1, "layouts": {"p": {"b": [{"title": "wrong"}]}}}))
    with pytest.raises(ValueError, match="Invalid saved window"):
        load_layout(path, "p", "b")
    with pytest.raises(ValueError, match="No eligible"):
        save_layout(path, "p", "other", [])
    assert "wrong" in path.read_text()


def test_restore_never_guesses_ambiguous_or_missing_window():
    class Desktop:
        def __init__(self):
            self.restored = []

        def enumerate(self, include_minimized=False):
            assert include_minimized
            return [(1, window()), (2, window("Duplicate")), (3, window("Duplicate"))], []

        def restore(self, handle, value):
            self.restored.append((handle, value))

    desktop = Desktop()
    restored, errors = restore_layout(desktop, [window(), window("Duplicate"), window("Missing")])
    assert restored == 1 and desktop.restored == [(1, window())]
    assert len(errors) == 2 and "ambiguous" in errors[0] and "Missing" in errors[1]


def test_restore_reports_failed_window_without_stopping_others():
    class Desktop:
        def enumerate(self, include_minimized=False):
            return [(1, window()), (2, window("Other"))], []

        def restore(self, handle, value):
            if handle == 1:
                raise OSError("permission denied")

    restored, errors = restore_layout(Desktop(), [window(), window("Other")])
    assert restored == 1 and len(errors) == 1 and "permission denied" in errors[0]


def test_restore_matches_changed_title_only_if_executable_and_class_are_unique():
    class Desktop:
        def __init__(self, entries):
            self.entries = entries
            self.restored = []

        def enumerate(self, include_minimized=False):
            return self.entries, []

        def restore(self, handle, value):
            self.restored.append((handle, value))

    original = window("Document A")
    desktop = Desktop([(1, window("Document B"))])
    assert restore_layout(desktop, [original]) == (1, [])
    assert desktop.restored == [(1, original)]
    ambiguous = Desktop([(1, window("Document B")), (2, window("Document C"))])
    restored, errors = restore_layout(ambiguous, [original])
    assert restored == 0 and not ambiguous.restored and "ambiguous" in errors[0]


def test_restore_reserves_exact_title_matches_before_title_change_fallback():
    class Desktop:
        restored = []

        def enumerate(self, include_minimized=False):
            return [(1, window("Unchanged")), (2, window("New title"))], []

        def restore(self, handle, value):
            self.restored.append((handle, value.title))

    desktop = Desktop()
    assert restore_layout(desktop, [window("Old title"), window("Unchanged")]) == (2, [])
    assert desktop.restored == [(2, "Old title"), (1, "Unchanged")]


def test_restore_does_not_guess_when_multiple_saved_titles_disappear():
    class Desktop:
        restored = []

        def enumerate(self, include_minimized=False):
            return [(1, window("New title"))], []

        def restore(self, handle, value):
            self.restored.append((handle, value))

    desktop = Desktop()
    restored, errors = restore_layout(desktop, [window("First"), window("Second")])
    assert restored == 0 and not desktop.restored and len(errors) == 2
