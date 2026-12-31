import importlib.util
from pathlib import Path

import pytest

from dreampad import localization


@pytest.fixture(autouse=True)
def english_test_system_language(monkeypatch):
    monkeypatch.setattr(localization, "system_language", lambda: "en")


@pytest.fixture
def connected_page_edits(monkeypatch):
    from dreampad.app import MainWindow

    monkeypatch.setattr(MainWindow, "page_edit_connected", lambda _window: True)


@pytest.fixture
def counter_action_package():
    path = Path(__file__).parent.parent / "marketplace" / "build_counter_action_package.py"
    spec = importlib.util.spec_from_file_location("build_counter_action_package", path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder.build_counter_action_package()
