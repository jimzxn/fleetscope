"""Bidirectional module and counterpart breakdowns for selected intervals and snapshots."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .efficiency import ModuleIndex, ModulePeaks, ModuleUse, module_key, normalized_module
from .events import CAP_LABELS, CAP_WEIGHTS, DIRECTIONS, ELECTRONIC, EW_KINDS, REPAIRS_IN, REPAIRS_OUT, Event
from .rounds import ROUND_KINDS, Span, clipped, completed, mean_rate, rounds

if TYPE_CHECKING:
    from .engine import Snapshot


CAP_MODULES = frozenset(k for k in CAP_LABELS if not k.endswith("_other"))
EW_MODULES = frozenset(k for k in EW_KINDS if not k.endswith("_seen"))
MODULE_KINDS = CAP_MODULES | REPAIRS_IN | REPAIRS_OUT | EW_MODULES
EFFECTS = {
    **CAP_LABELS,
    "neut_in": "被毁电",
    "neut_out": "毁电",
    "armor_in": "收到甲修",
    "shield_in": "收到盾修",
    "armor_out": "对外甲修",
    "shield_out": "对外盾修",
    **{k: DIRECTIONS[k.split("_")[1]] + ELECTRONIC[k.split("_")[0]] for k in EW_MODULES},
}


@dataclass(frozen=True, slots=True)
class ModulePart:
    owner: str
    kind: str
    module: str
    peer: str
    hull: str
    use: ModuleUse
    spans: tuple[Span, ...] = ()

    @property
    def module_id(self):
        return self.kind, normalized_module(self.module)


@dataclass(frozen=True, slots=True)
class ModuleGroup:
    """Keep the source records of a row. Reversing the grouping never widens its scope."""

    parts: tuple[ModulePart, ...]
    by_module: bool
    use: ModuleUse

    @property
    def first(self):
        return self.parts[0]

    @property
    def name(self):
        if self.by_module:
            return self.first.module or "未知模块"
        return (self.first.peer or "未知对象") + (" · " + self.first.hull if self.first.hull else "")

    @property
    def net(self):
        return sum(p.use.actual * CAP_WEIGHTS.get(p.kind, 0) for p in self.parts)

    def rate(self, duration: int) -> float | None:
        if self.first.kind in ROUND_KINDS:
            return mean_rate(s for p in self.parts for s in p.spans)
        return self.use.actual / duration

    def details(self, owner: str | None = None) -> list[ModuleGroup]:
        parts = (p for p in self.parts if owner is None or owner == p.owner)
        return group_parts(parts, by_module=not self.by_module)


def group_parts(parts: Iterable[ModulePart], *, by_module: bool) -> list[ModuleGroup]:
    buckets = defaultdict(list)
    for part in parts:
        key = part.module_id if by_module else (part.peer, part.hull)
        buckets[key].append(part)
    rows = []
    for batch in buckets.values():
        use_type = type(batch[0].use)
        if any(type(p.use) is not use_type for p in batch):
            use_type = ModuleUse
        rows.append(ModuleGroup(tuple(batch), by_module, use_type.combine(p.use for p in batch)))
    return sorted(rows, key=lambda g: (-g.use.actual, -g.use.attempts, g.name, g.first.kind))


@dataclass(slots=True)
class ModuleTrack:
    owner: str
    event: Event
    index: ModuleIndex
    spans: tuple[Span, ...] = ()


class ModuleBook:
    """Prefix indexes retain target detail while sharing the correct calibration history."""

    def __init__(self):
        self.tracks: dict[str, dict[tuple, ModuleTrack]] = defaultdict(dict)

    def add(self, owner: str, event: Event, peaks: ModulePeaks, leg=0):
        key = module_key(event)
        tracks = self.tracks[event.kind]
        ident = owner, peaks, key[1], event.peer, event.hull, leg
        if ident not in tracks:
            tracks[ident] = ModuleTrack(owner, event, ModuleIndex(peaks, key))
        tracks[ident].index.add(event)

    def build_rounds(self):
        """Close each round only once, after the full battle has been indexed."""
        for kind, tracks in self.tracks.items():
            if kind not in ROUND_KINDS:
                continue
            for track in tracks.values():
                index = track.index
                points = ((at, index.amounts[i + 1] - index.amounts[i]) for i, at in enumerate(index.times))
                track.spans = completed(rounds(points))
                yield kind, track.spans

    def measures(self, kinds, first: int, last: int):
        for kind in sorted(kinds):
            for track in self.tracks.get(kind, {}).values():
                index = track.index
                if index.times[0] <= last and index.times[-1] >= first:
                    use = index.measure(first, last)
                    if use.attempts:
                        yield track, use

    def groups(
        self,
        kinds,
        first: int,
        last: int,
        *,
        by_module=True,
        include_covered=False,
        sample: Snapshot | None = None,
    ) -> list[ModuleGroup]:
        parts = []
        for kind in sorted(kinds):
            for track in self.tracks.get(kind, {}).values():
                e = track.event
                use = track.index.measure(first, last)
                spans = clipped(track.spans, first, last)
                if sample and kind in ROUND_KINDS:
                    # Every live rate refers to the same instant, even if the
                    # underlying modules have different activation periods.
                    rate = sample.round_rate(e)
                    spans = (Span(last, last + 1, rate),) if rate is not None else ()
                if use.attempts or (include_covered and spans):
                    parts.append(ModulePart(track.owner, kind, e.module.strip(), e.peer, e.hull, use, spans))
        return group_parts(parts, by_module=by_module)


def snapshot_group(sample: Snapshot, kind: str, module: str, width: int) -> ModuleGroup | None:
    """Freeze an inspector row at click time using its exact event family and module."""
    if not sample.session or kind not in MODULE_KINDS:
        return None
    book = ModuleBook()
    normalized = normalized_module(module)
    source = sample.history(width) if kind in EW_MODULES else sample.module_events()
    for event in source:
        if event.kind == kind and normalized_module(event.module) == normalized:
            book.add(sample.pilot, event, sample.session.peaks_for(kind))
    groups = book.groups({kind}, sample.now - width + 1, sample.now, sample=sample, include_covered=True)
    return groups[0] if groups else None
