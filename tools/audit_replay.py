"""Read a bounded set of historical snapshots once. Write only anonymized totals."""

from __future__ import annotations

import argparse
import json
import math
import re
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import datetime
from itertools import pairwise
from pathlib import Path

from fleetscope import VERSION
from fleetscope.battles import HITS, REPS, battles_for, tracks, zero_repair
from fleetscope.damage import CLASS_FIELDS, damage_peers, group_damage
from fleetscope.damage_types import TYPE_BARS, profile_label, type_breakdown
from fleetscope.engine import AT
from fleetscope.events import REPAIRS_IN, REPAIRS_OUT
from fleetscope.modules import EW_MODULES, MODULE_KINDS
from fleetscope.reader import default_logs, open_log
from fleetscope.replay import Replay, read_session
from fleetscope.trends import IN_NEUT, NEUT, Series

_CHINESE_JUMP = re.compile(r"\] \(None\) 从[^\r\n]+跳到[^\r\n]+".encode())


def reference(events):
    sums = Counter()
    for e in events:
        sums[e.kind] += e.amount
    return (
        sums["hit_out"],
        sums["hit_in"],
        sums["armor_in"] + sums["shield_in"],
        sums["armor_out"] + sums["shield_out"],
        sums["transfer_in"] + sums["drain_out"] - sums["drain_in"] - sums["neut_in"],
        sums["neut_out"],
        sums["neut_in"],
    )


def round_reference(series, owners):
    """Enumerate occupied seconds directly from the complete fight, before any selection."""
    lanes = {
        **dict.fromkeys(REPAIRS_IN, 2),
        **dict.fromkeys(REPAIRS_OUT, 3),
        "neut_out": NEUT,
        "neut_in": IN_NEUT,
    }
    tracks = defaultdict(lambda: defaultdict(list))
    for e in series.events:
        if e.kind in lanes:
            key = id(owners[id(e)]), e.kind, " ".join(e.module.casefold().split()), e.peer, e.hull
            tracks[key][e.at - series.fight.start].append(e.amount)

    # Missing keys mean no closed round covers this second. A genuine zero still adds a key.
    rates = {lane: defaultdict(float) for lane in set(lanes.values())}
    for (_, kind, *_), seconds in tracks.items():
        rounds = []
        for at, amounts in sorted(seconds.items()):
            if len(rounds) >= 3 and at == rounds[-1][0] + 1:
                count = len(rounds[-2][1])
                if count > 1 and count == len(rounds[-3][1]) == len(rounds[-1][1]) + len(amounts):
                    rounds[-1][1].extend(amounts)
                    continue
            rounds.append((at, amounts))
        for (start, amounts), (stop, _) in pairwise(rounds):
            rate = sum(amounts) / (stop - start)
            for second in range(start, stop):
                rates[lanes[kind]][second] += rate
    return rates


def verify_modules(uses, events, end, owners, module_rows=None):
    # Independent, direct scan of every relevant session up to the requested second.
    # Retain listener, direction and source in the reference even for equal item names.
    kinds = set(uses) if module_rows is None else MODULE_KINDS
    attempts = [e for e in events if e.kind in kinds]
    sessions = {id(owners[id(e)]): owners[id(e)] for e in attempts}
    peaks = Counter()

    def identity(record):
        return record.kind, " ".join(record.module.lower().split())

    def source(record):
        return (record.peer, record.hull) if record.kind.endswith("_in") else None

    for key, session in sessions.items():
        for e in session.events:
            if e.at > end:
                break
            if e.kind not in kinds or e.kind in EW_MODULES or not e.module.strip():
                continue
            if source(e) and e.peer in ("", "未知对象"):
                continue
            ref = key, identity(e), source(e)
            peaks[ref] = max(peaks[ref], e.amount)

    def check(use, batch):
        assert use.attempts == len(batch)
        assert math.isclose(use.actual, sum(e.amount for e in batch), abs_tol=1e-6)
        if batch and batch[0].kind in EW_MODULES:
            return
        assert use.zeros == sum(e.amount == 0 for e in batch)
        refs = [peaks[id(owners[id(e)]), identity(e), source(e)] for e in batch]
        assert use.uncalibrated == refs.count(0)
        assert math.isclose(use.possible, sum(refs), abs_tol=1e-6)
        if not refs or 0 in refs:
            assert use.percent is None
        else:
            assert math.isclose(use.percent, 100 * use.actual / sum(refs), abs_tol=1e-6)

    for k, use in uses.items():
        check(use, [e for e in attempts if e.kind == k])
    if module_rows is not None:
        batches = defaultdict(list)
        for e in attempts:
            batches[identity(e)].append(e)
        for row in module_rows:
            batch = batches.pop(row.first.module_id)
            check(row.use, batch)
            peers = defaultdict(list)
            for e in batch:
                peers[e.peer, e.hull].append(e)
            for child in row.details():
                check(child.use, peers.pop((child.first.peer, child.first.hull)))
            assert not peers
        assert not batches


def verify_range(series, first, last, window, owners, rates):
    sample = series.select(first, last, window)
    t0 = series.fight.start
    selected = [e for e in series.events if t0 + first <= e.at <= t0 + last]
    raw = reference(selected)
    attempt_counts = Counter(e.kind for e in selected)
    for lane, direction in enumerate(("out", "in")):
        incoming = lane == 1
        classes = series.damage_totals(first, last, incoming=incoming)
        curves = series.damage_curves(sample, incoming=incoming)
        for i, total in enumerate(sample.curves[lane]):
            assert math.isclose(sum(v[i] for v in curves.values()), total, abs_tol=1e-6)
        assert classes.keys() <= CLASS_FIELDS.keys()
        assert math.isclose(sum(classes.values()), raw[lane], abs_tol=1e-6)
        groupings = ("class", "weapon", "quality", "type") if incoming else ("class", "weapon", "quality")
        for by in groupings:
            groups = group_damage(selected, by, incoming=incoming)
            assert sum(g.hits for g in groups) == attempt_counts["hit_" + direction]
            assert sum(g.misses for g in groups) == attempt_counts["miss_" + direction]
            assert math.isclose(sum(g.total for g in groups), raw[lane], abs_tol=1e-6)
            if by == "class":
                assert all(math.isclose(g.total, classes.get(g.name, 0), abs_tol=1e-6) for g in groups)
            if by == "type":
                profiles = {profile_label(k): v for k, v in sample.damage_types.items()}
                assert len(profiles) == len(sample.damage_types)
                assert all(math.isclose(g.total, profiles.get(g.name, 0), abs_tol=1e-6) for g in groups)
                bars, estimates = type_breakdown(sample.damage_types)
                assert bars.keys() <= set(TYPE_BARS)
                assert math.isclose(bars.total(), raw[1], abs_tol=1e-6)
                for name in TYPE_BARS:
                    sources = damage_peers(selected, "element", name, incoming=True)
                    assert math.isclose(sum(p.total for p in sources), bars[name], abs_tol=1e-6)
                    assert math.isclose(sum(p.estimated for p in sources), estimates[name], abs_tol=1e-6)
                    assert all(0 <= p.estimated <= p.total and not p.misses for p in sources)
            for g in groups:
                peers = damage_peers(selected, by, g.name, incoming=incoming)
                assert sum(p.hits for p in peers) == g.hits
                assert sum(p.misses for p in peers) == g.misses
                assert math.isclose(sum(p.total for p in peers), g.total, abs_tol=1e-6)
    assert series.neut_count[last + 1] - series.neut_count[first] == attempt_counts["neut_out"]
    assert series.in_neut_count[last + 1] - series.in_neut_count[first] == attempt_counts["neut_in"]
    modules = series.module_groups(sample, MODULE_KINDS)
    verify_modules(
        {"neut_out": sample.neut_use, "neut_in": sample.in_neut_use}, selected, t0 + last, owners, modules
    )
    for incoming, kind, lane, overall in (
        (False, "neut_out", NEUT, sample.neut_use),
        (True, "neut_in", IN_NEUT, sample.in_neut_use),
    ):
        for by_module in (False, True):
            rows = series.neut_breakdown(sample, by_module=by_module, incoming=incoming)
            assert sum(use.attempts for _, use in rows) == attempt_counts[kind]
            assert math.isclose(sum(use.actual for _, use in rows), raw[lane], abs_tol=1e-6)
            assert math.isclose(sum(use.possible for _, use in rows), overall.possible, abs_tol=1e-6)
    for j, stat in enumerate(sample.stats):
        assert math.isclose(raw[j], stat.total, abs_tol=1e-6)
        if j not in rates:
            assert math.isclose(raw[j] / (last - first + 1), stat.mean, abs_tol=1e-6)
            continue
        covered = []
        for sec, actual in enumerate(sample.curves[j], first):
            expected = rates[j].get(sec)
            if expected is not None:
                covered.append(expected)
            assert math.isclose(actual, expected or 0, abs_tol=1e-6)
        if covered:
            assert math.isclose(stat.mean, math.fsum(covered) / len(covered), abs_tol=1e-6)
        else:
            assert stat.mean is None
        assert math.isclose(stat.peak, max(covered, default=0), abs_tol=1e-6)
    checks = 0
    for sec in sorted({first, (first + last) // 2, last}):
        left = max(0, sec - window + 1)
        trailing = [e for e in series.events if left + t0 <= e.at <= sec + t0]
        actual = reference(trailing)
        assert math.isclose(sum(series.damage_totals(left, sec).values()), actual[0], abs_tol=1e-6)
        assert math.isclose(
            sum(series.damage_totals(left, sec, incoming=True).values()), actual[1], abs_tol=1e-6
        )
        verify_modules(
            {
                "neut_out": series.neut_efficiency(left, sec),
                "neut_in": series.neut_efficiency(left, sec, incoming=True),
            },
            trailing,
            t0 + sec,
            owners,
        )
        for j, value in enumerate(actual):
            if j in rates:
                continue
            assert math.isclose(value / window, sample.curves[j][sec - first], abs_tol=1e-6)
            checks += 1
    return checks


def audit(folder: Path, through: str):
    datetime.strptime(through, "%Y%m%d")
    stats = Counter()
    sessions = []
    for p in sorted(folder.glob("*.txt")):
        if p.is_symlink() or not re.match(r"^\d{8}", p.name) or p.name[:8] > through:
            continue
        stats["text_files"] += 1
        with open_log(p) as src:
            raw = src.read()
        stats["raw_combat"] += raw.count(b"] (combat) ")
        stats["raw_confirmed_jump"] += raw.count(b"] (None) Jumping from ")
        stats["raw_confirmed_jump"] += sum(1 for _ in _CHINESE_JUMP.finditer(raw))
        try:
            session = read_session(p)
        except ValueError:
            stats["no_listener_or_session"] += 1
            assert b"] (combat) " not in raw
            continue
        stats["sessions"] += 1
        stats["combat_records"] += session.combat
        stats["confirmed_jump"] += sum(bool(m.origin) for m in session.navigation)
        stats["undock"] += sum(not m.origin for m in session.navigation)
        stats["missing_peer"] += session.issues["对象缺失"]
        if session.events:
            sessions.append(session)
    stats["sessions_with_events"] = len(sessions)
    assert stats["raw_confirmed_jump"] == stats["confirmed_jump"]
    assert stats["raw_combat"] == stats["combat_records"]
    replay = Replay(sessions)
    leg = {}
    sources = []
    for s, cutoff in tracks(replay):
        edges = [bisect_left(s.events, m.at, key=AT) + m.before for m in s.navigation if m.origin]
        for i, e in enumerate(s.events):
            if cutoff is not None and e.at >= cutoff:
                stats["overridden_by_relogin"] += 1
            elif e.direction == "seen":
                stats["bystander_events"] += 1
            else:
                sources.append(e)
                leg[id(e)] = (id(s), sum(i >= edge for edge in edges))
    stats["personal_events"] = len(sources)
    expected_ids = Counter(id(e) for e in sources)
    variants = []
    for gap, extend in [(15, False), (60, False), (90, False), (90, True), (180, False), (600, True)]:
        fights = battles_for(replay, gap=gap, extend=extend)
        anchored = HITS | REPS if extend else HITS
        assigned = Counter(id(e) for b in fights for e in b.events)
        assert assigned <= expected_ids
        excluded = [e for e in sources if id(e) not in assigned]
        assert all(zero_repair(e) for e in excluded)
        labels = {id(e): k for k, b in enumerate(fights) for e in b.events}
        for fight in fights:
            assert any(not zero_repair(e) for e in fight.events)
            assert len({leg[id(e)] for e in fight.events}) == 1
            assert fight.end <= fight.ended_at
        for a, b in pairwise(e for e in sources if e.kind in anchored and not zero_repair(e)):
            should_merge = leg[id(a)] == leg[id(b)] and b.at - a.at < gap
            assert (labels[id(a)] == labels[id(b)]) == should_merge
        variants.append(
            {
                "gap_seconds": gap,
                "repair_extends": extend,
                "segments": len(fights),
                "isolated_zero_repairs": len(excluded),
                "types": dict(Counter(b.kind for b in fights)),
                "end_evidence": dict(Counter(b.cause for b in fights)),
            }
        )
        if gap != 90 or extend:
            continue
        stats["longest_seconds"] = max(b.duration for b in fights)
        stats["largest_events"] = max(len(b.events) for b in fights)
        owners = {id(e): s for s in sessions for e in s.events if e.kind in MODULE_KINDS}
        for f in fights:
            stats["segments_with_system"] += int(bool(f.system))
            kinds = {e.kind for e in f.events if e.amount > 0}
            stats["in_damage_and_received_repairs"] += int("hit_in" in kinds and bool(kinds & REPAIRS_IN))
            stats["positive_sent_repairs"] += int(bool(kinds & REPAIRS_OUT))
            series = Series(replay, f)
            rates = round_reference(series, owners)
            stats["out_neut_count"] += series.neut_count[-1]
            stats["out_neut_gj"] += series.prefix[NEUT][-1]
            stats["in_neut_count"] += series.in_neut_count[-1]
            stats["in_neut_gj"] += series.prefix[IN_NEUT][-1]
            stats["in_neut_zero"] += sum(e.kind == "neut_in" and not e.amount for e in f.events)
            stats["in_neut_with_ship"] += sum(e.kind == "neut_in" and bool(e.hull) for e in f.events)
            stats["module_events"] += sum(e.kind in MODULE_KINDS for e in f.events)
            stats["out_damage"] += series.prefix[0][-1]
            stats["in_damage"] += series.prefix[1][-1]
            stats["in_multi_class_segments"] += int(len(series.incoming_prefix) > 1)
            stats["in_hits_with_ship"] += sum(e.kind == "hit_in" and bool(e.hull) for e in f.events)
            stats["out_neut_zero"] += sum(e.kind == "neut_out" and not e.amount for e in f.events)
            stats["multi_class_segments"] += int(len(series.damage_prefix) > 1)
            for start, end, win in (
                (0, f.duration - 1, 10),
                (f.duration // 3, min(f.duration - 1, f.duration // 3 + 77), 1),
                (f.duration // 2, f.duration - 1, 35),
                (f.duration - 1, f.duration - 1, 120),
            ):
                stats["window_values_cross_checked"] += verify_range(series, start, end, win, owners, rates)
                stats["round_curve_values_cross_checked"] += len(rates) * (end - start + 1)
                stats["class_curve_seconds_checked"] += end - start + 1
                stats["intervals_checked"] += 1
    return {
        "version": VERSION,
        "date_prefix_through": through,
        "method": "static snapshots only",
        "counts": dict(stats),
        "variants": variants,
        "all_personal_events_except_isolated_zeros_assigned_once": True,
        "one_leg_per_segment": True,
        "anchor_gap_rule_verified": True,
        "repair_and_neutralizer_round_rates_verified": True,
        "interval_equivalence": True,
        "damage_groups_and_neutralizers_verified": True,
        "incoming_type_histograms_and_peers_verified": True,
        "module_to_ship_drilldowns_verified": True,
        "incoming_neuts_and_external_net_verified": True,
        "outgoing_and_incoming_peer_totals_verified": True,
        "neut_efficiency_against_session_history_verified": True,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--through", required=True, help="Inclusive filename date, YYYYMMDD")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    folder = args.logs or default_logs()
    result = audit(folder, args.through)
    content = json.dumps(result, ensure_ascii=False, indent=2)
    print(content)
    if args.output:
        if args.output.suffix.lower() != ".json" or args.output.resolve().is_relative_to(folder.resolve()):
            raise ValueError("请选择日志文件夹以外的 JSON 路径")
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(content + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
