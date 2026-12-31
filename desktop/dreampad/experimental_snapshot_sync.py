"""Protocol driver for the isolated snapshot experiment.

Drive synchronization_steps with an event loop or use synchronize outside the GUI thread.
The caller must serialize transport access. Non-recoverable failures require a new session.
"""

from collections.abc import Callable, Generator
from dataclasses import dataclass
from hashlib import sha256
import re
import secrets

from .experimental_snapshot_bundle import SnapshotBundle
from .experimental_pending_snapshot import encode_pending

CHUNK_BYTES = 160
_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_KEY = re.compile(r"[0-9a-f]{64}\Z")
_STATUSES = {
    "READY", "PRESENT", "MISSING", "INVALID", "IO_ERROR", "NO_SPACE",
    "SESSION_ERROR", "BUSY", "ORDER_ERROR", "STORED", "PUBLISHED", "CLEAR", "PENDING",
}


class SnapshotSyncError(RuntimeError):
    def __init__(self, message: str, *, recoverable: bool = False) -> None:
        super().__init__(message)
        self.recoverable = recoverable


class SnapshotCancelled(SnapshotSyncError):
    pass


@dataclass(frozen=True)
class SnapshotProgress:
    phase: str
    completed_objects: int
    total_objects: int
    completed_bytes: int
    total_bytes: int
    transferred_bytes: int


def snapshot_totals(bundle: SnapshotBundle, durable: bool) -> tuple[int, int]:
    objects = len(bundle.icons) + len(bundle.pages) + 1 + int(durable)
    size = len(bundle.manifest) + sum(len(data) for _, data in (*bundle.icons, *bundle.pages))
    if durable:
        size += len(encode_pending(bundle))
    return objects, size


def snapshot_timeout_seconds(bundle: SnapshotBundle, durable: bool) -> int:
    objects, size = snapshot_totals(bundle, durable)
    return min(8 * 60 * 60, max(600, 300 + (size + 511) // 512 + objects * 5))


def synchronize(
    bundle: SnapshotBundle,
    nonce: str,
    exchange: Callable[[bytes], bytes],
    cancelled: Callable[[], bool] = lambda: False,
    *,
    durable: bool = False,
    progress: Callable[[SnapshotProgress], None] | None = None,
) -> int:
    steps = synchronization_steps(bundle, nonce, cancelled, durable=durable, progress=progress)
    try:
        try:
            frame = next(steps)
        except StopIteration as finished:
            return finished.value
        while True:
            response = exchange(frame)
            try:
                frame = steps.send(response)
            except StopIteration as finished:
                return finished.value
    finally:
        steps.close()


def synchronization_steps(
    bundle: SnapshotBundle,
    nonce: str,
    cancelled: Callable[[], bool] = lambda: False,
    *,
    durable: bool = False,
    progress: Callable[[SnapshotProgress], None] | None = None,
) -> Generator[bytes, bytes, int]:
    if not _TOKEN.fullmatch(nonce):
        raise ValueError("Invalid snapshot session nonce")
    total_objects, total_bytes = snapshot_totals(bundle, durable)
    completed_objects = completed_bytes = transferred_bytes = 0

    def report(phase: str) -> None:
        if progress is not None:
            progress(SnapshotProgress(phase, completed_objects, total_objects,
                                      completed_bytes, total_bytes, transferred_bytes))

    def request(command: str, transaction: str, *fields: str) -> Generator[bytes, bytes, tuple[str, int, int, str]]:
        frame = " ".join(("DREAMPAD/1", command, nonce, transaction, *fields)).encode("ascii") + b"\n"
        if len(frame) > 512:
            raise SnapshotSyncError("Snapshot command exceeds the transport line limit")
        try:
            parts = (yield frame).decode("ascii").strip().split(" ")
        except UnicodeDecodeError as exc:
            raise SnapshotSyncError("Non-ASCII snapshot response") from exc
        if (len(parts) not in (7, 8) or parts[:4] != ["DREAMPAD/1", "SNAP_RESULT", nonce, transaction]
                or parts[4] not in _STATUSES or not re.fullmatch(r"[0-9]{1,10}", parts[5])
                or not re.fullmatch(r"[0-9]{1,20}", parts[6])
                or (parts[4] == "PENDING" and (len(parts) != 8 or not _TOKEN.fullmatch(parts[7])))
                or (parts[4] != "PENDING" and len(parts) != 7)):
            raise SnapshotSyncError("Invalid or stale snapshot response")
        return parts[4], int(parts[5]), int(parts[6]), parts[7] if len(parts) == 8 else ""

    def check_cancel(transaction: str | None = None) -> Generator[bytes, bytes, None]:
        if cancelled():
            if transaction is not None:
                status, _, _, _ = yield from request("SNAP_ABORT", transaction)
                if status != "READY":
                    raise SnapshotSyncError(f"Cannot abort snapshot transfer: {status}")
            raise SnapshotCancelled("Snapshot synchronization cancelled")

    def transfer(kind: str, key: str, data: bytes, transaction: str) -> Generator[bytes, bytes, int]:
        nonlocal completed_objects, completed_bytes, transferred_bytes
        report("writing")
        status, _, _, _ = yield from request("SNAP_BEGIN", transaction, kind, key, str(len(data)))
        if status != "READY":
            raise SnapshotSyncError(f"Cannot start snapshot object: {status}", recoverable=status == "INVALID")
        for offset in range(0, len(data), CHUNK_BYTES):
            yield from check_cancel(transaction)
            chunk = data[offset:offset + CHUNK_BYTES]
            status, position, _, _ = yield from request("SNAP_DATA", transaction, str(offset), chunk.hex())
            if status != "READY" or position != offset + len(chunk):
                raise SnapshotSyncError(f"Snapshot chunk was not acknowledged: {status}")
            completed_bytes += len(chunk)
            transferred_bytes += len(chunk)
            report("writing")
        yield from check_cancel(transaction)
        if kind == "M":
            report("publishing")
        status, _, generation, _ = yield from request("SNAP_FINISH", transaction)
        expected = "PUBLISHED" if kind == "M" else "STORED"
        if status != expected or (kind == "M" and generation == 0):
            raise SnapshotSyncError(f"Cannot commit snapshot object: {status}",
                                    recoverable=status in {"INVALID", "IO_ERROR", "NO_SPACE"})
        completed_objects += 1
        report("published" if kind == "M" else "writing")
        return generation

    report("checking")
    if durable:
        plan = encode_pending(bundle)
        revision = plan[8:24].hex()
        yield from check_cancel()
        status, _, _, pending_revision = yield from request("SNAP_PENDING", secrets.token_hex(16))
        if status not in {"CLEAR", "PENDING"}:
            raise SnapshotSyncError(f"Cannot inspect pending snapshot: {status}")
        if status == "PENDING" and pending_revision != revision:
            yield from check_cancel()
            status, _, _, _ = yield from request("SNAP_DROP", secrets.token_hex(16), pending_revision)
            if status != "READY":
                raise SnapshotSyncError(f"Cannot abandon pending snapshot: {status}")
        yield from check_cancel()
        yield from transfer("J", sha256(plan).hexdigest(), plan, secrets.token_hex(16))

    for kind, objects in (("I", bundle.icons), ("P", bundle.pages)):
        for key, data in objects:
            yield from check_cancel()
            if not _KEY.fullmatch(key):
                raise ValueError("Invalid snapshot object key")
            transaction = secrets.token_hex(16)
            report("checking")
            status, _, _, _ = yield from request("SNAP_QUERY", transaction, kind, key)
            if status == "PRESENT":
                completed_objects += 1
                completed_bytes += len(data)
                report("checking")
                continue
            if status != "MISSING":
                raise SnapshotSyncError(f"Cannot query snapshot object: {status}",
                                        recoverable=status in {"INVALID", "IO_ERROR"})
            yield from transfer(kind, key, data, transaction)
    yield from check_cancel()
    return (yield from transfer("M", sha256(bundle.manifest).hexdigest(), bundle.manifest, secrets.token_hex(16)))
