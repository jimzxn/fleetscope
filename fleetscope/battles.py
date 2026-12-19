"""Deterministic, per-Listener fight boundaries for static Gamelogs."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise

from .engine import AT, Session
from .events import REPAIRS_IN, REPAIRS_OUT, Event, Transit, utc
from .replay import Replay

DEFAULT_GAP = 90
HITS = {"hit_in", "hit_out"}
REPS = REPAIRS_IN | REPAIRS_OUT
KINDS = {**dict.fromkeys(HITS, "交火"), **dict.fromkeys(REPS, "后勤")}


@dataclass(frozen=True, slots=True)
class Battle:
    pilot: str
    system: str
    events: tuple[Event, ...]
    kind: str
    cause: str
    ended_at: int  # evidence for the split, not an extra period to average over
    destination: str = ""

    @property
    def start(self) -> int:
        return self.events[0].at

    @property
    def end(self) -> int:
        return self.events[-1].at

    @property
    def duration(self) -> int:
        return self.end - self.start + 1

    @property
    def label(self) -> str:
        if self.cause == "跳门":
            return f"跳门至 {self.destination}"
        return self.cause

    @property
    def significance(self):
        return (self.kind == "交火", self.kind == "后勤", len(self.events), self.duration, self.start)


def tracks(replay: Replay) -> Iterator[tuple[Session, int | None]]:
    """Match Replay.at even when a newly logged-in character overlaps an older session."""
    for items in replay.tracks.values():
        for session, following in pairwise([*items, None]):
            yield session, following.header.start if following else None


def _legs(session: Session, cutoff: int | None):
    """Half-open slices. File order breaks ties if a hit and jump share a timestamp."""
    events = session.events
    end = len(events) if cutoff is None else bisect_left(events, cutoff, key=AT)
    head = 0
    system = ""
    for nav in session.navigation:
        if cutoff is not None and nav.at >= cutoff:
            break
        index = min(end, bisect_left(events, nav.at, key=AT) + nav.before)
        # Undocking is location evidence. It doesn't represent a successful jump.
        if not nav.origin:
            system = nav.destination
            continue
        if index > head:
            yield events[head:index], nav.origin, nav
        head = index
        system = nav.destination
    if head < end:
        yield events[head:end], system, None


def _support(events: Sequence[Event], left: int, right: int, gap: int):
    if left >= right:
        return
    first = left
    for i in range(left + 1, right):
        if events[i].at - events[i - 1].at >= gap:
            yield first, i, events[i - 1].at
            first = i
    yield first, right, events[right - 1].at


def _parts(events: Sequence[Event], gap: int, extend: bool) -> Iterator[tuple[int, int, int]]:
    """Partition all personal events exactly once, including logistics outside a firefight."""
    anchors = HITS | REPS if extend else HITS
    active = [i for i, e in enumerate(events) if e.kind in anchors]
    margin = min(10, (gap - 1) // 2)
    cursor = 0
    first = 0
    for j, last in enumerate(active):
        if j + 1 < len(active) and events[active[j + 1]].at - events[last].at < gap:
            continue
        left = active[first]
        right = last + 1
        while left > cursor and events[left - 1].at >= events[active[first]].at - margin:
            left -= 1
        while right < len(events) and events[right].at <= events[last].at + margin:
            right += 1
        yield from _support(events, cursor, left, gap)
        yield left, right, events[last].at
        cursor = right
        first = j + 1
    yield from _support(events, cursor, len(events), gap)


def zero_repair(e: Event) -> bool:
    return e.kind in REPS and e.amount == 0


def _with_attempts(leg: list[Event], gap: int, extend: bool):
    """Split on substantive events first. A run of zeros cannot start or bridge fights."""
    indices = [i for i, e in enumerate(leg) if not zero_repair(e)]
    active = [leg[i] for i in indices]
    parts = list(_parts(active, gap, extend))
    for n, (a, b, anchor) in enumerate(parts):
        first, last = indices[a], indices[b - 1]
        # Use the original edge on each side. Never extend the distance from another zero.
        left, right = first, last + 1
        while left > 0 and zero_repair(leg[left - 1]):
            t = leg[left - 1].at
            if leg[first].at - t >= gap:
                break
            if a and t < parts[n - 1][2] + gap and t - active[a - 1].at <= leg[first].at - t:
                break
            left -= 1
        while right < len(leg) and zero_repair(leg[right]):
            t = leg[right].at
            if t >= anchor + gap or (b < len(active) and active[b].at - t < t - leg[last].at):
                break
            right += 1
        yield tuple(leg[left:right]), anchor, active[b].at if b < len(active) else None


def _end(nav: Transit | None, cutoff: int | None, session: Session, anchor: int, gap: int):
    if nav and nav.at <= anchor + gap:
        return "跳门", nav.at, nav.destination
    until = nav.at if nav else session.last
    if cutoff is not None:
        until = min(until, cutoff)
    if until >= anchor + gap:
        return "空档", anchor + gap, ""
    if cutoff is not None and session.last >= cutoff:
        return "换会话", cutoff, ""
    return "记录截止", max(anchor, until), ""


def battles_for(replay: Replay, gap: int = DEFAULT_GAP, extend: bool = False) -> list[Battle]:
    if not 1 <= gap <= 600:
        raise ValueError("分场间隔须在 1 到 600 秒内")
    result = []
    for session, cutoff in tracks(replay):
        for leg, system, nav in _legs(session, cutoff):
            events = [e for e in leg if not e.kind.endswith("_seen")]
            for part, anchor, nxt in _with_attempts(events, gap, extend):
                kinds = {KINDS.get(e.kind) for e in part if not zero_repair(e)}
                kind = "交火" if "交火" in kinds else "后勤" if "后勤" in kinds else "其他"
                # A support fragment can start before the inactivity threshold.
                # It must not replace the actual end evidence for the preceding fight.
                anchored = kind == "交火" or (extend and kind == "后勤")
                if not anchored and nxt is not None:
                    if anchor + gap <= nxt:
                        end = ("空档", anchor + gap, "")
                    else:
                        # An independent support fragment between two damage clusters.
                        end = ("交火前", nxt, "")
                else:
                    end = _end(nav, cutoff, session, anchor, gap)
                result.append(Battle(session.pilot, system, part, kind, *end))
    return sorted(result, key=lambda f: (f.start, f.end, f.pilot), reverse=True)


def aligned_events(replay: Replay, fight: Battle) -> dict[str, tuple[Event, ...]]:
    """Time-align other loaded characters only. Never mix in another leg of the reference pilot."""
    result = {fight.pilot: fight.events}
    for session, cutoff in tracks(replay):
        if session.pilot == fight.pilot or session.header.start > fight.end:
            continue
        end = min(fight.end, cutoff - 1) if cutoff is not None else fight.end
        extra = tuple(e for e in session.between(fight.start, end) if not e.kind.endswith("_seen"))
        if extra:
            result[session.pilot] = result.get(session.pilot, ()) + extra
    return result


def interval_text(start: int, end: int, date: bool = False) -> str:
    return (
        utc(start, "%Y.%m.%d  %H:%M:%S" if date else "%H:%M:%S")
        + " – "
        + utc(end, "%Y.%m.%d  %H:%M:%S" if start // 86400 != end // 86400 else "%H:%M:%S")
    )
