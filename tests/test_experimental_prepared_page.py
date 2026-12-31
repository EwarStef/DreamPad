import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from dreampad.device_probe import encode_page_frames, page_cache_key
from dreampad.profiles import Button, Page
from dreampad.experimental_prepared_page import PreparedPage, prepare_page


def test_prepared_frames_rebind_exactly_and_preserve_binary_icons(tmp_path):
    application = QApplication.instance() or QApplication([])
    image = QImage(10, 10, QImage.Format.Format_RGB32)
    image.fill(0xFF40A7E9)
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = (Button("icon", "", icon="icon.png"), Button("text", "Hello"))
    page = Page("Page", ("icon", "text") + (None,) * 18, id="page-id")
    options = dict(
        icon_base=tmp_path, fast_icons=True, cache_icons=True, fast_reference=True,
        clock_supported=True, home=False, icon_background=None,
    )
    prepared = prepare_page(page, 0, 1, buttons, **options)
    nonce, transfer = "a" * 32, "b" * 32
    bound = prepared.bind(nonce, transfer)
    direct = encode_page_frames(nonce, transfer, 0, 1, page, buttons, **options)
    assert bound == direct
    assert prepared.key == page_cache_key(direct)
    assert any(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in bound)
    assert prepared.bind("c" * 32, "d" * 32) != bound
    assert application is not None


def test_prepared_frames_reject_invalid_tokens_and_corruption(tmp_path):
    page = Page("Page", (None,) * 20, id="page-id")
    prepared = prepare_page(
        page, 0, 1, (), icon_base=tmp_path, fast_icons=True, cache_icons=True,
        fast_reference=True, clock_supported=True, home=False, icon_background=None,
    )
    with pytest.raises(ValueError, match="token"):
        prepared.bind("bad", "b" * 32)
    corrupted = PreparedPage(prepared.key, (prepared.frames[0].replace(b"50616765", b"50616766"), *prepared.frames[1:]))
    with pytest.raises(ValueError, match="cache key"):
        corrupted.bind("a" * 32, "b" * 32)
