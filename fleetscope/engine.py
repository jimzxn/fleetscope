"""Independent per-Listener time series shared by real-time and replay."""

from __future__ import annotations

from bisect import bisect_left, bisect_right, insort_right
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field, replace
from operator import attrgetter
from pathlib import Path

from .damage_types import Profile, damage_profile
from .efficiency import ModulePeaks, SupportPeaks
from .events import CAP_WEIGHTS, EW_KINDS, REPAIRS_IN, REPAIRS_OUT, Event, Header, Record, Transit
from .neutralizers import IncomingNeutPeaks, IncomingNeutUse, NeutPeaks, NeutUse
from .profiles import Pilot
from .reader import Batch
from .repairs import RepairPeaks, RepairUse
from .rounds import ROUND_KINDS, LiveRounds, latest, track_key

AT = attrgetter("at")
HISTORY = 300
KEEP = HISTORY + 90
IDLE = 120
ALERT_AGE = 6


@dataclass(slots=True)
class Session:
    header: Header
    path: Path
    generation: int = 0
    events: list[Event] = field(default_factory=list)
    pulses: list[int] = field(default_factory=list)
    issues: Counter = field(default_factory=Counter)
    lines: int = 0
    combat: int = 0
    last: int = 0
    error: str = ""
    covered: int = 0
    partial: bool = False
    recent_alerts: dict[str, int] = field(default_factory=dict)
    fresh_cap: int = 0
    last_observed: float = 0
    last_file_delay: float | None = None
    read_delays: deque[float] = field(default_factory=lambda: deque(maxlen=256))
    navigation: list[Transit] = field(default_factory=list)
    repair_peaks: RepairPeaks = field(default_factory=RepairPeaks, init=False, repr=False)
    neut_peaks: NeutPeaks = field(default_factory=NeutPeaks, init=False, repr=False)
    in_neut_peaks: IncomingNeutPeaks = field(default_factory=IncomingNeutPeaks, init=False, repr=False)
    support_peaks: SupportPeaks = field(default_factory=SupportPeaks, init=False, repr=False)

    def __post_init__(self):
        self.covered = self.header.start
        for e in self.events:
            self.peaks_for(e.kind).observe(e)

    def peaks_for(self, kind: str) -> ModulePeaks:
        if kind in REPAIRS_OUT:
            return self.repair_peaks
        if kind == "neut_out":
            return self.neut_peaks
        if kind == "neut_in":
            return self.in_neut_peaks
        return self.support_peaks

    @property
    def pilot(self):
        return self.header.pilot

    def append(self, r: Record, observed: float | None = None, live: bool = False):
        self.lines += 1
        self.combat += int(r.channel == "combat")
        if r.issue:
            self.issues[r.issue] += 1
        if r.at < self.header.start - 5:
            self.issues["早于会话时间"] += 1
            return
        if observed is not None and r.at > observed + 15:
            self.issues["超前于系统时间"] += 1
            return
        if r.at >= self.last:
            self.last = r.at
            if observed is not None and live:
                self.last_observed = observed
                self.last_file_delay = observed - r.at
        if not self.pulses or self.pulses[-1] < r.at:
            self.pulses.append(r.at)
        elif self.pulses[-1] > r.at:
            insort_right(self.pulses, r.at)
        if r.transit:
            before = bisect_right(self.events, r.at, key=AT) - bisect_left(self.events, r.at, key=AT)
            insort_right(self.navigation, replace(r.transit, before=before), key=AT)
        ev = r.event
        if not ev:
            return
        self.peaks_for(ev.kind).observe(ev)
        if self.events and ev.at < self.events[-1].at:
            insort_right(self.events, ev, key=AT)
        else:
            self.events.append(ev)
        if live and observed is not None and -1 <= observed - ev.at <= ALERT_AGE:
            if ev.kind in EW_KINDS and ev.direction == "in" or ev.kind == "cap_low":
                self.recent_alerts[ev.kind] = max(ev.at, self.recent_alerts.get(ev.kind, 0))
            if ev.kind in CAP_WEIGHTS and ev.amount > 0:
                self.fresh_cap = max(self.fresh_cap, ev.at)

    def trim(self, now: int):
        lower = now - KEEP
        if self.events and self.events[0].at < lower:
            del self.events[: bisect_left(self.events, lower, key=AT)]
        if self.navigation and self.navigation[0].at < lower:
            del self.navigation[: bisect_left(self.navigation, lower, key=AT)]
        if len(self.pulses) > 1 and self.pulses[0] < lower:
            del self.pulses[: max(0, bisect_left(self.pulses, lower) - 1)]
        self.recent_alerts = {k: v for k, v in self.recent_alerts.items() if v >= now - ALERT_AGE}

    def between(self, start: int, end: int) -> list[Event]:
        if start > end:
            return []
        return self.events[bisect_left(self.events, start, key=AT) : bisect_right(self.events, end, key=AT)]

    def last_at(self, now: int) -> int:
        i = bisect_right(self.pulses, now)
        return self.pulses[i - 1] if i else 0

    def round_history(self, lower: int, now: int) -> LiveRounds:
        # A heavy neutralizer's interval can easily exceed the entire UI window.
        start = max(lower, now - KEEP)
        first = bisect_left(self.events, start, key=AT)
        for nav in reversed(self.navigation):
            if nav.at < start:
                break
            if nav.at <= now and nav.origin:
                first = bisect_left(self.events, nav.at, key=AT) + nav.before
                break
        return LiveRounds(self.events[first : bisect_right(self.events, now, key=AT)])


class LiveFleet:
    def __init__(self):
        self.sessions: dict[str, Session] = {}
        self.last_batch = Batch()
        self.last_trim = 0
        self.since = 0
        self.last_read = 0.0

    def apply(self, batch: Batch):
        now = int(batch.sampled)
        if not self.since:
            self.since = now
        self.last_batch = batch
        for c in batch.changes:
            key = c.header.pilot
            old = self.sessions.get(key)
            if old and (c.header.start, c.generation) < (old.header.start, old.generation):
                continue
            if not old or (old.path, old.generation) != (c.path, c.generation):
                old = Session(c.header, c.path, c.generation)
                self.sessions[key] = old
            if c.error:
                old.error = c.error
                old.recent_alerts.clear()
                old.fresh_cap = 0
                continue
            if c.gap or c.discarded or old.error:
                old.covered = max(now, old.covered)
                old.recent_alerts.clear()
                old.fresh_cap = 0
            old.error = ""
            if c.discarded:
                old.issues["损坏或过长行"] += c.discarded
            if c.partial:
                old.partial = True
                old.covered = max(old.covered, c.records[0].at + 1 if c.records else now)
            previous_sample = old.last_observed
            for r in c.records:
                old.append(
                    r,
                    c.observed if c.observed is not None else batch.sampled,
                    live=c.live and r.at >= self.since,
                )
            if old.last_observed != previous_sample and old.last_file_delay is not None:
                old.read_delays.append(old.last_file_delay)
            if c.records:
                self.last_read = batch.sampled
        if now != self.last_trim:
            for s in self.sessions.values():
                s.trim(now)
            self.last_trim = now


@dataclass(slots=True)
class Snapshot:
    pilot: str
    now: int
    width: int
    session: Session | None = None
    enabled: bool = False
    reason: str = ""
    last: int = 0
    coverage: int = 0
    lower: int = 0
    events: list[Event] = field(default_factory=list)
    ew: list[Event] = field(default_factory=list)
    sums: Counter = field(default_factory=Counter)
    damage_types: Counter[Profile] = field(default_factory=Counter)
    net: float = 0
    rep_out: float | None = 0
    rep_in: float | None = 0
    neut_out: float | None = 0
    neut_in: float | None = 0
    rounds: LiveRounds = field(default_factory=LiveRounds)
    repair_use: RepairUse = field(default_factory=RepairUse)
    neut_use: NeutUse = field(default_factory=NeutUse)
    in_neut_use: IncomingNeutUse = field(default_factory=IncomingNeutUse)
    dps: float = 0
    incoming: float = 0
    apply: float | None = None
    margin: float | None = None
    alert: str = ""

    @property
    def efficiency(self):
        return self.repair_use.percent

    @property
    def last_ew(self) -> Event | None:
        return next((e for e in self.ew if e.direction == "in"), self.ew[0] if self.ew else None)

    def history(self, seconds=HISTORY) -> list[Event]:
        if not self.session:
            return []
        return self.session.between(self.now - seconds + 1, self.now)

    def round_rate(self, event: Event) -> float | None:
        batches = self.rounds.tracks.get(track_key(event), [])
        if len(batches) == 1 and self.now - batches[0].start < self.width:
            return None
        return latest(batches, self.now) or 0.0

    def module_events(self) -> list[Event]:
        """Keep a row visible while its last rate outlives the raw statistics window."""
        return self.events + [
            e
            for key, e in self.rounds.last.items()
            if self.now - e.at >= self.width and latest(self.rounds.tracks[key], self.now) is not None
        ]

    def series(self, keys: dict[str, int], seconds=40, span: int = 1) -> list[float | None]:
        """Sample the displayed rates once per second. Missing coverage stays blank."""
        lower = self.now - seconds - span + 2
        by_second = [0.0] * (seconds + span - 1)
        if not self.session or not self.enabled:
            return [None] * seconds
        if keys and keys.keys() <= ROUND_KINDS and all(v == 1 for v in keys.values()):
            return [
                self.rounds.total(keys, at, self.width) if at >= self.lower else None
                for at in range(self.now - seconds + 1, self.now + 1)
            ]
        for ev in self.session.between(max(self.lower, lower), self.now):
            by_second[ev.at - lower] += ev.amount * keys.get(ev.kind, 0)
        accum = 0.0
        out = []
        for i, v in enumerate(by_second):
            accum += v
            if i >= span:
                accum -= by_second[i - span]
            if i >= span - 1:
                out.append(accum / span if lower + i >= self.lower else None)
        return out


def snapshot(
    key: str,
    session: Session | None,
    pilot: Pilot,
    now: int,
    width: int,
    *,
    live: bool = True,
    alerts: bool = True,
    cutoff: int = 0,
    directory_error: str = "",
) -> Snapshot:
    s = Snapshot(key, now, width, session)
    if directory_error or (session and session.error):
        s.reason = "日志异常"
        return s
    if not session or now < session.header.start:
        s.reason = "等待日志" if live else "尚未开始"
        return s
    s.last = session.last_at(now)
    if not s.last and live:
        s.reason = "检查时钟" if session.last > now + 2 or session.issues["超前于系统时间"] else "等待写入"
        return s
    if live and now - s.last > IDLE:
        s.reason = "日志静默"
        return s
    if not live and session.last and now > session.last + width:
        s.reason = "会话已结束"
        return s
    s.enabled = True
    s.lower = max(session.covered, cutoff)
    s.coverage = max(0, now - s.lower + 1)
    current = now - width + 1
    s.events = session.between(max(current, s.lower), now)
    s.ew = [
        e
        for e in reversed(session.between(max(current, session.covered), now))
        if e.kind in EW_KINDS and e.direction != "seen"
    ]
    for e in s.events:
        s.sums[e.kind] += e.amount
        if e.kind == "hit_in" and e.amount:
            s.damage_types[damage_profile(e.module)] += e.amount
    s.net = sum(s.sums[k] * weight for k, weight in CAP_WEIGHTS.items()) / width
    s.rounds = session.round_history(s.lower, now)
    s.rep_out = s.rounds.total(REPAIRS_OUT, now, width)
    s.rep_in = s.rounds.total(REPAIRS_IN, now, width)
    s.neut_out = s.rounds.total({"neut_out"}, now, width)
    s.neut_in = s.rounds.total({"neut_in"}, now, width)
    s.repair_use = session.repair_peaks.measure(s.events, now)
    s.neut_use = session.neut_peaks.measure(s.events, now)
    s.in_neut_use = session.in_neut_peaks.measure(s.events, now)
    s.dps = s.sums["hit_out"] / width
    s.incoming = s.sums["hit_in"] / width
    fit = pilot.fit
    if fit and s.coverage >= width:
        if fit.paper:
            s.apply = s.dps * 100 / fit.paper
        s.margin = fit.reserve(pilot.mode, s.net)
    if live and alerts:
        for kind, at in sorted(session.recent_alerts.items(), key=lambda it: -it[1]):
            if 0 <= now - at < min(ALERT_AGE, width):
                s.alert = "电容不足" if kind == "cap_low" else "受电子战"
                break
        if not s.alert and s.margin is not None and s.margin < 0 and 0 <= now - session.fresh_cap < width:
            s.alert = "余量为负"
    return s


def matched_repairs(sessions: list[Session]) -> Counter:
    """One-to-one cross-check only. This must never feed either pilot's statistics."""
    incoming = defaultdict(deque)
    outgoing = []
    for s in sessions:
        for e in s.events:
            if e.kind in REPAIRS_IN:
                incoming[(e.peer, s.pilot, e.kind.split("_")[0], e.module, e.amount)].append(e.at)
            if e.kind in REPAIRS_OUT:
                outgoing.append((e.at, (s.pilot, e.peer, e.kind.split("_")[0], e.module, e.amount)))
    counts = Counter()
    for key in incoming:
        incoming[key] = deque(sorted(incoming[key]))
    for at, key in sorted(outgoing):
        times = incoming.get(key)
        if not times:
            continue
        while times and times[0] < at - 1:
            times.popleft()
        if times and times[0] <= at + 1:
            counts[times.popleft() - at] += 1
    return counts
