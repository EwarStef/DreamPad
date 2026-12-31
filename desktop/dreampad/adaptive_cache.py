"""Experimental, host-side page usage and cache selection."""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import sqlite3
from typing import Iterable

from .profiles import Profile, is_home_page


@dataclass(frozen=True, order=True)
class PageRef:
    profile_id: str
    page_id: str

    def __post_init__(self) -> None:
        if not self.profile_id or not self.page_id:
            raise ValueError("Profile and page identifiers must not be empty")


@dataclass(frozen=True)
class Usage:
    count: int
    last_used: float


@dataclass(frozen=True)
class Activation:
    session_id: str
    sequence: int
    page: PageRef
    timestamp: float

    def __post_init__(self) -> None:
        if not self.session_id or self.sequence < 1:
            raise ValueError("Activation needs a session and positive sequence")
        if not math.isfinite(self.timestamp) or self.timestamp < 0:
            raise ValueError("Activation timestamp must be finite and nonnegative")


class UsageStore:
    """Transactional counters and a bounded watermark for the active connection."""

    def __init__(self, path: Path) -> None:
        self.connection = sqlite3.connect(path)
        with self.connection:
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS page_usage ("
                "profile_id TEXT NOT NULL, page_id TEXT NOT NULL, "
                "count INTEGER NOT NULL, last_used REAL NOT NULL, "
                "PRIMARY KEY (profile_id, page_id))"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS profile_usage ("
                "profile_id TEXT PRIMARY KEY, count INTEGER NOT NULL, last_used REAL NOT NULL)"
            )
            self.connection.execute(
                "CREATE TABLE IF NOT EXISTS session_cursor ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), session_id TEXT NOT NULL, "
                "sequence INTEGER NOT NULL, profile_id TEXT, page_id TEXT)"
            )

    def close(self) -> None:
        self.connection.close()

    def begin_session(self, session_id: str, *, preserve_page: bool = False) -> None:
        if not session_id:
            raise ValueError("Session identifier must not be empty")
        with self.connection:
            row = self.connection.execute(
                "SELECT session_id FROM session_cursor WHERE id = 1"
            ).fetchone()
            if row is None or row[0] != session_id:
                self.connection.execute(
                    "INSERT INTO session_cursor VALUES (1, ?, 0, NULL, NULL) "
                    "ON CONFLICT(id) DO UPDATE SET session_id = excluded.session_id, "
                    "sequence = 0, profile_id = CASE WHEN ? THEN profile_id ELSE NULL END, "
                    "page_id = CASE WHEN ? THEN page_id ELSE NULL END",
                    (session_id, preserve_page, preserve_page),
                )

    def record(self, events: Iterable[Activation]) -> int:
        accepted = 0
        with self.connection:
            for event in events:
                row = self.connection.execute(
                    "SELECT session_id, sequence, profile_id, page_id FROM session_cursor WHERE id = 1"
                ).fetchone()
                if row is None or row[0] != event.session_id:
                    raise ValueError("Activation belongs to an inactive session")
                previous = row[1]
                if event.sequence <= previous:
                    if event.sequence == previous and (row[2], row[3]) != (
                        event.page.profile_id, event.page.page_id
                    ):
                        raise ValueError("Conflicting activation for an existing sequence")
                    continue
                if event.sequence != previous + 1:
                    raise ValueError("Activation sequence has a gap")
                previous_profile, previous_page = row[2], row[3]
                if (previous_profile, previous_page) != (event.page.profile_id, event.page.page_id):
                    self.connection.execute(
                        "INSERT INTO page_usage VALUES (?, ?, 1, ?) "
                        "ON CONFLICT(profile_id, page_id) DO UPDATE SET "
                        "count = count + 1, last_used = MAX(last_used, excluded.last_used)",
                        (event.page.profile_id, event.page.page_id, event.timestamp),
                    )
                    if previous_profile != event.page.profile_id:
                        self.connection.execute(
                            "INSERT INTO profile_usage VALUES (?, 1, ?) "
                            "ON CONFLICT(profile_id) DO UPDATE SET "
                            "count = count + 1, last_used = MAX(last_used, excluded.last_used)",
                            (event.page.profile_id, event.timestamp),
                        )
                self.connection.execute(
                    "UPDATE session_cursor SET sequence = ?, profile_id = ?, page_id = ? WHERE id = 1",
                    (event.sequence, event.page.profile_id, event.page.page_id),
                )
                accepted += 1
        return accepted

    def pages(self) -> dict[PageRef, Usage]:
        return {
            PageRef(profile, page): Usage(count, timestamp)
            for profile, page, count, timestamp in self.connection.execute(
                "SELECT profile_id, page_id, count, last_used FROM page_usage"
            )
        }

    def profiles(self) -> dict[str, Usage]:
        return {
            profile: Usage(count, timestamp)
            for profile, count, timestamp in self.connection.execute(
                "SELECT profile_id, count, last_used FROM profile_usage"
            )
        }


def home_targets(
    profiles: Iterable[Profile], configured: PageRef | None,
) -> tuple[PageRef | None, PageRef | None]:
    available = [profile for profile in profiles if profile.enabled]
    if configured is None:
        homes = [profile for profile in available if profile.name.strip().casefold() == "home"]
        if len(homes) != 1:
            return None, None
        profile = homes[0]
        index = next((i for i in range(len(profile.pages)) if is_home_page(profile, i)), None)
    else:
        profile = next((item for item in available if item.id == configured.profile_id), None)
        if profile is None:
            return None, None
        index = next((i for i, page in enumerate(profile.pages) if page.id == configured.page_id), None)
    if index is None:
        return None, None
    home = PageRef(profile.id, profile.pages[index].id)
    right = next(
        (PageRef(profile.id, page.id) for page in profile.pages[index + 1:] if page.kind != "health"),
        None,
    )
    return home, right


def select_pages(
    candidates: Iterable[PageRef], *, current: PageRef, home: PageRef | None,
    home_right: PageRef | None, footer: Iterable[PageRef], active_profile: str,
    navigation: Iterable[PageRef] = (),
    page_usage: dict[PageRef, Usage], profile_usage: dict[str, Usage],
    now: float, capacity: int = 12,
) -> tuple[PageRef, ...]:
    if not 0 <= capacity <= 12 or not math.isfinite(now) or now < 0:
        raise ValueError("Invalid cache capacity or timestamp")
    available = set(candidates)
    if current not in available:
        raise ValueError("Current page is not a cache candidate")
    selected: list[PageRef] = []
    for page in (current, home, *footer, *navigation, home_right):
        if page is not None and page in available and page not in selected and len(selected) < capacity:
            selected.append(page)

    def score(page: PageRef) -> float:
        usage = page_usage.get(page, Usage(0, 0))
        profile = profile_usage.get(page.profile_id, Usage(0, 0))
        if usage.count < 0 or profile.count < 0 or not math.isfinite(usage.last_used):
            raise ValueError("Invalid usage statistics")
        age_days = max(0.0, now - usage.last_used) / 86400
        recency = 0.25 + 0.75 * math.exp2(-age_days / 14)
        context = 1.5 if page.profile_id == active_profile else 1.0
        return math.log1p(usage.count) * recency * context * (1 + 0.25 * math.log1p(profile.count))

    remaining = available.difference(selected)
    ordered = sorted(remaining, key=lambda page: (-score(page), page))
    selected.extend(ordered[:max(0, capacity - len(selected))])
    return tuple(selected)
