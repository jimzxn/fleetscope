"""Inclusive raw totals, per-round rates and trailing curves from the same battle."""

from __future__ import annotations

import csv
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import fsum
from operator import attrgetter
from pathlib import Path

from .battles import Battle, aligned_events
from .damage import CLASS_FIELDS, IN_CLASS_FIELDS
from .damage_types import Profile, damage_profile
from .efficiency import ModuleUse
from .engine import AT
from .events import (
    CAP_WEIGHTS,
    DIRECTIONS,
    EW_KINDS,
    REPAIRS_IN,
    REPAIRS_OUT,
    TIME_FMT,
    Event,
    utc,
    weapon_class,
)
from .modules import MODULE_KINDS, ModuleBook, ModuleGroup
from .neutralizers import IncomingNeutUse, NeutUse
from .repairs import RepairUse
from .replay import Replay

NAMES = ("输出", "承伤", "收修", "给修", "净电容", "毁电", "被毁电")
UNITS = ("DPS", "DPS", "HP/s", "HP/s", "GJ/s", "GJ/s", "GJ/s")
ALL_LANES = tuple(range(len(NAMES)))
NET, NEUT, IN_NEUT = 4, 5, 6
CAP_LANES = (NET, NEUT, IN_NEUT)
ROUND_LANES = {2: REPAIRS_IN, 3: REPAIRS_OUT, NEUT: {"neut_out"}, IN_NEUT: {"neut_in"}}
LANES = {
    "hit_out": 0,
    "hit_in": 1,
    **dict.fromkeys(REPAIRS_IN, 2),
    **dict.fromkeys(REPAIRS_OUT, 3),
    **dict.fromkeys(CAP_WEIGHTS, NET),
    "neut_out": NEUT,
}
# Keep the original 20 columns in place for existing spreadsheets.
LEGACY_FIELDS = ("out_damage", "in_damage", "received_hp", "sent_hp", "external_net_gj")


def trailing_rates(prefix: array, start: int, end: int, window: int) -> array:
    # Match snapshot(): include this second, pad the start of a fight with zeros.
    # A selection crops the curve and never restarts its moving average.
    return array("d", ((prefix[i] - prefix[max(0, i - window)]) / window for i in range(start + 1, end + 2)))


@dataclass(frozen=True, slots=True)
class Stats:
    total: float
    mean: float | None
    peak: float
    peak_offset: int
    covered: int = 0


@dataclass(frozen=True, slots=True)
class Interval:
    start: int  # offset from the start of the fight
    end: int
    window: int
    curves: tuple[array, ...]
    stats: tuple[Stats, ...]
    coverage: dict[int, bytearray]
    repair_use: RepairUse
    neut_use: NeutUse
    in_neut_use: IncomingNeutUse
    received_use: ModuleUse
    damage_types: Counter[Profile]

    @property
    def duration(self):
        return self.end - self.start + 1

    def rate_at(self, lane: int, offset: int) -> float | None:
        i = offset - self.start
        if lane in self.coverage and not self.coverage[lane][i]:
            return None
        return self.curves[lane][i]


class Series:
    def __init__(self, replay: Replay, fight: Battle, combined=False):
        self.fight = fight
        self.length = fight.duration
        self.members = aligned_events(replay, fight) if combined else {fight.pilot: fight.events}
        self.events = sorted((e for evs in self.members.values() for e in evs), key=AT)
        self.modules = ModuleBook()
        for owner, events in self.members.items():
            # Aligned pilots can jump during the reference pilot's battle.
            jumps = {}
            for e in events:
                if e.kind not in MODULE_KINDS:
                    continue
                session = replay.event_session(owner, e)
                if session is None:
                    continue
                leg = 0
                if owner != fight.pilot and session.navigation:
                    if id(session) not in jumps:
                        jumps[id(session)] = [nav for nav in session.navigation if nav.origin]
                    edges = jumps[id(session)]
                    leg = bisect_left(edges, e.at, key=AT)
                    if leg < len(edges) and edges[leg].at == e.at:
                        # Log order separates events before/after a same-second jump.
                        rank = next(i for i, item in enumerate(session.between(e.at, e.at)) if item is e)
                        while leg < len(edges) and edges[leg].at == e.at and edges[leg].before <= rank:
                            leg += 1
                self.modules.add(owner, e, session.peaks_for(e.kind), leg)
        self.round_rates = {lane: array("d", [0]) * self.length for lane in ROUND_LANES}
        self.covered = {lane: bytearray(self.length) for lane in ROUND_LANES}
        for kind, spans in self.modules.build_rounds():
            lane = IN_NEUT if kind == "neut_in" else LANES[kind]
            rates, mask = self.round_rates[lane], self.covered[lane]
            for span in spans:
                for i in range(span.start - fight.start, span.stop - fight.start):
                    rates[i] += span.rate
                    mask[i] = 1
        self.marks: dict[int, Counter] = defaultdict(Counter)
        self.prefix = tuple(array("d", [0]) * (self.length + 1) for _ in NAMES)
        self.damage_prefix: dict[str, array] = {}
        self.incoming_prefix: dict[str, array] = {}
        self.type_prefix: dict[Profile, array] = {}
        self.neut_count = array("I", [0]) * (self.length + 1)
        self.in_neut_count = array("I", [0]) * (self.length + 1)
        for e in self.events:
            offset = e.at - fight.start
            if e.kind in LANES:
                self.prefix[LANES[e.kind]][offset + 1] += e.amount * CAP_WEIGHTS.get(e.kind, 1)
                if e.kind in ("hit_out", "hit_in"):
                    damage = self.incoming_prefix if e.kind == "hit_in" else self.damage_prefix
                    name = weapon_class(e.module)
                    if name not in damage:
                        damage[name] = array("d", [0]) * (self.length + 1)
                    damage[name][offset + 1] += e.amount
                    if e.kind == "hit_in" and e.amount:
                        profile = damage_profile(e.module)
                        if profile not in self.type_prefix:
                            self.type_prefix[profile] = array("d", [0]) * (self.length + 1)
                        self.type_prefix[profile][offset + 1] += e.amount
                elif e.kind == "neut_out":
                    self.neut_count[offset + 1] += 1
                elif e.kind == "neut_in":
                    # This loss is already subtracted in NET above. Expose its positive
                    # magnitude on a separate lane without changing the capacitor balance.
                    self.prefix[IN_NEUT][offset + 1] += e.amount
                    self.in_neut_count[offset + 1] += 1
            elif e.kind == "cap_low":
                self.marks[offset]["电容不足"] += 1
            elif e.kind in EW_KINDS:
                self.marks[offset][DIRECTIONS[e.direction] + e.ewar] += 1
        for values in (
            *self.prefix,
            *self.damage_prefix.values(),
            *self.incoming_prefix.values(),
            *self.type_prefix.values(),
            self.neut_count,
            self.in_neut_count,
        ):
            for i in range(1, len(values)):
                values[i] += values[i - 1]

    def round_terms(self, lane: int, offset: int) -> list[tuple[float, int]]:
        """Return actual amounts and durations, combining synchronized modules only."""
        now = self.fight.start + offset
        grouped = Counter()
        for kind in ROUND_LANES[lane]:
            for track in self.modules.tracks.get(kind, {}).values():
                i = bisect_right(track.spans, now, key=attrgetter("start"))
                if i:
                    span = track.spans[i - 1]
                    if now < span.stop:
                        grouped[span.start, span.stop] += span.rate * (span.stop - span.start)
        return [(amount, stop - start) for (start, stop), amount in grouped.items()]

    def damage_totals(self, start: int, end: int, *, incoming=False) -> dict[str, float]:
        """Raw HP per weapon class. A trailing window can start before the fight."""
        prefixes = self.incoming_prefix if incoming else self.damage_prefix
        return {name: values[end + 1] - values[max(0, start)] for name, values in prefixes.items()}

    def damage_curves(self, view: Interval, *, incoming=False) -> dict[str, array]:
        """Compute per-class curves on demand, including the same history as total DPS."""
        left = max(0, view.start - view.window + 1)
        prefixes = self.incoming_prefix if incoming else self.damage_prefix
        return {
            name: trailing_rates(values, view.start, view.end, view.window)
            for name, values in prefixes.items()
            if values[view.end + 1] > values[left]
        }

    def select(self, start=0, end=None, window=10) -> Interval:
        end = self.length - 1 if end is None else end
        if not 0 <= start <= end < self.length or not 1 <= window <= 120:
            raise ValueError("所选区间或平滑窗口超出范围")
        stats, curves = [], []
        n = end - start + 1
        for lane, prefix in enumerate(self.prefix):
            raw = prefix[end + 1] - prefix[start]
            if lane in ROUND_LANES:
                values = self.round_rates[lane][start : end + 1]
                n_covered = self.covered[lane].count(1, start, end + 1)
                mean = fsum(values) / n_covered if n_covered else None
            else:
                values = trailing_rates(prefix, start, end, window)
                n_covered, mean = n, raw / n
            peak = max(values, key=abs)
            offset = start + values.index(peak)
            if lane in ROUND_LANES and n_covered and not peak:
                offset = self.covered[lane].index(1, start, end + 1)
            stats.append(Stats(raw, mean, peak, offset, n_covered))
            curves.append(values)
        return Interval(
            start,
            end,
            window,
            tuple(curves),
            tuple(stats),
            {lane: mask[start : end + 1] for lane, mask in self.covered.items()},
            self.efficiency(start, end),
            self.neut_efficiency(start, end),
            self.neut_efficiency(start, end, incoming=True),
            self.received_efficiency(start, end),
            Counter(
                {
                    name: values[end + 1] - values[start]
                    for name, values in self.type_prefix.items()
                    if values[end + 1] > values[start]
                }
            ),
        )

    def received_efficiency(self, start: int, end: int) -> ModuleUse:
        a, b = self.fight.start + max(0, start), self.fight.start + end
        return ModuleUse.combine(use for _, use in self.modules.measures(REPAIRS_IN, a, b))

    def efficiency(self, start: int, end: int) -> RepairUse:
        a, b = self.fight.start + max(0, start), self.fight.start + end
        return RepairUse.combine(use for _, use in self.modules.measures(REPAIRS_OUT, a, b))

    def neut_efficiency(self, start: int, end: int, *, incoming=False) -> NeutUse:
        a, b = self.fight.start + max(0, start), self.fight.start + end
        cls = IncomingNeutUse if incoming else NeutUse
        kind = "neut_in" if incoming else "neut_out"
        return cls.combine(use for _, use in self.modules.measures({kind}, a, b))

    def module_groups(
        self, interval: Interval, kinds, *, by_module=True, include_covered=False
    ) -> list[ModuleGroup]:
        first, last = self.fight.start + interval.start, self.fight.start + interval.end
        return self.modules.groups(kinds, first, last, by_module=by_module, include_covered=include_covered)

    def neut_breakdown(
        self, interval: Interval, *, by_module=False, incoming=False
    ) -> list[tuple[str, NeutUse]]:
        kind = "neut_in" if incoming else "neut_out"
        return [(g.name, g.use) for g in self.module_groups(interval, {kind}, by_module=by_module)]

    def between(self, interval: Interval) -> list[Event]:
        first = bisect_left(self.events, self.fight.start + interval.start, key=AT)
        last = bisect_right(self.events, self.fight.start + interval.end, key=AT)
        return self.events[first:last]

    def breakdown(self, interval: Interval, lane: int, *, by_module=False) -> list[tuple[str, int, float]]:
        if lane in (NEUT, IN_NEUT):
            return [
                (name, v.attempts, v.actual)
                for name, v in self.neut_breakdown(interval, by_module=by_module, incoming=lane == IN_NEUT)
            ]
        counts, amounts = Counter(), Counter()
        for e in self.between(interval):
            if LANES.get(e.kind) != lane:
                continue
            name = (e.module or "未知模块") if by_module else (e.who or "未知对象")
            counts[name] += 1
            amounts[name] += e.amount * CAP_WEIGHTS.get(e.kind, 1)
        return [
            (name, counts[name], amt) for name, amt in sorted(amounts.items(), key=lambda item: -abs(item[1]))
        ]

    def write_csv(self, path: Path, interval: Interval):
        """No Listener names, ship names, paths, or chat. UTF-8 BOM for Excel."""

        def rate(lane, offset):
            value = interval.rate_at(lane, offset)
            return round(value, 6) if value is not None else ""

        with path.open("w", encoding="utf-8-sig", newline="") as output:
            writer = csv.writer(output)
            writer.writerow(
                [
                    "utc",
                    "offset_s",
                    "pilots",
                    "smoothing_s",
                    *LEGACY_FIELDS,
                    *(name + "_per_s" for name in LEGACY_FIELDS),
                    "ewar_count",
                    "low_cap_count",
                    "window_rep_attempts",
                    "window_rep_zero",
                    "window_rep_reference_hp",
                    "window_rep_efficiency_pct",
                    "out_neut_gj",
                    "out_neut_gj_per_s",
                    "out_neut_count",
                    *CLASS_FIELDS.values(),
                    *(name + "_per_s" for name in CLASS_FIELDS.values()),
                    *IN_CLASS_FIELDS.values(),
                    *(name + "_per_s" for name in IN_CLASS_FIELDS.values()),
                    "window_neut_attempts",
                    "window_neut_zero",
                    "window_neut_reference_gj",
                    "window_neut_efficiency_pct",
                    "in_neut_gj",
                    "in_neut_gj_per_s",
                    "in_neut_count",
                    "window_in_neut_attempts",
                    "window_in_neut_zero",
                    "window_in_neut_reference_gj",
                    "window_in_neut_efficiency_pct",
                ]
            )
            for i in range(interval.start, interval.end + 1):
                marks = self.marks.get(i, {})
                low = marks.get("电容不足", 0)
                use = self.efficiency(i - interval.window + 1, i)
                neut = self.neut_efficiency(i - interval.window + 1, i)
                received_neut = self.neut_efficiency(i - interval.window + 1, i, incoming=True)
                raw = self.damage_totals(i, i)
                trailing = self.damage_totals(i - interval.window + 1, i)
                received = self.damage_totals(i, i, incoming=True)
                incoming = self.damage_totals(i - interval.window + 1, i, incoming=True)
                writer.writerow(
                    [
                        utc(self.fight.start + i, TIME_FMT),
                        i,
                        len(self.members),
                        interval.window,
                        *(round(p[i + 1] - p[i], 6) for p in self.prefix[: len(LEGACY_FIELDS)]),
                        *(rate(j, i) for j in range(len(LEGACY_FIELDS))),
                        sum(marks.values()) - low,
                        low,
                        use.attempts,
                        use.zeros,
                        round(use.possible, 6) if use.percent is not None else "",
                        round(use.percent, 6) if use.percent is not None else "",
                        round(self.prefix[NEUT][i + 1] - self.prefix[NEUT][i], 6),
                        rate(NEUT, i),
                        self.neut_count[i + 1] - self.neut_count[i],
                        *(round(raw.get(name, 0), 6) for name in CLASS_FIELDS),
                        *(round(trailing.get(name, 0) / interval.window, 6) for name in CLASS_FIELDS),
                        *(round(received.get(name, 0), 6) for name in IN_CLASS_FIELDS),
                        *(round(incoming.get(name, 0) / interval.window, 6) for name in IN_CLASS_FIELDS),
                        neut.attempts,
                        neut.zeros,
                        round(neut.possible, 6) if neut.percent is not None else "",
                        round(neut.percent, 6) if neut.percent is not None else "",
                        round(self.prefix[IN_NEUT][i + 1] - self.prefix[IN_NEUT][i], 6),
                        rate(IN_NEUT, i),
                        self.in_neut_count[i + 1] - self.in_neut_count[i],
                        received_neut.attempts,
                        received_neut.zeros,
                        round(received_neut.possible, 6) if received_neut.percent is not None else "",
                        round(received_neut.percent, 6) if received_neut.percent is not None else "",
                    ]
                )
