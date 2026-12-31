import os
import struct
import subprocess
from dataclasses import replace
from hashlib import sha256

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from dreampad.profiles import Button, Page
from dreampad.adaptive_cache import PageRef
from dreampad.experimental_prepared_page import PreparedPage, prepare_page
from dreampad.experimental_pending_snapshot import encode_pending
from dreampad.experimental_snapshot_bundle import SnapshotBundle, build_snapshot, prepare_snapshot
from dreampad.experimental_snapshot_manifest import ManifestPage, encode_manifest
from dreampad.experimental_snapshot_objects import restore_page, snapshot_page
from dreampad.experimental_snapshot_sync import SnapshotCancelled, SnapshotSyncError, synchronize
from dreampad.prefetch_scheduler import PrefetchTarget


@pytest.fixture
def snapshot(tmp_path):
    application = QApplication.instance() or QApplication([])
    image = QImage(10, 10, QImage.Format.Format_RGB32)
    image.fill(0xFF40A7E9)
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = (Button("one", "", icon="icon.png"), Button("two", "", icon="icon.png"))
    page = Page("Page", ("one", "two") + (None,) * 18, id="page")
    prepared = prepare_page(
        page, 0, 1, buttons, icon_base=tmp_path, fast_icons=True, cache_icons=True,
        fast_reference=True, clock_supported=True, home=False, icon_background=None,
    )
    yield prepared, snapshot_page(prepared)
    application.processEvents()


def test_snapshot_deduplicates_icons_and_reconstructs_exact_frames(snapshot):
    prepared, stored = snapshot
    assert len(stored.icons) == 1
    assert len(stored.descriptor) < 1024
    restored = restore_page(stored.key, stored.descriptor, stored.icons)
    assert restored.bind("a" * 32, "b" * 32) == prepared.bind("a" * 32, "b" * 32)


def test_snapshot_bundle_deduplicates_pages_across_profiles(snapshot):
    prepared, stored = snapshot
    bundle = build_snapshot("a" * 32, [
        (PageRef("first", "page"), prepared), (PageRef("second", "page"), prepared),
    ])
    assert bundle.pages == ((stored.key, stored.descriptor),)
    assert bundle.icons == tuple(stored.icons.items())
    with pytest.raises(ValueError, match="does not match"):
        build_snapshot("a" * 32, [(PageRef("first", "wrong-page"), prepared)])


def test_snapshot_prepares_page_inputs_before_publication(snapshot):
    prepared, stored = snapshot
    encoding = prepared.encoding
    target = PrefetchTarget(encoding.page, encoding.index, encoding.count, encoding.buttons, encoding.home)
    bundle = prepare_snapshot("a" * 32, [(PageRef("profile", "page"), target)],
                              icon_base=encoding.icon_base, clock_supported=True, icon_background=None)
    assert bundle == build_snapshot("a" * 32, [(PageRef("profile", "page"), prepared)])
    assert bundle.pages == ((stored.key, stored.descriptor),)


def test_snapshot_memory_budget_counts_deduplicated_data(snapshot):
    prepared, stored = snapshot
    pages = [(PageRef("first", "page"), prepared), (PageRef("second", "page"), prepared)]
    bundle = build_snapshot("a" * 32, pages)
    size = len(bundle.manifest) + len(stored.descriptor) + sum(map(len, stored.icons.values()))
    assert build_snapshot("a" * 32, pages, max_bytes=size) == bundle
    with pytest.raises(ValueError, match="memory budget"):
        build_snapshot("a" * 32, pages, max_bytes=size - 1)


def test_snapshot_rejects_missing_or_corrupted_icon(snapshot):
    _, stored = snapshot
    digest, pixels = next(iter(stored.icons.items()))
    with pytest.raises(ValueError, match="Missing snapshot icon"):
        restore_page(stored.key, stored.descriptor, {})
    damaged = bytes([pixels[0] ^ 1]) + pixels[1:]
    with pytest.raises(ValueError, match="does not match"):
        restore_page(stored.key, stored.descriptor, {digest: damaged})


def test_snapshot_rejects_truncation_trailing_data_and_wrong_key(snapshot):
    _, stored = snapshot
    with pytest.raises(ValueError, match="Truncated"):
        restore_page(stored.key, stored.descriptor[:-1], stored.icons)
    with pytest.raises(ValueError, match="trailing"):
        restore_page(stored.key, stored.descriptor + b"x", stored.icons)
    with pytest.raises(ValueError, match="cache key"):
        restore_page("f" * 64, stored.descriptor, stored.icons)


def test_snapshot_rejects_unverified_prepared_frame(snapshot):
    prepared, _ = snapshot
    altered = (prepared.frames[0].replace(b"50616765", b"50616766"), *prepared.frames[1:])
    with pytest.raises(ValueError, match="cache key"):
        snapshot_page(PreparedPage(prepared.key, altered, prepared.encoding))


def native_validate(stored, *, descriptor=None, icons=None, key=None, manifest=b"", directory=None, recover=False,
                    sync=False, index=False):
    executable = os.environ.get("DREAMPAD_PAGE_OBJECT_EXE")
    if not executable:
        pytest.skip("Native page-object validator executable was not supplied")
    descriptor = stored.descriptor if descriptor is None else descriptor
    icons = stored.icons if icons is None else icons
    key = stored.key if key is None else key
    data = bytes.fromhex(key) + struct.pack("<I", len(descriptor)) + descriptor + struct.pack("<I", len(icons))
    for digest, pixels in icons.items():
        data += bytes.fromhex(digest) + struct.pack("<I", len(pixels)) + pixels
    data += struct.pack("<I", len(manifest)) + manifest
    arguments = [executable] + ([str(directory)] if directory is not None else [])
    if recover:
        arguments.append("recover")
    if sync:
        arguments.append("sync")
    if index:
        arguments.append("index")
    return subprocess.run(arguments, input=data, capture_output=True, check=True).stdout


def test_native_loader_verifies_page_icon_and_manifest_dependencies(snapshot):
    _, stored = snapshot
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    assert native_validate(stored) == b"V"
    assert native_validate(stored, manifest=manifest) == b"V"
    assert native_validate(stored, icons={}) == b"I"
    digest, pixels = next(iter(stored.icons.items()))
    assert native_validate(stored, icons={digest: pixels[:-1]}) == b"I"
    damaged = bytes([pixels[0] ^ 1]) + pixels[1:]
    assert native_validate(stored, icons={digest: damaged}, manifest=manifest) == b"I"
    wrong_digest = "e" * 64 if digest != "e" * 64 else "f" * 64
    wrong_reference = stored.descriptor.replace(digest.encode(), wrong_digest.encode())
    assert native_validate(stored, descriptor=wrong_reference, icons={wrong_digest: pixels},
                           manifest=manifest) == b"I"
    assert native_validate(stored, descriptor=stored.descriptor[:-1]) == b"I"
    assert native_validate(stored, key="f" * 64) == b"I"


def test_native_manifest_rejects_page_index_inconsistent_with_descriptor(snapshot):
    _, stored = snapshot
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "one"), 0, 2, stored.key),
        ManifestPage(PageRef("profile", "two"), 1, 2, stored.key),
    ])
    assert native_validate(stored, manifest=manifest) == b"I"


def test_snapshot_objects_are_validated_deduplicated_and_reopened_from_disk(snapshot, tmp_path):
    _, stored = snapshot
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    assert native_validate(stored, manifest=manifest, directory=tmp_path) == b"V"
    assert {path.name for path in tmp_path.iterdir()} == {
        "icon.png", "revision0", f"i{next(iter(stored.icons))}", f"p{stored.key}",
    }


def test_native_index_lookup_uses_canonical_profile_order(snapshot, tmp_path):
    _, stored = snapshot
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("ż", "page-z"), 0, 1, stored.key),
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    assert native_validate(stored, manifest=manifest, directory=tmp_path, index=True) == b"V"


def test_conflicting_existing_object_is_not_overwritten(snapshot, tmp_path):
    _, stored = snapshot
    digest = next(iter(stored.icons))
    conflict = tmp_path / f"i{digest}"
    conflict.write_bytes(b"existing data")
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    with pytest.raises(subprocess.CalledProcessError):
        native_validate(stored, manifest=manifest, directory=tmp_path)
    assert conflict.read_bytes() == b"existing data"


def test_interrupted_staging_file_is_not_overwritten(snapshot, tmp_path):
    _, stored = snapshot
    digest = next(iter(stored.icons))
    stage = tmp_path / f".stage-{'1' * 32}-i{digest}"
    stage.write_bytes(b"partial data")
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    with pytest.raises(subprocess.CalledProcessError):
        native_validate(stored, manifest=manifest, directory=tmp_path)
    assert stage.read_bytes() == b"partial data"
    assert native_validate(stored, manifest=manifest, directory=tmp_path, recover=True) == b"V"
    assert not stage.exists()


def test_snapshot_sync_validates_sessions_chunks_dependencies_and_retries(snapshot, tmp_path):
    _, stored = snapshot
    manifest = encode_manifest("a" * 32, [
        ManifestPage(PageRef("profile", "page"), 0, 1, stored.key),
    ])
    assert native_validate(stored, manifest=manifest, directory=tmp_path, sync=True) == b"S"


def test_snapshot_wire_host_and_device_synchronize_and_retry(snapshot, tmp_path):
    executable = os.environ.get("DREAMPAD_SNAPSHOT_WIRE_EXE")
    if not executable:
        pytest.skip("native snapshot wire test executable not supplied")
    prepared, _ = snapshot
    bundle = build_snapshot("a" * 32, [(PageRef("profile", "page"), prepared)])
    frames = []
    with subprocess.Popen([executable, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def exchange(frame):
            frames.append(frame)
            process.stdin.write(frame)
            process.stdin.flush()
            return process.stdout.readline()

        calls = 0

        def cancelled():
            nonlocal calls
            calls += 1
            return calls == 2

        with pytest.raises(SnapshotCancelled):
            synchronize(bundle, "a" * 32, exchange, cancelled)
        assert any(b" SNAP_ABORT " in frame for frame in frames)
        frames.clear()
        assert synchronize(bundle, "a" * 32, exchange) == 1
        assert any(b" SNAP_DATA " in frame for frame in frames)
        frames.clear()
        assert synchronize(bundle, "a" * 32, exchange) == 1
        assert sum(b" SNAP_BEGIN " in frame for frame in frames) == 1
        assert sum(b" SNAP_QUERY " in frame for frame in frames) == 2
        assert all(len(frame) <= 512 for frame in frames)
        encoding = prepared.encoding
        changed = prepare_page(
            replace(encoding.page, name="Changed"), encoding.index, encoding.count, encoding.buttons,
            icon_base=encoding.icon_base, fast_icons=True, cache_icons=True, fast_reference=True,
            clock_supported=encoding.clock_supported, home=encoding.home, icon_background=encoding.icon_background,
        )
        conflicting = build_snapshot("a" * 32, [(PageRef("profile", "page"), changed)])
        with pytest.raises(SnapshotSyncError, match="INVALID"):
            synchronize(conflicting, "a" * 32, exchange)
        assert synchronize(bundle, "a" * 32, exchange) == 1
        newer = build_snapshot("b" * 32, [(PageRef("profile", "page"), changed)])
        assert synchronize(newer, "a" * 32, exchange) == 2
        with pytest.raises(SnapshotSyncError, match="SESSION_ERROR"):
            synchronize(bundle, "b" * 32, exchange)
        process.stdin.close()
        assert process.wait(timeout=10) == 0


def test_snapshot_sync_rejects_stale_response(snapshot):
    prepared, _ = snapshot
    bundle = build_snapshot("a" * 32, [(PageRef("profile", "page"), prepared)])
    with pytest.raises(SnapshotSyncError, match="stale"):
        synchronize(bundle, "a" * 32, lambda _: b"DREAMPAD/1 SNAP_RESULT stale stale READY 0 0\n")


@pytest.mark.parametrize("resume", [False, True])
def test_durable_snapshot_sync_recovers_pending_and_rejects_unplanned_data(snapshot, tmp_path, resume):
    executable = os.environ.get("DREAMPAD_SNAPSHOT_WIRE_EXE")
    if not executable:
        pytest.skip("native snapshot executable not supplied")
    prepared, _ = snapshot
    bundles = [build_snapshot(revision * 32, [(PageRef("profile", "page"), prepared)])
               for revision in ("a", "b", "c")]
    nonce, transaction = "a" * 32, "d" * 32

    def open_session():
        return subprocess.Popen([executable, str(tmp_path), "--journal"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def exchange(process, frame):
        process.stdin.write(frame)
        process.stdin.flush()
        return process.stdout.readline()

    def command(process, name, *fields):
        frame = " ".join(("DREAMPAD/1", name, nonce, transaction, *fields)).encode() + b"\n"
        return exchange(process, frame).split()

    def close(process):
        process.stdin.close()
        assert process.wait(timeout=10) == 0

    process = open_session()
    try:
        assert command(process, "SNAP_QUERY", "I", "0" * 64)[4] == b"INVALID"
        plan = encode_pending(bundles[0])
        assert command(process, "SNAP_BEGIN", "J", "0" * 64, str(len(plan)))[4] == b"READY"
        assert command(process, "SNAP_DATA", "0", plan.hex())[4] == b"READY"
        assert command(process, "SNAP_FINISH")[4] == b"INVALID"
        assert command(process, "SNAP_PENDING")[4] == b"CLEAR"
        assert synchronize(bundles[0], nonce, lambda frame: exchange(process, frame), durable=True) == 1
        cancelled = False
        active_kind = ""

        def interrupt_after_plan(frame):
            nonlocal cancelled, active_kind
            fields = frame.split()
            if fields[1] == b"SNAP_BEGIN":
                active_kind = fields[4].decode()
            result = exchange(process, frame)
            if fields[1] == b"SNAP_FINISH" and active_kind == "J":
                cancelled = True
            return result

        with pytest.raises(SnapshotCancelled):
            synchronize(bundles[1], nonce, interrupt_after_plan, lambda: cancelled, durable=True)
    finally:
        close(process)

    process = open_session()
    try:
        assert command(process, "SNAP_PENDING")[4:] == [b"PENDING", b"0", b"0", b"b" * 32]
        assert command(process, "SNAP_QUERY", "I", "0" * 64)[4] == b"INVALID"
        assert command(process, "SNAP_DROP", "c" * 32)[4] == b"INVALID"
        gc_executable = os.environ.get("DREAMPAD_SNAPSHOT_GC_EXE")
        if gc_executable:
            result = subprocess.run([gc_executable, str(tmp_path), "128", "16384"],
                                    capture_output=True, check=True, timeout=30).stdout.split()
            assert result[0] != b"0" and result[1] == b"0"
        wrong_manifest = bundles[2].manifest
        assert command(process, "SNAP_BEGIN", "M", sha256(wrong_manifest).hexdigest(),
                       str(len(wrong_manifest)))[4] == b"READY"
        for offset in range(0, len(wrong_manifest), 160):
            assert command(process, "SNAP_DATA", str(offset), wrong_manifest[offset:offset + 160].hex())[4] == b"READY"
        assert command(process, "SNAP_FINISH")[4] == b"INVALID"
        commands = []

        def capture(frame):
            commands.append(frame.split()[1])
            return exchange(process, frame)

        assert synchronize(bundles[1 if resume else 2], nonce, capture, durable=True) == 2
        assert (b"SNAP_DROP" in commands) is not resume
        assert command(process, "SNAP_PENDING")[4] == b"CLEAR"
    finally:
        close(process)

    process = open_session()
    try:
        assert command(process, "SNAP_PENDING")[4] == b"CLEAR"
    finally:
        close(process)


@pytest.mark.parametrize("omitted", ["icon", "page"])
def test_durable_manifest_rejects_existing_objects_not_in_plan(snapshot, tmp_path, omitted):
    executable = os.environ.get("DREAMPAD_SNAPSHOT_WIRE_EXE")
    if not executable:
        pytest.skip("native snapshot executable not supplied")
    prepared, _ = snapshot
    first = build_snapshot("a" * 32, [(PageRef("profile", "page"), prepared)])
    second = build_snapshot("b" * 32, [(PageRef("profile", "page"), prepared)])
    partial = SnapshotBundle(second.manifest, () if omitted == "icon" else second.icons,
                             () if omitted == "page" else second.pages)
    nonce, transaction = "a" * 32, "d" * 32
    with subprocess.Popen([executable, str(tmp_path), "--journal"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE) as process:
        def exchange(frame):
            process.stdin.write(frame)
            process.stdin.flush()
            return process.stdout.readline()

        def command(name, *fields):
            frame = " ".join(("DREAMPAD/1", name, nonce, transaction, *fields)).encode() + b"\n"
            return exchange(frame).split()[4]

        def upload(kind, data):
            assert command("SNAP_BEGIN", kind, sha256(data).hexdigest(), str(len(data))) == b"READY"
            for offset in range(0, len(data), 160):
                assert command("SNAP_DATA", str(offset), data[offset:offset + 160].hex()) == b"READY"
            return command("SNAP_FINISH")

        assert synchronize(first, nonce, exchange, durable=True) == 1
        assert upload("J", encode_pending(partial)) == b"STORED"
        assert upload("M", second.manifest) == b"INVALID"
        assert command("SNAP_DROP", "b" * 32) == b"READY"
        assert synchronize(second, nonce, exchange, durable=True) == 2
        process.stdin.close()
        assert process.wait(timeout=10) == 0


@pytest.mark.parametrize(
    "damage", ["none", "corrupt", "corrupt-pending", "missing-pending", "insufficient-capacity"]
)
def test_garbage_collection_protects_both_revisions_and_fails_closed(snapshot, tmp_path, damage):
    executable = os.environ.get("DREAMPAD_SNAPSHOT_WIRE_EXE")
    gc_executable = os.environ.get("DREAMPAD_SNAPSHOT_GC_EXE")
    journal_executable = os.environ.get("DREAMPAD_PENDING_JOURNAL_EXE")
    if not executable or not gc_executable or not journal_executable:
        pytest.skip("native snapshot, pending journal and garbage collection executables not supplied")
    prepared, _ = snapshot
    first = build_snapshot("a" * 32, [(PageRef("profile", "page"), prepared)])
    encoding = prepared.encoding
    image = QImage(10, 10, QImage.Format.Format_RGB32)
    image.fill(0xFFEE5500)
    assert image.save(str(encoding.icon_base / "new.png"), "PNG")
    changed_buttons = tuple(replace(button, icon="new.png") for button in encoding.buttons)
    changed = prepare_page(replace(encoding.page, name="Changed"), encoding.index, encoding.count, changed_buttons,
                           icon_base=encoding.icon_base, fast_icons=True, cache_icons=True, fast_reference=True,
                           clock_supported=True, home=encoding.home, icon_background=None)
    second = build_snapshot("b" * 32, [(PageRef("profile", "page"), changed)])
    with subprocess.Popen([executable, str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        def exchange(frame):
            process.stdin.write(frame)
            process.stdin.flush()
            return process.stdout.readline()
        assert synchronize(first, "a" * 32, exchange) == 1
        assert synchronize(second, "a" * 32, exchange) == 2
        process.stdin.close()
        assert process.wait(timeout=10) == 0
    orphan_names = ["i" + "f" * 64, "p" + "e" * 64]
    for name in orphan_names:
        (tmp_path / name).write_bytes(b"orphan")
    pending = SnapshotBundle(encode_manifest("c" * 32, []), (("f" * 64, b""),), (("e" * 64, b""),))
    started = subprocess.run([journal_executable, str(tmp_path), "begin"], input=encode_pending(pending),
                             capture_output=True, check=True, timeout=10)
    assert started.stdout.split() == [b"0", b"1"]
    if damage == "none":
        pinned = subprocess.run([gc_executable, str(tmp_path), "128", "16384"],
                                capture_output=True, check=True, timeout=30).stdout.split()
        assert pinned[0] != b"0" and pinned[1] == b"0"
        assert all((tmp_path / name).exists() for name in orphan_names)
    released = subprocess.run([journal_executable, str(tmp_path), "release"], input=bytes.fromhex("c" * 32),
                              capture_output=True, check=True, timeout=10)
    assert released.stdout.split() == [b"0", b"2"]
    stage = tmp_path / (".stage-" + "1" * 32 + "-i" + "d" * 64)
    stage.write_bytes(b"stage")
    if damage == "corrupt":
        (tmp_path / "revision0").write_bytes(b"corrupt")
    if damage == "corrupt-pending":
        (tmp_path / "pending0").write_bytes(b"corrupt")
    if damage == "missing-pending":
        (tmp_path / "pending0").unlink()
        (tmp_path / "pending1").unlink()
    result = subprocess.run([gc_executable, str(tmp_path), "1",
                             "1" if damage == "insufficient-capacity" else "16384"],
                            capture_output=True, check=True, timeout=30).stdout.split()
    if damage != "none":
        assert result[0] != b"0" and result[1] == b"0"
        assert all((tmp_path / name).exists() for name in orphan_names)
    else:
        assert result == [b"0", b"1"]
        second_pass = subprocess.run([gc_executable, str(tmp_path), "128", "16384"],
                                     capture_output=True, check=True, timeout=30).stdout.split()
        assert second_pass == [b"0", b"1"]
        assert not any((tmp_path / name).exists() for name in orphan_names)
    assert stage.exists()
    for bundle in (first, second):
        assert all((tmp_path / ("i" + key)).exists() for key, _ in bundle.icons)
        assert all((tmp_path / ("p" + key)).exists() for key, _ in bundle.pages)


def test_garbage_collection_without_revision_never_deletes_objects(tmp_path):
    executable = os.environ.get("DREAMPAD_SNAPSHOT_GC_EXE")
    if not executable:
        pytest.skip("native garbage collection executable not supplied")
    orphan = tmp_path / ("i" + "f" * 64)
    orphan.write_bytes(b"keep")
    result = subprocess.run([executable, str(tmp_path), "128", "16384"],
                            capture_output=True, check=True, timeout=30).stdout.split()
    assert result[0] != b"0" and result[1] == b"0"
    assert orphan.read_bytes() == b"keep"
