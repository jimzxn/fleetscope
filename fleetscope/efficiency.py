"""Causal per-session high-water marks for remote modules."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from operator import itemgetter
from typing import Self

from .events import REPAIRS_IN, Event

ModuleKey = tuple[str, str] | tuple[str, str, str, str]


def normalized_module(module: str) -> str:
    return " ".join(module.casefold().split())


def module_key(event: Event) -> ModuleKey:
    name = normalized_module(event.module)
    # Outgoing modules follow the operator across targets. Incoming modules
    # belong to different operators, even when two ships use the same item.
    if event.direction == "in":
        return event.kind, name, event.peer, event.hull
    return event.kind, name


@dataclass(frozen=True, slots=True)
class ModuleUse:
    actual: float = 0
    possible: float = 0
    attempts: int = 0
    zeros: int = 0
    uncalibrated: int = 0

    @property
    def percent(self) -> float | None:
        if not self.possible or self.uncalibrated:
            return None
        return min(100.0, 100 * self.actual / self.possible)

    def label(self, digits=1) -> str:
        return "—" if self.percent is None else f"{self.percent:.{digits}f}%"

    @property
    def efficiency(self) -> str:
        return "待标定" if self.uncalibrated else self.label(2)

    @classmethod
    def combine(cls, uses: Iterable[ModuleUse]) -> Self:
        actual = possible = 0.0
        attempts = zeros = unknown = 0
        for u in uses:
            actual += u.actual
            possible += u.possible
            attempts += u.attempts
            zeros += u.zeros
            unknown += u.uncalibrated
        return cls(actual, possible, attempts, zeros, unknown)

    def __add__(self, other: Self) -> Self:
        if type(other) is not type(self):
            return NotImplemented
        return type(self)(
            self.actual + other.actual,
            self.possible + other.possible,
            self.attempts + other.attempts,
            self.zeros + other.zeros,
            self.uncalibrated + other.uncalibrated,
        )


class ModulePeaks:
    """Sparse high-water marks survive tail trimming. A seek never sees a future record."""

    kinds: frozenset[str]
    use_type: type[ModuleUse]
    require_module = False

    def __init__(self):
        self.history: dict[ModuleKey, list[tuple[int, float]]] = {}

    def observe(self, event: Event):
        if event.kind not in self.kinds or event.amount <= 0:
            return
        key = module_key(event)
        if self.require_module and not key[1]:
            return
        if event.direction == "in" and event.peer in ("", "未知对象"):
            return
        points = self.history.setdefault(key, [])
        i = bisect_right(points, event.at, key=itemgetter(0))
        if i and points[i - 1][1] >= event.amount:
            return
        if i and points[i - 1][0] == event.at:
            i -= 1
        # A late larger hit can supersede several subsequent record highs.
        j = bisect_right(points, event.amount, lo=i, key=itemgetter(1))
        points[i:j] = [(event.at, event.amount)]

    def peak(self, key: ModuleKey, at: int) -> float:
        points = self.history.get(key, ())
        i = bisect_right(points, at, key=itemgetter(0))
        return points[i - 1][1] if i else 0

    def measure(self, events: Iterable[Event], at: int) -> ModuleUse:
        actual = possible = 0.0
        attempts = zeros = unknown = 0
        for e in events:
            if e.kind not in self.kinds or e.at > at:
                continue
            peak = self.peak(module_key(e), at)
            attempts += 1
            zeros += not e.amount
            unknown += not peak
            actual += e.amount
            possible += peak
        return self.use_type(actual, possible, attempts, zeros, unknown)


class SupportPeaks(ModulePeaks):
    kinds = frozenset(REPAIRS_IN | {"transfer_in", "transfer_out", "drain_in", "drain_out"})
    use_type = ModuleUse
    require_module = True


class ModuleIndex:
    """One per owner, session and module, for repeated range queries without rescanning events."""

    def __init__(self, peaks: ModulePeaks, key: ModuleKey):
        self.peaks = peaks
        self.key = key
        self.times: list[int] = []
        self.amounts = [0.0]
        self.zeros = [0]

    def add(self, e: Event):
        self.times.append(e.at)
        self.amounts.append(self.amounts[-1] + e.amount)
        self.zeros.append(self.zeros[-1] + (e.amount == 0))

    def measure(self, first: int, last: int) -> ModuleUse:
        a, b = bisect_left(self.times, first), bisect_right(self.times, last)
        n = b - a
        peak = self.peaks.peak(self.key, last)
        return self.peaks.use_type(
            self.amounts[b] - self.amounts[a], peak * n, n, self.zeros[b] - self.zeros[a], 0 if peak else n
        )
