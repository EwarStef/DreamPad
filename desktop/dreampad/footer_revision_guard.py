import re
from dataclasses import dataclass

from dreampad.app import FooterNavigationConfig


FooterConfig = tuple[FooterNavigationConfig, FooterNavigationConfig]


class FooterPressLatch:
    def __init__(self) -> None:
        self.pending: tuple[str, str, int] | None = None

    def press(self, page: str, footer: str, slot: int) -> None:
        if not page or not footer or slot not in (0, 1):
            raise ValueError("Invalid footer press identity")
        self.pending = (page, footer, slot)

    def cancel(self) -> None:
        self.pending = None

    def release(self, page: str, footer: str, slot: int) -> tuple[str, str, int] | None:
        pending, self.pending = self.pending, None
        return pending if pending == (page, footer, slot) else None


@dataclass(frozen=True)
class Revision:
    token: str
    config: FooterConfig


class FooterRevisionGuard:
    def __init__(self, desired: FooterConfig):
        self.desired = desired
        self.pending: Revision | None = None
        self.committed: Revision | None = None
        self.session: str | None = None
        self.issued: set[str] = set()

    def connect(self, session: str) -> None:
        if not session:
            raise ValueError("Connection identity is required")
        self.session = session
        self.pending = None
        self.committed = None
        self.issued.clear()

    def disconnect(self) -> None:
        self.session = None
        self.pending = None
        self.committed = None
        self.issued.clear()

    def update(self, desired: FooterConfig) -> None:
        if desired != self.desired:
            self.desired = desired
            self.invalidate()

    def invalidate(self) -> None:
        self.pending = None
        self.committed = None

    def begin(self, token: str) -> None:
        if self.session is None:
            raise RuntimeError("Cannot synchronize a disconnected footer")
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise ValueError("Invalid footer revision")
        if token in self.issued:
            raise ValueError("Footer revision was already used")
        self.issued.add(token)
        self.pending = Revision(token, self.desired)

    def commit(self, session: str, token: str) -> bool:
        pending = self.pending
        if session != self.session or pending is None or token != pending.token:
            return False
        self.pending = None
        if pending.config != self.desired:
            return False
        self.committed = pending
        return True

    def accepts(self, session: str, token: str) -> bool:
        return (self.session is not None and session == self.session and self.committed is not None
                and token == self.committed.token and self.committed.config == self.desired)
