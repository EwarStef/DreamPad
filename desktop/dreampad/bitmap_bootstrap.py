"""Prepare and restore the two immutable DreamPad bitmap slots."""

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, Signal

from .app import FooterNavigationConfig
from .bitmap_boot_probe import BitmapBootProbe
from .profiles import Button, Profile, is_home_page, validate_button

if TYPE_CHECKING:
    from .app import MainWindow


_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_KEY = re.compile(r"[0-9a-f]{64}\Z")
BitmapVisible = tuple[int, str, int, int] | None
BitmapSlots = tuple[str, str, str, str]
BitmapState = tuple[str, BitmapSlots, bool] | tuple[str, BitmapSlots, bool, BitmapVisible]


@dataclass(frozen=True)
class BitmapSnapshot:
    profile_id: str
    page_id: str
    key: str
    signature: str
    footer_revision: str
    footer: tuple[FooterNavigationConfig, FooterNavigationConfig]


def _digest(value: object) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def bitmap_identity(profile: Profile, index: int) -> tuple[str, str]:
    page = profile.pages[index]
    buttons = {button.id: button for button in profile.buttons}
    contents = [asdict(buttons[identifier]) for identifier in page.slots if identifier is not None]
    return _digest([profile.id, page.id]), _digest([asdict(page), contents])


def bitmap_targets(profiles: list[Profile]) -> tuple[tuple[Profile, int], tuple[Profile, int]]:
    homes = [profile for profile in profiles if profile.name.strip().casefold() == "home"]
    if len(homes) != 1 or not homes[0].enabled:
        raise ValueError("Bitmap initialization requires exactly one enabled Home profile.")
    profile = homes[0]
    result = []
    for name in ("cache 1", "cache 2"):
        indices = [index for index, page in enumerate(profile.pages) if page.name.strip().casefold() == name]
        if len(indices) != 1:
            raise ValueError("Home must contain exactly one Cache 1 and one Cache 2 page.")
        index = indices[0]
        if is_home_page(profile, index) or profile.pages[index].kind != "buttons":
            raise ValueError("Cache 1 and Cache 2 must be ordinary button pages.")
        result.append((profile, index))
    return result[0], result[1]


def _decode_snapshot(value: object) -> BitmapSnapshot | None:
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {
            "profile_id", "page_id", "key", "signature", "footer_revision", "footer",
    } or not all(isinstance(value[field], str) and value[field] for field in (
        "profile_id", "page_id", "key", "signature", "footer_revision",
    )) or not _KEY.fullmatch(value["key"]) or not _KEY.fullmatch(value["signature"])
            or not _TOKEN.fullmatch(value["footer_revision"])
            or not isinstance(value["footer"], (list, tuple)) or len(value["footer"]) != 2):
        raise ValueError("Invalid cached bitmap snapshot.")
    footer = []
    for item in value["footer"]:
        if (not isinstance(item, dict)
                or set(item) != {"target_profile_id", "target_page_id", "icon", "button"}
                or not all(isinstance(item[field], str) for field in ("target_profile_id", "target_page_id", "icon"))
                or bool(item["target_profile_id"]) != bool(item["target_page_id"])):
            raise ValueError("Invalid cached footer configuration.")
        button = item["button"]
        if button is not None:
            if (not isinstance(button, dict) or set(button) != set(Button.__dataclass_fields__)
                    or not all(isinstance(part, str) for part in button.values())
                    or item["target_profile_id"] or item["target_page_id"]):
                raise ValueError("Invalid cached footer action.")
            button = Button(**button)
            validate_button(button)
        footer.append(FooterNavigationConfig(item["target_profile_id"], item["target_page_id"], item["icon"], button))
    return BitmapSnapshot(value["profile_id"], value["page_id"], value["key"], value["signature"],
                          value["footer_revision"], (footer[0], footer[1]))


def load_bitmap_state(path: Path, boot_id: str) -> list[BitmapSnapshot | None]:
    if not path.exists():
        return [None, None]
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Cannot read saved bitmap state.") from exc
    if (not isinstance(value, dict) or set(value) != {"version", "boot_id", "slots"}
            or value["version"] != 1 or not isinstance(value["boot_id"], str)
            or not _TOKEN.fullmatch(value["boot_id"])
            or not isinstance(value["slots"], list) or len(value["slots"]) != 2):
        raise ValueError("Invalid saved bitmap state.")
    slots = [_decode_snapshot(item) for item in value["slots"]]
    return slots if value["boot_id"] == boot_id else [None, None]


def save_bitmap_state(path: Path, boot_id: str, slots: list[BitmapSnapshot | None]) -> None:
    if not _TOKEN.fullmatch(boot_id) or len(slots) != 2:
        raise ValueError("Invalid bitmap state identity.")
    value = {"version": 1, "boot_id": boot_id,
             "slots": [asdict(slot) if slot is not None else None for slot in slots]}
    _decode_snapshot(value["slots"][0])
    _decode_snapshot(value["slots"][1])
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump(value, file, ensure_ascii=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class BitmapBootstrap(QObject):
    readiness_changed = Signal()

    def __init__(self, window: "MainWindow", probe: BitmapBootProbe) -> None:
        super().__init__(window)
        self.window = window
        self.probe = probe
        self.path = window.path.with_name("bitmap_boot_state.json")
        self.boot_id: str | None = None
        self.slots: list[BitmapSnapshot | None] = [None, None]
        self.device_slots: tuple[str, str, str, str] | None = None
        self.pending_slot: int | None = None
        self.last_error = ""
        self.retry_after = 0.0
        self.visible: BitmapVisible = None
        self.local_map_ack: tuple[int, int, int] | None = None
        self.local_map_pending: tuple[int, int, int] | None = None
        self.local_map_sent_at = 0.0
        self.local_ack: tuple[str, str] | None = None
        self.local_ack_sent_at = 0.0
        self.resync_slot: int | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.advance)
        self.timer.start()
        probe.bitmap_state_received.connect(self.on_state)
        probe.bitmap_local_map_received.connect(self.on_local_map)
        probe.bitmap_begin_received.connect(self.on_begin)
        probe.bitmap_error.connect(self.on_error)
        probe.prefetch_finished.connect(self.on_prefetch_finished)
        probe.prefetch_failed.connect(self.on_error)

    def _set_ready(self, ready: bool) -> None:
        if self.probe.bitmap_ready != ready:
            self.probe.bitmap_ready = ready
            self.readiness_changed.emit()

    def on_error(self, message: str) -> None:
        self._set_ready(False)
        self.pending_slot = None
        self.device_slots = None
        self.visible = None
        if "bitmap-local-v1" in self.probe.capabilities:
            self.probe._bitmap_displayed = None
            self.window._displayed_page = None
        self.retry_after = time.monotonic() + 3
        if message != self.last_error:
            self.last_error = message
            self.window.page_transfer_status.setText(message)
            self.window.notify_hidden_error(message)

    def on_local_map(self, mapping: tuple[int, int, int]) -> None:
        self.local_map_ack = mapping

    def on_state(self, state: BitmapState) -> None:
        boot_id, device_slots, available = state[0], state[1], state[2]
        try:
            if not available:
                raise ValueError("Device cannot reserve memory for both cached bitmaps.")
            if boot_id != self.boot_id:
                self._set_ready(False)
                self.slots = load_bitmap_state(self.path, boot_id)
                self.boot_id = boot_id
                self.pending_slot = None
                self.local_map_ack = None
                self.local_map_pending = None
                self.local_map_sent_at = 0.0
                self.local_ack = None
            targets = bitmap_targets(self.window.profiles)
            for slot, (profile, index) in enumerate(targets):
                key, signature = bitmap_identity(profile, index)
                device_key, revision = device_slots[slot * 2:slot * 2 + 2]
                saved = self.slots[slot]
                if device_key != "-":
                    if (saved is None or saved.key != device_key or saved.key != key
                            or saved.signature != signature or saved.footer_revision != revision
                            or saved.profile_id != profile.id or saved.page_id != profile.pages[index].id):
                        raise ValueError("Cached bitmap state cannot be verified; restart the DreamPad.")
            self.device_slots = device_slots
            ready = all(device_slots[index] != "-" for index in (0, 2))
            if "bitmap-local-v1" in self.probe.capabilities:
                if len(state) != 4:
                    raise ValueError("Current bitmap state is missing.")
                self.visible = state[3]
                if ready:
                    self._update_local_mapping(targets)
                    self._sync_visible()
            if ready:
                self.last_error = ""
            self._set_ready(ready)
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.device_slots = None
            self.on_error(str(exc))

    def _sync_visible(self) -> None:
        visible = self.visible
        if visible is None:
            self.resync_slot = None
            displayed = self.window._displayed_page
            if (self.probe._bitmap_displayed is not None and displayed is not None
                    and displayed[0] == self.probe._bitmap_displayed[0]):
                self.window._displayed_page = None
            self.probe._bitmap_displayed = None
            return
        slot, transfer, index, count = visible
        snapshot = self.slots[slot]
        if snapshot is None:
            raise ValueError("Locally displayed bitmap has no verified snapshot.")
        profile = next((item for item in self.window.profiles if item.id == snapshot.profile_id), None)
        if profile is None or not profile.enabled:
            raise ValueError("Locally displayed bitmap profile is unavailable.")
        current_index = next((i for i, page in enumerate(profile.pages) if page.id == snapshot.page_id), -1)
        if current_index < 0:
            raise ValueError("Locally displayed bitmap page is unavailable.")
        if bitmap_identity(profile, current_index) != (snapshot.key, snapshot.signature):
            raise ValueError("Locally displayed bitmap snapshot no longer matches the profile.")
        displayed = self.window._displayed_page
        if ((index, count) == (current_index, len(profile.pages))
                and displayed is not None and displayed[0] == transfer
                and self.probe._bitmap_displayed == (transfer, slot, snapshot.footer_revision)):
            self.resync_slot = None
            if not (self.probe.prefetch_active or self.probe.pending_transfer is not None
                    or self.probe.pending is not None or self.probe.pending_footer_transfer is not None):
                self._ack_visible(transfer)
            return
        self.resync_slot = None
        self.window._displayed_page = None
        self.probe._bitmap_displayed = None
        if self.probe.prefetch_active:
            self.probe.cancel_prefetch()
            return
        if (self.probe.pending_transfer is not None or self.probe.pending is not None
                or self.probe.pending_footer_transfer is not None):
            return
        if (index, count) != (current_index, len(profile.pages)):
            self.window.select_local_bitmap_page(profile.id, snapshot.page_id, current_index)
            self.resync_slot = slot
            self._ack_visible(transfer)
            return
        self.resync_slot = None
        self.window.apply_local_bitmap_page(profile.id, snapshot.page_id, index, transfer)
        self.probe._bitmap_displayed = (transfer, slot, snapshot.footer_revision)
        self._ack_visible(transfer)

    def _ack_visible(self, transfer: str) -> None:
        nonce = self.probe.session_nonce
        if self.boot_id is None or nonce is None:
            raise ValueError("Cannot acknowledge a bitmap without a device session.")
        identity = (nonce, transfer)
        now = time.monotonic()
        if self.local_ack != identity or now - self.local_ack_sent_at >= 3:
            self.probe.acknowledge_local_bitmap(self.boot_id, transfer)
            self.local_ack = identity
            self.local_ack_sent_at = now

    def _update_local_mapping(self, targets: tuple[tuple[Profile, int], tuple[Profile, int]]) -> None:
        mapping = (targets[0][1], targets[1][1], len(targets[0][0].pages))
        if (self.local_map_ack != mapping and
                (self.local_map_pending != mapping or time.monotonic() - self.local_map_sent_at >= 3)):
            first, second = self.slots
            if first is None or second is None:
                raise ValueError("Local bitmap mapping requires verified snapshots.")
            self.probe.send_bitmap_local_map(first.key, mapping[0], second.key, mapping[1], mapping[2])
            self.local_map_pending = mapping
            self.local_map_sent_at = time.monotonic()

    def advance(self) -> None:
        probe = self.probe
        if (not probe.port.isOpen() or not probe.connected or "bitmap-boot-v1" not in probe.capabilities):
            self._set_ready(False)
            self.visible = None
            self.local_map_ack = None
            self.local_map_pending = None
            self.local_map_sent_at = 0.0
            self.local_ack = None
            return
        if probe.bitmap_ready:
            if "bitmap-local-v1" in probe.capabilities:
                try:
                    targets = bitmap_targets(self.window.profiles)
                    self._update_local_mapping(targets)
                    self._sync_visible()
                    if self.resync_slot is not None and probe.pending_transfer is None and not probe.prefetch_active:
                        profile, index = targets[self.resync_slot]
                        self.window.send_profile_page(profile, index)
                        return
                except (OSError, RuntimeError, ValueError, KeyError) as exc:
                    self.on_error(f"Cannot synchronize local bitmap: {exc}")
                    return
            displayed = self.window._displayed_page
            if displayed is None or probe.pending_transfer is not None or probe.pending is not None:
                return
            profile = next((item for item in self.window.profiles if item.id == displayed[1][0]), None)
            if profile is None:
                return
            page_id = displayed[1][6]
            if not any(snapshot is not None and snapshot.profile_id == profile.id and snapshot.page_id == page_id
                       for snapshot in self.slots):
                return
            index = next((index for index, page in enumerate(profile.pages) if page.id == page_id), -1)
            if index < 0:
                self.on_error("The displayed cached page is no longer available.")
            elif index != displayed[1][1] or len(profile.pages) != displayed[2]:
                if probe.prefetch_active:
                    probe.cancel_prefetch()
                elif probe.pin_active:
                    probe.cancel_pin_update()
                else:
                    self.window.send_profile_page(profile, index)
            return
        if (self.pending_slot is not None or time.monotonic() < self.retry_after
                or probe._bitmap_operation is not None or probe.pending is not None
                or probe.pending_transfer is not None or probe.pending_footer_transfer is not None
                or probe.prefetch_active or probe.pin_active):
            return
        if self.device_slots is None or self.boot_id is None:
            try:
                probe.request_bitmap_state()
            except (OSError, RuntimeError) as exc:
                self.on_error(str(exc))
            return
        if not probe.prefetch_ready():
            return
        try:
            targets = bitmap_targets(self.window.profiles)
            slot = next(index for index in range(2) if self.device_slots[index * 2] == "-")
            profile, index = targets[slot]
            key, signature = bitmap_identity(profile, index)
            guard = probe.footer_guard
            if guard is None or guard.committed is None:
                raise RuntimeError("Bitmap preparation requires a confirmed footer.")
            snapshot = BitmapSnapshot(profile.id, profile.pages[index].id, key, signature,
                                      guard.committed.token, guard.committed.config)
            self.slots[slot] = snapshot
            save_bitmap_state(self.path, self.boot_id, self.slots)
            self.pending_slot = slot
            probe.begin_bitmap(slot, key)
        except (OSError, ValueError, RuntimeError, StopIteration, KeyError) as exc:
            self.on_error(f"Cannot prepare cached bitmap: {exc}")

    def on_begin(self, slot: int) -> None:
        if self.pending_slot != slot:
            self.on_error("Unexpected bitmap initialization acknowledgement.")
            return
        try:
            profile, index = bitmap_targets(self.window.profiles)[slot]
            snapshot = self.slots[slot]
            guard = self.probe.footer_guard
            if (snapshot is None or bitmap_identity(profile, index) != (snapshot.key, snapshot.signature)
                    or guard is None or guard.committed is None
                    or guard.committed.token != snapshot.footer_revision):
                raise ValueError("Cached page or footer changed during initialization.")
            self.probe.begin_prefetch(profile.pages[index], index, len(profile.pages),
                                      self.window.device_page_buttons(profile, index))
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            self.on_error(f"Cannot transfer cached bitmap: {exc}")

    def on_prefetch_finished(self, cancelled: bool) -> None:
        if self.pending_slot is None:
            return
        self.pending_slot = None
        self.device_slots = None
        if cancelled:
            self.on_error("Cached bitmap preparation was cancelled; retrying.")

    def slot_for(self, profile: Profile, index: int) -> tuple[int, BitmapSnapshot] | None:
        if not self.probe.bitmap_ready:
            return None
        key, signature = bitmap_identity(profile, index)
        for slot, snapshot in enumerate(self.slots):
            if (snapshot is not None and snapshot.profile_id == profile.id
                    and snapshot.page_id == profile.pages[index].id):
                if (snapshot.key, snapshot.signature) != (key, signature):
                    raise ValueError("Cached page changed since bitmap initialization.")
                return slot, snapshot
        return None
