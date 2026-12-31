"""Fail-closed host-side validation for experimental local page activations."""

from dataclasses import dataclass
import re
import time
from typing import Callable

from PySide6.QtCore import QObject, Signal

from dreampad.adaptive_cache import PageRef
from .experimental_snapshot_controller import SnapshotRequest
from .experimental_usage_collector import ExperimentalUsageCollector

_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_NUMBER = re.compile(r"(?:0|[1-9][0-9]{0,19})\Z")


class StaleTransport(ValueError):
    pass


@dataclass(frozen=True)
class ActivationBinding:
    session: str
    revision: str
    generation: int
    profile_id: str
    profile_ordinal: int
    pages: tuple[str, ...]


def activation_binding(
    request: SnapshotRequest, session: str, revision: str, generation: int, profile_id: str,
) -> ActivationBinding:
    if (not _TOKEN.fullmatch(session) or session == "0" * 32 or not _TOKEN.fullmatch(revision)
            or revision == "0" * 32 or type(generation) is not int or not 1 <= generation < 1 << 64):
        raise ValueError("Invalid local activation identity")
    profiles = sorted({reference.profile_id for reference, _ in request.targets}, key=lambda value: value.encode("utf-8"))
    if profile_id not in profiles:
        raise ValueError("Active profile is not present in the published snapshot")
    pages = [(target.index, reference.page_id, target.count)
             for reference, target in request.targets if reference.profile_id == profile_id]
    pages.sort()
    if (not pages or len(pages) != pages[0][2]
            or any(index != expected or count != len(pages) for expected, (index, _, count) in enumerate(pages))):
        raise ValueError("Published snapshot profile pages are incomplete")
    return ActivationBinding(session, revision, generation, profile_id, profiles.index(profile_id),
                             tuple(identifier for _, identifier, _ in pages))


@dataclass(frozen=True)
class LocalPageEvent:
    session: str
    revision: str
    generation: int
    sequence: int
    transfer: str
    profile_ordinal: int
    page_index: int


def parse_local_page(line: bytes, transport_nonce: str) -> LocalPageEvent:
    try:
        fields = line.decode("ascii").split(" ")
    except UnicodeDecodeError as exc:
        raise ValueError("Invalid local activation encoding") from exc
    if (len(fields) != 10 or fields[:2] != ["DREAMPAD/1", "LOCAL_PAGE"]
            or not _TOKEN.fullmatch(transport_nonce) or not _TOKEN.fullmatch(fields[2])
            or not all(_TOKEN.fullmatch(value) for value in (fields[3], fields[4], fields[7]))
            or not all(_NUMBER.fullmatch(value) for value in (fields[5], fields[6], fields[8], fields[9]))):
        raise ValueError("Invalid or stale local activation")
    if fields[2] != transport_nonce:
        raise StaleTransport("Local activation belongs to an older transport nonce")
    event = LocalPageEvent(fields[3], fields[4], int(fields[5]), int(fields[6]), fields[7],
                           int(fields[8]), int(fields[9]))
    if (not 1 <= event.generation < 1 << 64 or not 1 <= event.sequence <= 0x7FFFFFFFFFFFFFFF
            or event.profile_ordinal >= 4096 or event.page_index >= 10000
            or event.transfer != event.session[:16] + f"{event.sequence:016x}"):
        raise ValueError("Invalid local activation identifiers")
    return event


class ExperimentalLocalActivation(QObject):
    acknowledgement = Signal(bytes)
    failed = Signal(str)

    def __init__(
        self, collector: ExperimentalUsageCollector, current_nonce: Callable[[], str | None],
        is_current: Callable[[ActivationBinding], bool], apply_page: Callable[[PageRef, int, str], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.collector = collector
        self.current_nonce = current_nonce
        self.is_current = is_current
        self.apply_page = apply_page
        self.binding: ActivationBinding | None = None
        self.last_event: LocalPageEvent | None = None
        self.confirmed_sequence = 0
        self.faulted = False
        self.used_sessions: set[str] = set()
        collector.confirmed.connect(self._confirmed)
        collector.failed.connect(self._collector_failed)

    def arm(self, binding: ActivationBinding) -> None:
        if self.last_event is not None and self.confirmed_sequence < self.last_event.sequence:
            raise RuntimeError("Cannot replace an unconfirmed local activation")
        if (not _TOKEN.fullmatch(binding.session) or binding.session == "0" * 32
                or not _TOKEN.fullmatch(binding.revision) or binding.revision == "0" * 32
                or not 1 <= binding.generation < 1 << 64 or not binding.profile_id
                or not 0 <= binding.profile_ordinal < 4096 or not 1 <= len(binding.pages) <= 10000
                or len(set(binding.pages)) != len(binding.pages) or not all(binding.pages)
                or binding.session in self.used_sessions or len(self.used_sessions) >= 4096
                or not self.is_current(binding)):
            raise ValueError("Invalid or reused local activation session")
        self.collector.begin_session(binding.session, source="local", preserve_page=True)
        self.disarm()
        self.used_sessions.add(binding.session)
        self.binding = binding

    def disarm(self) -> None:
        self.binding = None
        self.last_event = None
        self.confirmed_sequence = 0
        self.faulted = False

    def _reject(self, message: str) -> None:
        self.faulted = True
        self.failed.emit(message)

    def _collector_failed(self, message: str) -> None:
        if self.binding is not None:
            self._reject(message)

    def accept(self, line: bytes) -> None:
        binding = self.binding
        if binding is None or self.faulted:
            return
        nonce = self.current_nonce()
        try:
            if nonce is None:
                raise ValueError("Local activation has no connected transport")
            event = parse_local_page(line, nonce)
            if (event.session != binding.session or event.revision != binding.revision
                    or event.generation != binding.generation or event.profile_ordinal != binding.profile_ordinal
                    or event.page_index >= len(binding.pages) or not self.is_current(binding)):
                raise ValueError("Local activation does not match the authorized snapshot")
            if self.last_event is not None and event.sequence == self.last_event.sequence:
                if event != self.last_event:
                    raise ValueError("Conflicting local activation retry")
                if event.sequence <= self.confirmed_sequence:
                    self._send_ack(event.sequence)
                return
            expected = 1 if self.last_event is None else self.last_event.sequence + 1
            if event.sequence != expected or self.confirmed_sequence != expected - 1:
                raise ValueError("Local activation is out of order")
            page = PageRef(binding.profile_id, binding.pages[event.page_index])
            self.apply_page(page, event.page_index, event.transfer)
            self.last_event = event
            self.collector.record_confirmed(page, time.time(), event.sequence, session_id=binding.session)
        except StaleTransport:
            return
        except (OSError, ValueError, RuntimeError) as exc:
            self._reject(f"Local activation rejected: {exc}")

    def _confirmed(self, session: str, sequence: int) -> None:
        binding = self.binding
        if (binding is None or self.faulted or session != binding.session or self.last_event is None
                or sequence != self.last_event.sequence):
            return
        if not self.is_current(binding):
            self._reject("Cannot acknowledge local activation for a stale snapshot")
            return
        self.confirmed_sequence = sequence
        self._send_ack(sequence)

    def _send_ack(self, sequence: int) -> None:
        nonce, binding = self.current_nonce(), self.binding
        if nonce is None or not _TOKEN.fullmatch(nonce) or binding is None or not self.is_current(binding):
            self._reject("Cannot acknowledge local activation in a stale session")
            return
        self.acknowledgement.emit(
            f"DREAMPAD/1 LOCAL_ACK {nonce} {binding.session} {sequence}\n".encode("ascii")
        )
