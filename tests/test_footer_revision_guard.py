from dataclasses import replace

import pytest

from dreampad.app import FooterNavigationConfig
from dreampad.profiles import Button
from dreampad.footer_revision_guard import FooterPressLatch, FooterRevisionGuard


def test_action_only_edit_invalidates_old_revision_until_new_commit():
    button = Button("footer", "Run", shortcut="Ctrl+A")
    config = (FooterNavigationConfig(button=button), FooterNavigationConfig())
    guard = FooterRevisionGuard(config)
    guard.connect("connection-1")
    guard.begin("a" * 32)
    assert guard.commit("connection-1", "a" * 32)
    assert guard.accepts("connection-1", "a" * 32)
    guard.update((FooterNavigationConfig(button=replace(button, shortcut="Ctrl+B")), config[1]))
    assert not guard.accepts("connection-1", "a" * 32)
    guard.begin("b" * 32)
    assert not guard.accepts("connection-1", "b" * 32)
    assert guard.commit("connection-1", "b" * 32)
    assert guard.accepts("connection-1", "b" * 32)
    assert not guard.accepts("connection-1", "a" * 32)


def test_edit_during_transfer_rejects_stale_ack_even_if_value_changes_back():
    initial = (FooterNavigationConfig(target_profile_id="p", target_page_id="one"), FooterNavigationConfig())
    guard = FooterRevisionGuard(initial)
    guard.connect("connection-1")
    guard.begin("a" * 32)
    guard.update((replace(initial[0], target_page_id="two"), initial[1]))
    guard.update(initial)
    assert not guard.commit("connection-1", "a" * 32)
    assert not guard.accepts("connection-1", "a" * 32)
    with pytest.raises(ValueError, match="already used"):
        guard.begin("a" * 32)
    guard.begin("b" * 32)
    assert not guard.commit("connection-1", "a" * 32)
    assert guard.commit("connection-1", "b" * 32)


def test_reconnect_cannot_reuse_old_revision_and_invalid_tokens_are_rejected():
    guard = FooterRevisionGuard((FooterNavigationConfig(), FooterNavigationConfig()))
    with pytest.raises(RuntimeError, match="disconnected"):
        guard.begin("a" * 32)
    guard.connect("connection-1")
    with pytest.raises(ValueError, match="revision"):
        guard.begin("invalid")
    guard.begin("a" * 32)
    assert guard.commit("connection-1", "a" * 32)
    guard.disconnect()
    guard.connect("connection-2")
    assert not guard.accepts("connection-1", "a" * 32)
    assert not guard.accepts("connection-2", "a" * 32)
    guard.begin("b" * 32)
    assert not guard.commit("connection-1", "b" * 32)
    assert guard.commit("connection-2", "b" * 32)


def test_press_latch_rejects_footer_or_page_change_before_release():
    latch = FooterPressLatch()
    latch.press("page-a", "footer-a", 0)
    assert latch.release("page-a", "footer-b", 0) is None
    latch.press("page-a", "footer-a", 0)
    assert latch.release("page-b", "footer-a", 0) is None
    latch.press("page-a", "footer-a", 0)
    assert latch.release("page-a", "footer-a", 1) is None
    assert latch.release("page-a", "footer-a", 0) is None


def test_press_latch_cannot_resurrect_press_after_disconnect_or_commit():
    latch = FooterPressLatch()
    latch.press("page-a", "footer-a", 1)
    latch.cancel()
    assert latch.release("page-a", "footer-a", 1) is None
    latch.press("page-a", "footer-a", 1)
    assert latch.release("page-a", "footer-a", 1) == ("page-a", "footer-a", 1)
    assert latch.release("page-a", "footer-a", 1) is None
