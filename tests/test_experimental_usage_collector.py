import sqlite3

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.adaptive_cache import PageRef, Usage, UsageStore
from dreampad.experimental_usage_collector import ExperimentalUsageCollector


def test_collector_writes_sequential_events_off_thread_and_flushes(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    collector = ExperimentalUsageCollector(path)
    collector.begin_session("connection", source="diagnostic")
    collector.record(PageRef("profile", "one"), 10, session_id="connection")
    collector.record(PageRef("profile", "two"), 20, session_id="connection")
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages() == {
            PageRef("profile", "one"): Usage(1, 10),
            PageRef("profile", "two"): Usage(1, 20),
        }
    finally:
        store.close()
    assert application is not None


def test_collector_reports_storage_error_on_shutdown(tmp_path):
    application = QApplication.instance() or QApplication([])
    collector = ExperimentalUsageCollector(tmp_path / "missing" / "usage.sqlite")
    errors = []
    collector.failed.connect(errors.append)
    collector.begin_session("connection", source="diagnostic")
    collector.record(PageRef("profile", "one"), 10, session_id="connection")
    collector.close()
    assert len(errors) == 1
    assert "Usage statistics unavailable:" in errors[0]
    assert application is not None


def test_collector_batches_events_without_mixing_sessions(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    original = UsageStore.record
    batches = []

    def record(store, events):
        batches.append(tuple(events))
        return original(store, events)

    monkeypatch.setattr(UsageStore, "record", record)
    collector = ExperimentalUsageCollector(path)
    collector.begin_session("first", source="diagnostic")
    collector.record(PageRef("p", "one"), 1, session_id="first")
    collector.record(PageRef("p", "two"), 2, session_id="first")
    collector.begin_session("second", source="diagnostic")
    collector.record(PageRef("p", "one"), 3, session_id="second")
    collector.close()
    assert [[event.session_id for event in batch] for batch in batches] == [
        ["first", "first"], ["second"],
    ]
    store = UsageStore(path)
    try:
        assert store.pages() == {
            PageRef("p", "one"): Usage(2, 3),
            PageRef("p", "two"): Usage(1, 2),
        }
    finally:
        store.close()
    assert application is not None


def test_collector_reports_failure_to_close_store(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    original = UsageStore.close

    def close(store):
        original(store)
        raise sqlite3.OperationalError("close failed")

    monkeypatch.setattr(UsageStore, "close", close)
    collector = ExperimentalUsageCollector(tmp_path / "usage.sqlite")
    errors = []
    collector.failed.connect(errors.append)
    collector.close()
    assert errors == ["Cannot close usage statistics: close failed"]
    assert application is not None
def test_confirmed_activations_ack_only_after_persistence_and_deduplicate(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    collector = ExperimentalUsageCollector(path)
    confirmed = []
    collector.confirmed.connect(lambda session, sequence: confirmed.append((session, sequence)))
    collector.begin_session("session", source="local")
    collector.record_confirmed(PageRef("p", "one"), 1, 1, session_id="session")
    collector.record_confirmed(PageRef("p", "one"), 2, 1, session_id="session")
    assert confirmed == []
    with pytest.raises(ValueError, match="Conflicting"):
        collector.record_confirmed(PageRef("p", "other"), 2, 1, session_id="session")
    with pytest.raises(ValueError, match="gap"):
        collector.record_confirmed(PageRef("p", "other"), 2, 3, session_id="session")
    collector._flush_records()
    collector._futures[-1][0].result(timeout=5)
    collector._collect()
    assert confirmed == [("session", 1)]
    collector.record_confirmed(PageRef("p", "one"), 3, 1, session_id="session")
    assert confirmed == [("session", 1), ("session", 1)]
    collector.close()
    assert confirmed == [("session", 1), ("session", 1)]
    store = UsageStore(path)
    try:
        assert store.pages() == {PageRef("p", "one"): Usage(1, 1)}
    finally:
        store.close()
    assert application is not None


def test_storage_failure_does_not_ack_confirmed_activation(tmp_path, monkeypatch):
    application = QApplication.instance() or QApplication([])
    collector = ExperimentalUsageCollector(tmp_path / "usage.sqlite")
    confirmed, errors = [], []
    collector.confirmed.connect(lambda session, sequence: confirmed.append((session, sequence)))
    collector.failed.connect(errors.append)

    def fail(_store, _events):
        raise sqlite3.OperationalError("disk unavailable")

    monkeypatch.setattr(UsageStore, "record", fail)
    collector.begin_session("session", source="local")
    collector.record_confirmed(PageRef("p", "one"), 1, 1, session_id="session")
    collector.close()
    assert confirmed == []
    assert any("disk unavailable" in message for message in errors)
    assert application is not None


def test_stale_diagnostic_source_cannot_pollute_local_activation_session(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    collector = ExperimentalUsageCollector(path)
    page = PageRef("p", "one")
    collector.begin_session("diagnostic", source="diagnostic")
    collector.record(page, 1, session_id="diagnostic")
    collector.begin_session("local", source="local")
    with pytest.raises(ValueError, match="session"):
        collector.record(page, 2, session_id="diagnostic")
    with pytest.raises(ValueError, match="source"):
        collector.record(page, 3, session_id="local")
    collector.record_confirmed(page, 4, 1, session_id="local")
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages() == {page: Usage(2, 4)}
    finally:
        store.close()
    assert application is not None


def test_old_session_persistence_does_not_confirm_after_session_change(tmp_path):
    application = QApplication.instance() or QApplication([])
    collector = ExperimentalUsageCollector(tmp_path / "usage.sqlite")
    confirmed = []
    collector.confirmed.connect(lambda session, sequence: confirmed.append((session, sequence)))
    collector.begin_session("old", source="local")
    collector.record_confirmed(PageRef("p", "one"), 1, 1, session_id="old")
    collector.begin_session("new", source="diagnostic")
    collector._futures[-1][0].result(timeout=5)
    collector._collect()
    assert confirmed == []
    collector.close()
    assert application is not None


def test_source_handoff_does_not_count_page_refresh_as_new_activation(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    collector = ExperimentalUsageCollector(path)
    first, second = PageRef("p", "one"), PageRef("p", "two")
    collector.begin_session("diagnostic", source="diagnostic")
    collector.record(first, 1, session_id="diagnostic")
    collector.begin_session("local", source="local", preserve_page=True)
    collector.record_confirmed(second, 2, 1, session_id="local")
    collector.begin_session("diagnostic-again", source="diagnostic", preserve_page=True)
    collector.record(second, 3, session_id="diagnostic-again")
    collector.record(first, 4, session_id="diagnostic-again")
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages() == {first: Usage(2, 4), second: Usage(1, 2)}
    finally:
        store.close()
    assert application is not None

