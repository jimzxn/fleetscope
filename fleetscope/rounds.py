"""Rates between successive activations of a single directed module on one ship."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import groupby, pairwise
from operator import attrgetter, itemgetter

from .efficiency import normalized_module
from .events import REPAIRS_IN, REPAIRS_OUT, Event

ROUND_KINDS = frozenset(REPAIRS_IN | REPAIRS_OUT | {"neut_in", "neut_out"})
TrackKey = tuple[str, str, str, str]


def track_key(e: Event) -> TrackKey:
    return e.kind, normalized_module(e.module), e.peer, e.hull


@dataclass(frozen=True, slots=True)
class Round:
    start: int
    amount: float
    count: int


def rounds(points: Iterable[tuple[int, float]]) -> list[Round]:
    """Input is chronological. A zero landing still starts the next round."""
    result = []
    for at, same_second in groupby(points, key=itemgetter(0)):
        amounts = [amount for _, amount in same_second]
        batch = Round(at, sum(amounts), len(amounts))
        # Stacked modules sometimes straddle a UTC second. Require two prior
        # batches of the same size and an exact fill, not a blanket 1s tolerance.
        if len(result) >= 3 and at == result[-1].start + 1:
            prev = result[-1]
            if result[-3].count == result[-2].count == prev.count + batch.count:
                result[-1] = Round(prev.start, prev.amount + batch.amount, prev.count + batch.count)
                continue
        result.append(batch)
    return result


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    stop: int  # exclusive
    rate: float


def completed(batches: list[Round]) -> tuple[Span, ...]:
    return tuple(Span(a.start, b.start, a.amount / (b.start - a.start)) for a, b in pairwise(batches))


def clipped(spans: tuple[Span, ...], first: int, last: int) -> tuple[Span, ...]:
    left = bisect_right(spans, first, key=attrgetter("stop"))
    right = bisect_right(spans, last, key=attrgetter("start"))
    return tuple(Span(max(s.start, first), min(s.stop, last + 1), s.rate) for s in spans[left:right])


def mean_rate(spans: Iterable[Span]) -> float | None:
    """Sum concurrent rates, counting the time covered by their union only once."""
    amount = seconds = 0
    end = None
    for s in sorted(spans, key=attrgetter("start")):
        amount += s.rate * (s.stop - s.start)
        left = s.start if end is None else max(s.start, end)
        seconds += max(0, s.stop - left)
        end = max(left, s.stop)
    return amount / seconds if seconds else None


def latest(batches: list[Round], now: int) -> float | None:
    """Live values can only report a completed round, for up to one observed interval."""
    i = bisect_right(batches, now, key=attrgetter("start"))
    if i < 2:
        return None
    prev, current = batches[i - 2], batches[i - 1]
    elapsed = current.start - prev.start
    return prev.amount / elapsed if now - current.start < elapsed else None


class LiveRounds:
    def __init__(self, events: Iterable[Event] = ()):
        tracks: dict[TrackKey, list[tuple[int, float]]] = {}
        self.last: dict[TrackKey, Event] = {}
        for event in events:
            if event.kind in ROUND_KINDS:
                key = track_key(event)
                tracks.setdefault(key, []).append((event.at, event.amount))
                self.last[key] = event
        self.tracks = {key: rounds(points) for key, points in tracks.items()}

    def total(self, kinds, now: int, width: int) -> float | None:
        total = 0.0
        pending = measured = False
        for key, batches in self.tracks.items():
            if key[0] not in kinds:
                continue
            rate = latest(batches, now)
            if rate is None:
                pending |= 0 <= now - batches[0].start < width and (
                    len(batches) == 1 or now < batches[1].start
                )
            else:
                total += rate
                measured = True
        return None if pending and not measured else total
