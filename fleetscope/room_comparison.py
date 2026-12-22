"""Sparse per-pilot curves on the absolute UTC clock of a recorded room."""

from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from itertools import pairwise

from .battles import Battle
from .events import CAP_WEIGHTS
from .modules import ModuleBook
from .replay import Replay
from .trends import ALL_LANES, IN_NEUT, LANES, NET, ROUND_LANES


def _check(cancel):
    if cancel():
        raise ValueError("已取消")


class _Lane:
    """Constant-rate runs with explicit breaks and a separate index of raw landings."""

    def __init__(self):
        self.starts = array("q")
        self.ends = array("q")
        self.rates = array("d")
        self.breaks = bytearray()
        self.ticks = array("q")
        self.prefix = array("d", [0])
        self.offsets = array("I")
        self.fight_prefix = array("d", [0])

    def _run(self, first, last, rate, new_fight):
        separate = new_fight or not self.ends or self.ends[-1] + 1 != first
        if not separate and self.rates[-1] == rate:
            self.ends[-1] = last
        else:
            self.starts.append(first)
            self.ends.append(last)
            self.rates.append(rate)
            self.breaks.append(separate)

    def index(self, amounts):
        if not amounts:
            return
        # Restart the prefix like Series so a previous battle's large total
        # cannot round away fractional GJ in a later one.
        self.offsets.append(len(self.ticks))
        subtotal = 0.0
        for at, amount in amounts.items():
            self.ticks.append(at)
            subtotal += amount
            self.prefix.append(subtotal)
        self.fight_prefix.append(self.fight_prefix[-1] + subtotal)

    def trailing(self, fight, amounts, window, cancel):
        # Series pads the start of *each battle* with zeros. The average can
        # change only when an event enters the window or ages out of it.
        if not amounts:
            self._run(fight.start, fight.end, 0.0, True)
            return
        offset = self.offsets[-1]
        times = self.ticks[offset:]
        prefix = self.prefix[offset:]
        prefix[0] = 0.0
        edges = {fight.start, fight.end + 1}
        for at in times:
            edges.add(at)
            if at + window <= fight.end:
                edges.add(at + window)
        for i, (at, stop) in enumerate(pairwise(sorted(edges))):
            if i and i % 2048 == 0:
                _check(cancel)
            value = (prefix[bisect_right(times, at)] - prefix[bisect_right(times, at - window)]) / window
            self._run(at, stop - 1, value, i == 0)

    def rounds(self, amounts, modules, cancel):
        # ModuleBook performs the same stacked-module grouping, zero handling
        # and round closure as Series. Between landing seconds the set of
        # completed rounds cannot change. Sum them in the original track order.
        times = list(amounts)
        offsets = {at: i for i, at in enumerate(times)}
        rates = array("d", [0]) * len(times)
        covered = bytearray(len(times))
        work = 0
        for track, (_, spans) in enumerate(modules.build_rounds()):
            if track % 512 == 0:
                _check(cancel)
            for span in spans:
                first, stop = offsets[span.start], offsets[span.stop]
                work += stop - first
                if work >= 65536:
                    _check(cancel)
                    work = 0
                for i in range(first, stop):
                    rates[i] += span.rate
                    covered[i] = 1
        new_fight = True
        for i, (at, stop) in enumerate(pairwise(times)):
            if covered[i]:
                self._run(at, stop - 1, rates[i], new_fight)
                new_fight = False

    def value(self, at):
        i = bisect_right(self.starts, at) - 1
        return self.rates[i] if i >= 0 and at <= self.ends[i] else None

    def paths(self, start, end):
        path = []
        for i in range(bisect_left(self.ends, start), bisect_right(self.starts, end)):
            if path and self.breaks[i]:
                yield path
                path = []
            first, last = max(start, self.starts[i]), min(end, self.ends[i])
            path.append((first, self.rates[i]))
            if first < last:
                path.append((last, self.rates[i]))
        if path:
            yield path

    def total(self, start, end):
        left, right = bisect_left(self.ticks, start), bisect_right(self.ticks, end)
        if left == right:
            return 0.0
        first = bisect_right(self.offsets, left) - 1
        last = bisect_left(self.offsets, right) - 1
        before = self.prefix[left] if left > self.offsets[first] else 0.0
        if first == last:
            return self.prefix[right] - before
        # A multi-battle selection has two partial battles and zero or more whole ones.
        head = self.prefix[self.offsets[first + 1]] - before
        middle = self.fight_prefix[last] - self.fight_prefix[first + 1]
        return head + middle + self.prefix[right]


class Comparison:
    """Compare personal battles without extending any pilot into another's gaps."""

    def __init__(
        self,
        replay: Replay,
        fights: Iterable[Battle],
        window: int,
        cancel: Callable[[], bool] = lambda: False,
    ):
        if not 1 <= window <= 120:
            raise ValueError("平滑窗口超出范围")
        _check(cancel)
        ordered = sorted(fights, key=lambda fight: (fight.start, fight.end))
        if not ordered:
            raise ValueError("没有可比较的战斗片段")
        self.first = ordered[0].start
        self.last = max(f.end for f in ordered)
        self.window = window
        self.pilots = tuple(sorted({f.pilot for f in ordered}, key=lambda p: (p.casefold(), p)))
        self._curves = {pilot: {lane: _Lane() for lane in ALL_LANES} for pilot in self.pilots}
        for fight in ordered:
            _check(cancel)
            curves = self._curves[fight.pilot]
            amounts = {lane: defaultdict(float) for lane in ALL_LANES}
            modules = defaultdict(ModuleBook)
            for i, event in enumerate(fight.events):
                if i and i % 1024 == 0:
                    _check(cancel)
                lane = LANES.get(event.kind)
                if lane is None:
                    continue
                amounts[lane][event.at] += event.amount * CAP_WEIGHTS.get(event.kind, 1)
                if event.kind == "neut_in":
                    # NET already includes this loss. Only the separate, positive
                    # incoming neutralization lane uses completed module rounds.
                    lane = IN_NEUT
                    amounts[lane][event.at] += event.amount
                if lane in ROUND_LANES:
                    session = replay.event_session(fight.pilot, event)
                    if session is not None:
                        modules[lane].add(fight.pilot, event, session.peaks_for(event.kind))
            for lane, values in amounts.items():
                curves[lane].index(values)
                if lane not in ROUND_LANES:
                    curves[lane].trailing(fight, values, window, cancel)
                elif lane in modules:
                    curves[lane].rounds(values, modules[lane], cancel)

    def value(self, pilot: str, lane: int, at: int) -> float | None:
        if pilot not in self._curves:
            return None
        return self._curves[pilot][lane].value(at)

    def paths(self, pilot: str, lane: int, start: int, end: int) -> Iterator[list[tuple[int, float]]]:
        """Crop to an inclusive selection. A lone covered second is a one-point path."""
        if pilot in self._curves and start <= end:
            yield from self._curves[pilot][lane].paths(start, end)

    def peak(self, pilot: str, lane: int, start: int, end: int) -> float | None:
        """Scale a shared axis without materializing all pilots' coordinate pairs."""
        if pilot not in self._curves or start > end:
            return None
        curve = self._curves[pilot][lane]
        left, right = bisect_left(curve.ends, start), bisect_right(curve.starts, end)
        values = curve.rates[left:right]
        return max(map(abs, values) if lane == NET else values, default=None)

    def total(self, pilot: str, lane: int, start: int, end: int) -> float | None:
        """Include the final landing even when it cannot yet define a round rate."""
        if pilot not in self._curves or start > end:
            return None
        curves = self._curves[pilot]
        # Damage covers every second of a fight, including fights with no hits.
        coverage = curves[0]
        i = bisect_left(coverage.ends, start)
        if i == len(coverage.ends) or coverage.starts[i] > end:
            return None
        return curves[lane].total(start, end)
