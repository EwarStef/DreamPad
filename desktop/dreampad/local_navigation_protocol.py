"""Validation and duplicate handling for locally activated cached pages."""

from dataclasses import dataclass
from enum import Enum, auto
import re

_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_KEY = re.compile(r"[0-9a-f]{64}\Z")
_ACTION = re.compile(r"(?:next|previous|home|footer[01]|tile(?:[0-9]|1[0-9])|(?:page|prof)(?:0|[1-9][0-9]{0,3}))\Z")
_SEQUENCE = re.compile(r"[1-9][0-9]{0,19}\Z")


class StaleTransport(ValueError):
    pass


class Receipt(Enum):
    NEW = auto()
    PENDING_RETRY = auto()
    CONFIRMED_RETRY = auto()


@dataclass(frozen=True)
class Route:
    action: str
    context: str
    key: str

    def __post_init__(self) -> None:
        needs_context = self.action.startswith(("footer", "page", "prof"))
        if (not _ACTION.fullmatch(self.action) or not _KEY.fullmatch(self.key)
                or (_TOKEN.fullmatch(self.context) is None if needs_context else self.context != "-")):
            raise ValueError("Invalid local navigation route")


@dataclass(frozen=True)
class LocalPage:
    session: str
    sequence: int
    source_transfer: str
    source_key: str
    route: Route
    transfer: str


def parse_local_page(line: bytes, nonce: str) -> LocalPage:
    try:
        fields = line.decode("ascii").split(" ")
    except UnicodeDecodeError as exc:
        raise ValueError("Invalid local navigation encoding") from exc
    if (len(fields) != 11 or fields[:2] != ["DREAMPAD/1", "LOCAL_CACHE_PAGE"]
            or not _TOKEN.fullmatch(nonce) or not _TOKEN.fullmatch(fields[2])):
        raise ValueError("Invalid local navigation frame")
    if fields[2] != nonce:
        raise StaleTransport("Local navigation belongs to an older transport nonce")
    session, number, source_transfer, source_key, action, context, target_key, transfer = fields[3:]
    if (not _TOKEN.fullmatch(session) or session == "0" * 32 or not _SEQUENCE.fullmatch(number)
            or not _TOKEN.fullmatch(source_transfer) or not _KEY.fullmatch(source_key)
            or not _TOKEN.fullmatch(transfer)):
        raise ValueError("Invalid local navigation identifiers")
    sequence = int(number)
    if sequence >= 1 << 64 or transfer == source_transfer or transfer != session[:16] + f"{sequence:016x}":
        raise ValueError("Invalid local navigation sequence or transfer")
    return LocalPage(session, sequence, source_transfer, source_key, Route(action, context, target_key), transfer)


class LocalNavigationSession:
    def __init__(self, session: str, source_transfer: str, source_key: str) -> None:
        if (not _TOKEN.fullmatch(session) or session == "0" * 32
                or not _TOKEN.fullmatch(source_transfer) or not _KEY.fullmatch(source_key)):
            raise ValueError("Invalid local navigation session")
        self.session = session
        self.source_transfer = source_transfer
        self.source_key = source_key
        self.sequence = 0
        self.routes: dict[str, Route] = {}
        self.pending: LocalPage | None = None
        self.confirmed: LocalPage | None = None
        self.rejected: LocalPage | None = None
        self.failed = False

    def publish(self, routes: tuple[Route, ...]) -> None:
        if self.failed or self.pending is not None:
            raise RuntimeError("Cannot publish routes while local navigation is pending or failed")
        if len(routes) > 37 or len({route.action for route in routes}) != len(routes):
            raise ValueError("Invalid local navigation route set")
        self.routes = {route.action: route for route in routes}

    def receive(self, line: bytes, nonce: str) -> tuple[Receipt, LocalPage]:
        if self.failed:
            raise RuntimeError("Local navigation session requires resynchronization")
        event = parse_local_page(line, nonce)
        if event == self.confirmed:
            return Receipt.CONFIRMED_RETRY, event
        if event == self.pending:
            return Receipt.PENDING_RETRY, event
        if (self.pending is not None or event.session != self.session or event.sequence != self.sequence + 1
                or event.source_transfer != self.source_transfer or event.source_key != self.source_key
                or self.routes.get(event.route.action) != event.route):
            raise ValueError("Local navigation event does not match the authorized route")
        self.pending = event
        return Receipt.NEW, event

    def confirm(self, event: LocalPage) -> None:
        if self.failed or event != self.pending:
            raise ValueError("Cannot confirm an unrelated local navigation event")
        self.sequence = event.sequence
        self.source_transfer = event.transfer
        self.source_key = event.route.key
        self.confirmed = event
        self.pending = None
        self.routes.clear()

    def acknowledgement(self, event: LocalPage, nonce: str) -> bytes:
        if self.failed or event != self.confirmed or not _TOKEN.fullmatch(nonce):
            raise ValueError("Cannot acknowledge an unconfirmed local navigation event")
        return (f"DREAMPAD/1 LOCAL_CACHE_ACK {nonce} {event.session} {event.sequence} "
                f"{event.transfer} {event.route.key}\n").encode("ascii")

    def reject(self, event: LocalPage) -> None:
        if self.failed or event != self.pending:
            raise ValueError("Cannot reject an unrelated local navigation event")
        self.failed = True
        self.rejected = event
        self.pending = None
        self.routes.clear()

    def rejection(self, event: LocalPage, nonce: str) -> bytes:
        if not self.failed or event != self.rejected or not _TOKEN.fullmatch(nonce):
            raise ValueError("Cannot send a rejection for this local navigation event")
        return (f"DREAMPAD/1 LOCAL_CACHE_REJECT {nonce} {event.session} {event.sequence} "
                f"{event.transfer}\n").encode("ascii")

    def rejection_reply(self, line: bytes, nonce: str) -> None:
        event = self.rejected
        if event is None:
            raise ValueError("No rejected local navigation event")
        expected = self.rejection(event, nonce).replace(b"LOCAL_CACHE_REJECT", b"LOCAL_CACHE_REJECT_OK", 1)
        if line != expected.rstrip(b"\n"):
            raise ValueError("Invalid local navigation rejection reply")

    def reject_unexpected(self, line: bytes, nonce: str) -> LocalPage:
        event = parse_local_page(line, nonce)
        if self.failed:
            if event == self.rejected:
                return event
            raise ValueError("Cannot reject an event from a failed session")
        if (event.session != self.session or event.sequence != self.sequence + 1
                or event.source_transfer != self.source_transfer or event.source_key != self.source_key
                or (self.pending is not None and event != self.pending)):
            raise ValueError("Cannot reject an unrelated local navigation event")
        self.pending = event
        self.reject(event)
        return event

    def resync_acknowledgement(self, event: LocalPage, nonce: str, transfer: str, key: str) -> bytes:
        if (not self.failed or event != self.rejected or not _TOKEN.fullmatch(nonce)
                or not _TOKEN.fullmatch(transfer) or not _KEY.fullmatch(key)):
            raise ValueError("Cannot acknowledge an unrelated resynchronized page")
        return (f"DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK {nonce} {event.session} {event.sequence} "
                f"{transfer} {key}\n").encode("ascii")

    def confirm_resync(self, line: bytes, nonce: str, transfer: str, key: str) -> None:
        event = self.rejected
        if event is None:
            raise ValueError("No rejected local navigation to resynchronize")
        expected = self.resync_acknowledgement(event, nonce, transfer, key).replace(
            b"LOCAL_CACHE_RESYNC_ACK", b"LOCAL_CACHE_RESYNC_OK", 1,
        ).rstrip(b"\n")
        if line != expected:
            raise ValueError("Invalid local resynchronization confirmation")

    def arm_request(self, nonce: str) -> bytes:
        if self.failed or self.pending is not None or self.sequence != 0 or not _TOKEN.fullmatch(nonce):
            raise ValueError("Cannot arm this local navigation session")
        return (f"DREAMPAD/1 LOCAL_CACHE_ARM {nonce} {self.session} "
                f"{self.source_transfer} {self.source_key}\n").encode("ascii")

    def arm_reply(self, line: bytes, nonce: str) -> None:
        self.arm_request(nonce)
        if line != f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {nonce} {self.session}".encode("ascii"):
            raise ValueError("Invalid local navigation arm reply")

    def disarm_request(self, nonce: str) -> bytes:
        if not _TOKEN.fullmatch(nonce):
            raise ValueError("Invalid transport nonce")
        return f"DREAMPAD/1 LOCAL_CACHE_DISARM {nonce} {self.session}\n".encode("ascii")

    def disarm_reply(self, line: bytes, nonce: str) -> bool:
        self.disarm_request(nonce)
        prefix = f"DREAMPAD/1 LOCAL_CACHE_DISARM_".encode("ascii")
        suffix = f" {nonce} {self.session}".encode("ascii")
        if line == prefix + b"OK" + suffix:
            return True
        if line == prefix + b"BUSY" + suffix:
            return False
        raise ValueError("Invalid local navigation disarm reply")
