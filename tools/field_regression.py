"""Read the December 19 three-client fixture in place. No names or raw records in reports."""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import tempfile
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

from fleetscope import VERSION
from fleetscope.alignment import PairBuffer
from fleetscope.battles import battles_for
from fleetscope.damage import damage_peers, group_damage
from fleetscope.damage_types import MIXED, PROJECTILE, type_totals
from fleetscope.engine import LiveFleet, Session, snapshot
from fleetscope.events import TIME_FMT, Header, Record, timestamp, utc
from fleetscope.profiles import Pilot, Settings
from fleetscope.reader import POLL_MS, LiveReader, default_logs, open_log
from fleetscope.replay import Replay, read_session
from fleetscope.trends import IN_NEUT, NET, NEUT, Series

START = timestamp("2026.12.19 17:13:23")
END = START + 180
WINDOWS = (5, 10, 30)
FIELDS = ("hit_out", "hit_in", "armor_in", "armor_out")
PREFIX = f"20261219-三开回归-{VERSION}"
PATTERN = re.compile(r"^\[ (.+?) \] \(combat\) ([\d,.]+) (to|from|remote armor repaired (?:by|to)) (.*)$")
DIRECTIONS = {
    "to": "hit_out",
    "from": "hit_in",
    "remote armor repaired to": "armor_out",
    "remote armor repaired by": "armor_in",
}


def read_raw(folder):
    sessions = []
    lines = defaultdict(list)
    paths = sorted(folder.glob("20261219*.txt"))
    if not paths:
        # The three public fixtures keep the original UTC times but have role-based filenames.
        paths = [folder / f"{role}.txt" for role in ("火力角色", "承伤角色", "后勤角色")]
    for path in paths:
        if path.is_symlink():
            continue
        with open_log(path) as f:
            source = [
                row
                for row in f
                if b"2026.12.19 17:13:23" <= row[2:21] <= b"2026.12.19 17:16:23" and b"(combat)" in row
            ]
        if source:
            s = read_session(path)
            sessions.append(s)
            lines[s.pilot] = source
    assert len(sessions) == len(lines) == 3
    raw = defaultdict(list)
    extra = Counter()
    neut = Counter()
    for pilot, rows in lines.items():
        for line in rows:
            body = " ".join(html.unescape(re.sub(r"<[^>]*>", "", line.decode("utf8"))).split())
            m = PATTERN.match(body)
            if not m:
                if " GJ energy neutralized " in body:
                    direction = {b"ff7fffff": "neut_out", b"ffe57f7f": "neut_in"}
                    color = re.search(rb"\(combat\) <color=0x([a-f0-9]+)>", line.lower())[1]
                    gj = float(body.split("(combat) ")[1].split(" GJ")[0].replace(",", ""))
                    at = int(datetime.strptime(body[2:21], TIME_FMT).replace(tzinfo=UTC).timestamp())
                    module = body.rsplit(" - ", 1)[-1]
                    neut[pilot, at, direction[color], gj, module] += 1
                    extra["neutralizers"] += 1
                elif " misses " in body:
                    extra["misses"] += 1
                else:
                    raise AssertionError("unexpected combat record")
                continue
            at = int(datetime.strptime(m[1], TIME_FMT).replace(tzinfo=UTC).timestamp())
            kind = DIRECTIONS[m[3]]
            peer = next(
                k for k in lines if m[4].startswith((k + "[", k + " - ")) or " " + k + " - - " in m[4]
            )
            raw[pilot].append((at, kind, float(m[2].replace(",", "")), peer))
    assert extra == {"neutralizers": 24, "misses": 2}
    assert neut == Counter(
        (s.pilot, e.at, e.kind, e.amount, e.module)
        for s in sessions
        for e in s.between(START, END)
        if e.kind in ("neut_out", "neut_in")
    )
    outgoing = Counter()
    incoming = Counter()
    roles = {}
    for s in sessions:
        parsed = [(e.at, e.kind, e.amount, e.peer) for e in s.between(START, END) if e.kind in FIELDS]
        assert Counter(parsed) == Counter(raw[s.pilot])
        for at, k, n, peer in parsed:
            if k.endswith("_out"):
                roles["火力角色" if k == "hit_out" else "后勤角色"] = s.pilot
                outgoing[s.pilot, peer, at, k.split("_")[0], n] += 1
            else:
                roles["承伤角色"] = s.pilot
                incoming[peer, s.pilot, at, k.split("_")[0], n] += 1
    assert outgoing == incoming and sum(outgoing.values()) == 92 and len(set(roles.values())) == 3
    sent = Counter(
        (t, n, m) for p, t, k, n, m in neut.elements() if p == roles["火力角色"] and k == "neut_out"
    )
    received = Counter(
        (t, n, m) for p, t, k, n, m in neut.elements() if p == roles["承伤角色"] and k == "neut_in"
    )
    assert sent == received and sent.total() == 12
    return sessions, lines, raw, roles


def independent(raw, t, w):
    rows = [row for row in raw if t - w < row[0] <= t]
    out, incoming, received, sent = [sum(n for _, typ, n, _ in rows if typ == kind) for kind in FIELDS]
    attempts = [n for _, typ, n, _ in rows if typ == "armor_out"]
    peak = max((n for at, typ, n, _ in raw if at <= t and typ == "armor_out"), default=0)
    pct = 100 * sum(attempts) / (peak * len(attempts)) if attempts and peak else None
    return [out / w, incoming / w, received, sent, pct]


def equal(a, b):
    return a is b if a is None or b is None else math.isclose(a, b, abs_tol=1e-7)


def independent_neut(records, t, width):
    """The fixture has one opponent per side. Recompute directly from the two raw-checked lists."""
    peaks = defaultdict(float)
    attempts = []
    for e in records:
        if e.at <= t:
            peaks[e.module] = max(peaks[e.module], e.amount)
            if e.at > t - width:
                attempts.append(e)
    actual = sum(e.amount for e in attempts)
    reference = sum(peaks[e.module] for e in attempts)
    pct = 100 * actual / reference if reference and all(peaks[e.module] for e in attempts) else None
    return actual, pct


def fixture_rounds(records, size):
    """This fixture has three repairers and two synchronized neutralizers, one peer per side."""
    rows = sorted(records)
    assert len(rows) % size == 0
    rounds = []
    for i in range(0, len(rows), size):
        batch = rows[i : i + size]
        start = batch[0][0]
        # Three repair volleys straddle adjacent UTC seconds. Use the known module
        # count as the independent reference rather than replicating the app's heuristic.
        assert batch[-1][0] - start <= 1
        assert not rounds or rounds[-1][0] < start
        rounds.append((start, sum(n for _, n in batch)))
    return rounds


def live_rate(rounds, t, width):
    seen = [(at, n) for at, n in rounds if at <= t]
    if len(seen) < 2:
        return None if seen and seen[0][0] > t - width else 0
    (start, amount), (end, _) = seen[-2:]
    duration = end - start
    return amount / duration if t < end + duration else 0


def review_rate(rounds, t):
    for (start, amount), (end, _) in pairwise(rounds):
        if start <= t < end:
            return amount / (end - start)
    return None


def verify(sessions, raw, roles, out):
    replay = Replay(sessions)
    keys = {s.pilot: s for s in sessions}
    result = Counter()
    fights = [f for f in battles_for(replay) if f.start <= END and f.end >= START]
    assert len(fights) == 3 and {f.pilot for f in fights} == set(raw)
    real = {f.pilot: Series(replay, f) for f in fights}
    assert all(START <= f.start <= f.end <= END for f in fights)
    assert sum(len(f.events) for f in fights) == 210
    sent = [e for e in real[roles["火力角色"]].events if e.kind == "neut_out"]
    received = [e for e in real[roles["承伤角色"]].events if e.kind == "neut_in"]
    attacker, defender, logi = (roles[k] for k in ("火力角色", "承伤角色", "后勤角色"))
    repairs = fixture_rounds(((at, n) for at, k, n, _ in raw[logi] if k == "armor_out"), 3)
    incoming_repairs = fixture_rounds(((at, n) for at, k, n, _ in raw[defender] if k == "armor_in"), 3)
    neuts = fixture_rounds(((e.at, e.amount) for e in sent), 2)
    incoming_neuts = fixture_rounds(((e.at, e.amount) for e in received), 2)
    assert repairs == incoming_repairs and neuts == incoming_neuts
    assert len(repairs) == 22 and len(neuts) == 6
    rounds = {
        attacker: {NEUT: neuts},
        defender: {2: incoming_repairs, IN_NEUT: incoming_neuts},
        logi: {3: repairs},
    }
    lanes = (2, 3, NEUT, IN_NEUT)
    neut_values = {}
    for t in range(START, END + 1):
        for w in (1, *WINDOWS):
            a = independent_neut(sent, t, w)
            b = independent_neut(received, t, w)
            assert a == b
            neut_values[t, w] = (*a, *b)
            result["paired_neut_windows"] += 1
    windows = {}
    for w in WINDOWS:
        full = {k: series.select(window=w) for k, series in real.items()}
        for key, curve in full.items():
            series = real[key]
            for a, b in ((1, 1), (30, 51), (70, series.length - 1)):
                zoom = series.select(a, b, w)
                assert all(x == y[a : b + 1] for x, y in zip(zoom.curves, curve.curves, strict=True))
                for lane, track in rounds[key].items():
                    values = (review_rate(track, series.fight.start + i) for i in range(a, b + 1))
                    covered = [value for value in values if value is not None]
                    if covered:
                        assert equal(zoom.stats[lane].mean, sum(covered) / len(covered))
                result["cropped_intervals"] += 1
        for t in range(START, END + 1):
            for k, session in keys.items():
                ref = independent(raw[k], t, w)
                state = snapshot(k, session, Pilot(), t, w, cutoff=START)
                if not state.enabled:
                    assert not any(ref)
                    result["inactive_windows"] += 1
                    continue
                fields = [
                    state.dps,
                    state.incoming,
                    state.sums["armor_in"],
                    state.sums["armor_out"],
                    state.efficiency,
                ]
                assert all(equal(x, y) for x, y in zip(ref, fields, strict=True))
                bars = type_totals(state.damage_types)
                assert equal(bars.total(), ref[1] * w) and equal(bars[MIXED], bars.total())
                result["live_incoming_type_windows"] += 1
                result["live_vs_raw"] += len(fields)
                rates = (state.rep_in, state.rep_out, state.neut_out, state.neut_in)
                for lane, rate in zip(lanes, rates, strict=True):
                    assert equal(rate, live_rate(rounds[k].get(lane, ()), t, w)), (t, w, lane, rate)
                result["live_vs_rounds"] += len(lanes)
                if k in (roles["火力角色"], roles["承伤角色"]):
                    gj, pct, in_gj, in_pct = neut_values[t, w]
                    if k == roles["火力角色"]:
                        assert equal(state.neut_use.actual, gj) and equal(state.neut_use.percent, pct)
                    else:
                        assert equal(state.in_neut_use.actual, in_gj) and equal(
                            state.in_neut_use.percent, in_pct
                        )
                    result["live_vs_raw"] += 2
                offset = t - real[k].fight.start
                if not 0 <= offset < real[k].length:
                    continue
                curve = [a[offset] for a in full[k].curves]
                for lane in lanes:
                    ref_rate = review_rate(rounds[k].get(lane, ()), t)
                    assert equal(curve[lane], ref_rate or 0), (t, w, lane, curve[lane])
                result["review_vs_rounds"] += len(lanes)
                assert equal(curve[0], state.dps) and equal(curve[1], state.incoming)
                assert equal(curve[NET], state.net)
                assert equal(real[k].efficiency(offset - w + 1, offset).percent, state.efficiency)
                assert real[k].neut_efficiency(offset - w + 1, offset) == state.neut_use
                assert real[k].neut_efficiency(offset - w + 1, offset, incoming=True) == state.in_neut_use
                result["live_vs_review"] += 6
        d = full[roles["火力角色"]].stats[0]
        hp = full[roles["后勤角色"]].stats[3]
        assert d.total == 20031 and hp.total == 13819
        for stat in (hp, full[roles["承伤角色"]].stats[2]):
            assert stat.total == 13819 and equal(stat.peak, 208) and equal(stat.mean, 13819 / 141)
        neut = full[roles["火力角色"]].stats[NEUT]
        in_neut = full[roles["承伤角色"]].stats[IN_NEUT]
        assert neut.total == in_neut.total and neut.peak == in_neut.peak
        assert neut.total == 3803 and full[roles["承伤角色"]].stats[NEUT].total == 0
        for stat in (neut, in_neut):
            assert equal(stat.peak, 654 / 24) and equal(stat.mean, (3803 - 620) / 130)
        windows[w] = {
            "peak_dps": round(d.peak, 6),
            "peak_rep_hp_s": round(hp.peak, 6),
            "peak_out_neut_gj_s": round(neut.peak, 6),
            "peak_in_neut_gj_s": round(in_neut.peak, 6),
        }
    fire = real[roles["火力角色"]]
    tank = real[roles["承伤角色"]]
    fire_view = fire.select(window=10)
    (turret,) = group_damage(fire.events)
    assert (turret.name, turret.hits, turret.misses, turret.total) == ("炮台", 26, 1, 20031)
    assert group_damage(tank.events, incoming=True) == [turret]
    for series, incoming, peer, hull in (
        (fire, False, roles["承伤角色"], "Babaroga"),
        (tank, True, roles["火力角色"], "Vargur"),
    ):
        targets = damage_peers(series.events, "class", "炮台", incoming=incoming)
        assert [(p.name, p.hull, p.hits, p.misses, p.total) for p in targets] == [
            (peer, hull, 26, 0, 20031),
            (peer, "", 0, 1, 0),
        ]
    applied = fire_view.neut_use
    assert (applied.actual, applied.possible, applied.attempts, applied.zeros) == (3803, 3924, 12, 0)
    assert equal(applied.percent, 100 * 3803 / 3924)
    tank_view = tank.select(window=10)
    assert tank_view.damage_types == {PROJECTILE: 20031} and not fire_view.damage_types
    incoming = tank_view.in_neut_use
    assert (incoming.actual, incoming.possible, incoming.attempts, incoming.zeros) == (3803, 3924, 12, 0)
    assert tank_view.stats[NET].total == -3803
    assert equal(incoming.percent, applied.percent)
    for series, view, kind, peer, hull in (
        (fire, fire_view, "neut_out", roles["承伤角色"], "Babaroga"),
        (tank, tank_view, "neut_in", roles["火力角色"], "Vargur"),
    ):
        groups = series.module_groups(view, {kind})
        assert [g.name for g in groups] == [
            "Corpus X-Type Heavy Energy Neutralizer",
            "Heavy Energy Neutralizer II",
        ]
        for group, gj in zip(groups, (1962, 1841), strict=True):
            (row,) = group.details()
            assert (row.first.peer, row.first.hull, row.use.actual, row.use.possible) == (
                peer,
                hull,
                gj,
                1962,
            )
        (target,) = series.module_groups(view, {kind}, by_module=False)
        assert [g.use.efficiency for g in target.details()] == ["100.00%", "93.83%"]
    assert [v.efficiency for _, v in fire.neut_breakdown(fire_view, by_module=True)] == ["100.00%", "93.83%"]
    assert fire.neut_count[-1] == 12
    assert [(n, amount) for _, n, amount in fire.breakdown(fire_view, NEUT, by_module=True)] == [
        (6, 1962),
        (6, 1841),
    ]
    combined = Series(replay, fire.fight, combined=True)
    assert combined.neut_count[-1] == 12 and combined.select().stats[NEUT] == fire_view.stats[NEUT]
    assert combined.select().neut_use == applied and not tank.select().neut_use.attempts
    assert combined.select().in_neut_use == incoming and combined.select().stats[NET].total == -3803
    fire.write_csv(out / (PREFIX + "-输出毁电.csv"), fire_view)
    tank.write_csv(out / (PREFIX + "-承伤分类.csv"), tank.select(window=10))
    give = real[roles["后勤角色"]]
    for series, kind, hull in ((give, "armor_out", "Babaroga"), (tank, "armor_in", "Exequror")):
        (group,) = series.module_groups(series.select(), {kind})
        (row,) = group.details()
        assert (row.first.hull, row.use.actual, row.use.possible, row.use.efficiency) == (
            hull,
            13819,
            27456,
            "50.33%",
        )
    use = give.select().repair_use
    assert use.actual == 13819 and use.attempts == 66 and use.zeros == 27 and use.possible == 66 * 416
    assert equal(use.percent, 100 * 13819 / (66 * 416))
    assert real[roles["承伤角色"]].fight.end == timestamp("2026.12.19 17:16:10")
    assert real[roles["火力角色"]].select().curves[0][0] == 136.4

    def csv_values(t):
        a, b, c = (independent(raw[k], t, 1) for k in (attacker, defender, logi))
        assert a[0] == b[1] and c[3] == b[2]
        attempts = [n for at, k, n, _ in raw[logi] if at == t and k == "armor_out"]
        yield from (a[0], b[1], c[3], b[2], len(attempts), attempts.count(0))
        for w in WINDOWS:
            a, b, c = (independent(raw[k], t, w) for k in (attacker, defender, logi))
            yield from (a[0], b[1], live_rate(repairs, t, w), live_rate(incoming_repairs, t, w), c[4])
        yield from neut_values[t, 1][::2]
        for w in WINDOWS:
            _, pct, _, in_pct = neut_values[t, w]
            yield from (live_rate(neuts, t, w), pct, live_rate(incoming_neuts, t, w), in_pct)
        for k, lane in ((logi, 3), (defender, 2), (attacker, NEUT), (defender, IN_NEUT)):
            yield review_rate(rounds[k][lane], t)

    with (out / (PREFIX + "-逐秒.csv")).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            ["UTC", "当秒输出", "当秒承伤", "当秒给修", "当秒收修", "给修次数", "零修次数"]
            + [
                f"{w}秒 {k}"
                for w in WINDOWS
                for k in ("输出 DPS", "承伤 DPS", "监控上轮给修 HP/s", "监控上轮收修 HP/s", "给修有效率 %")
            ]
            + ["当秒毁电 GJ", "当秒被毁电 GJ"]
            + [
                f"{w}秒 {k}"
                for w in WINDOWS
                for k in ("监控上轮毁电 GJ/s", "毁电效率 %", "监控上轮被毁电 GJ/s", "对方毁电效率 %")
            ]
            + ["复盘给修 HP/s", "复盘收修 HP/s", "复盘毁电 GJ/s", "复盘被毁电 GJ/s"]
        )
        for t in range(START, END + 1):
            writer.writerow(
                [utc(t, TIME_FMT), *(round(x, 6) if x is not None else "" for x in csv_values(t))]
            )
    give.write_csv(out / (PREFIX + "-给修.csv"), give.select(window=10))
    return {
        **result,
        "segments": len(fights),
        "combat_rows": 210,
        "peaks": windows,
        "hit_count": 26,
        "damage": 20031,
        "turret_misses": turret.misses,
        "incoming_turret_hp": tank.select().stats[1].total,
        "target_hull": "Babaroga",
        "attacker_hull": "Vargur",
        "hull_unrecorded_misses_per_direction": 1,
        "out_neut_reference_gj": applied.possible,
        "in_neut_gj": incoming.actual,
        "in_neut_count": incoming.attempts,
        "in_neut_mean_gj_s": round(tank_view.stats[IN_NEUT].mean, 6),
        "in_neut_reference_gj": incoming.possible,
        "in_neut_efficiency_pct": round(incoming.percent, 6),
        "module_peers_verified": True,
        "out_neut_efficiency_pct": round(applied.percent, 6),
        "out_neut_count": fire.neut_count[-1],
        "out_neut_gj": fire_view.stats[NEUT].total,
        "out_neut_gj_s": round(fire_view.stats[NEUT].mean, 6),
        "repairs": use.attempts,
        "repair_rounds": len(repairs),
        "repair_mean_hp_s": round(give.select().stats[3].mean, 6),
        "neut_rounds": len(neuts),
        "zero_repairs": use.zeros,
        "actual_hp": use.actual,
        "reference_hp": use.possible,
        "efficiency_pct": round(use.percent, 6),
    }


def delayed(sessions, lines, roles, skew_ms):
    """Replay actual combat bytes into a temporary directory at controlled artificial arrival times."""
    attacker, tank, logi = (roles[k] for k in ("火力角色", "承伤角色", "后勤角色"))
    with tempfile.TemporaryDirectory(prefix="fs-retest-") as temp:
        folder = Path(temp)
        paths = {k: folder / f"{i}.txt" for i, k in enumerate(lines)}
        schedule = defaultdict(list)
        for pilot, records in lines.items():
            paths[pilot].write_bytes(f"Listener: {pilot}\nSession Started: {utc(START, TIME_FMT)}\n".encode())
            for row in records:
                at = timestamp(row[2:21].decode())
                base = (at - START) * 1000 + 550
                delay = skew_ms if ((pilot == tank) == (at % 2 == 0)) else 0
                schedule[base + delay].append((paths[pilot], row))
        reader = LiveReader(folder)
        plain, aligned = LiveFleet(), LiveFleet()
        buffer = PairBuffer()
        status = Counter()
        for tick in range(0, 181000, POLL_MS):
            for path, row in schedule.get(tick, []):
                with path.open("ab") as f:
                    f.write(row)
            b = reader.poll(now=START + tick / 1000)
            assert not b.failures and not b.error
            batch = buffer.process(b, tick / 1000)
            for label, fleet, bb in (("raw", plain, b), ("aligned", aligned, batch)):
                fleet.apply(bb)
                states = [
                    snapshot(k, fleet.sessions[k], Pilot(), int(bb.sampled), 10)
                    for k in (attacker, tank, logi)
                ]
                shooter, receiver, healer = states
                if shooter.dps != receiver.incoming or healer.rep_out != receiver.rep_in:
                    status[label] += 1
        for s in sessions:
            actual = aligned.sessions[s.pilot]
            assert Counter(actual.events) == Counter(s.between(START, END))
        assert not buffer.waiting
        if skew_ms <= 200:
            assert buffer.pairs == 92 and not status["aligned"] and status["raw"] > 0
        return {
            "artificial_skew_ms": skew_ms,
            "poll_ms": POLL_MS,
            "paired": buffer.pairs,
            "released_on_timeout": buffer.timeouts,
            "unbuffered_mismatched_ticks": status["raw"],
            "aligned_mismatched_ticks": status["aligned"],
            "final_210_records_equal": True,
        }


def local_replay(sessions, roles, out):
    """Regenerate a limited, name-free test fixture for direct use with FleetScopeReplay."""
    folder = out / f"三开回放-{VERSION}"
    folder.mkdir(exist_ok=True)
    safe = {v: k for k, v in roles.items()}
    derived = []
    for s in sessions:
        pilot = safe[s.pilot]
        path = folder / (pilot + ".txt")
        rows = [f"Listener: {pilot}", f"Session Started: {utc(START, TIME_FMT)}"]
        events = s.between(START, END)
        for e in events:
            peer = safe[e.peer]
            if e.hull:
                peer += f"[TEST]({e.hull})"
            n = f"{e.amount:g}"
            body = {
                "hit_out": f"{n} to {peer} - {e.module} - {e.quality}",
                "hit_in": f"{n} from {peer} - {e.module} - {e.quality}",
                "miss_out": f"Your {e.module} misses {peer} completely",
                "miss_in": f"{peer} misses you completely - {e.module}",
                "neut_out": f"<color=0xff7fffff>{n} GJ</color> energy neutralized {peer} - {e.module}",
                "neut_in": f"<color=0xffe57f7f>{n} GJ</color> energy neutralized {peer} - {e.module}",
                "armor_in": f"{n} remote armor repaired by {peer} - {e.module}",
                "armor_out": f"{n} remote armor repaired to {peer} - {e.module}",
            }[e.kind]
            rows.append(f"[ {utc(e.at, TIME_FMT)} ] (combat) {body}")
        text = "\n".join(rows) + "\n"
        assert not any(key in text for key, alias in safe.items() if key != alias)
        path.write_text(text, encoding="utf-8-sig")
        item = read_session(path)
        assert item.pilot == pilot
        assert [e.module for e in item.events] == [e.module for e in events]
        assert [(e.at, e.kind, e.amount, e.quality, e.peer, e.hull) for e in item.events] == [
            (e.at, e.kind, e.amount, e.quality, safe[e.peer], e.hull) for e in events
        ]
        derived.append(item)
    replica = Replay(derived)
    assert len(battles_for(replica)) == 3
    support = next(f for f in battles_for(replica) if f.kind == "后勤")
    assert Series(replica, support).select().repair_use.possible == 27456
    fire = next(f for f in battles_for(replica) if f.pilot == "火力角色")
    assert Series(replica, fire).select().neut_use.efficiency == "96.92%"
    tank = next(f for f in battles_for(replica) if f.pilot == "承伤角色")
    assert Series(replica, tank).select().in_neut_use.efficiency == "96.92%"


def screenshots(sessions, roles, out):
    from PySide6.QtWidgets import QApplication, QMainWindow

    from fleetscope.review import Review
    from fleetscope.review_parts import Breakdown
    from fleetscope.style import configure

    namesafe = {v: k for k, v in roles.items()}
    cleaned = []
    for s in sessions:
        x = Session(Header(namesafe[s.pilot], START), Path("local.txt"))
        for e in s.between(START, END):
            x.append(Record(e.at, "combat", replace(e, peer=namesafe[e.peer], target="")))
        cleaned.append(x)
    app = QApplication(["Review", "-platform", "offscreen"])
    configure(app)
    w = QMainWindow()
    v = Review(Settings(), out, offline=True)
    w.setCentralWidget(v)
    for who, tag in (("承伤角色", "承伤收修"), ("后勤角色", "给修有效率"), ("火力角色", "输出毁电")):
        v.attach(Replay(cleaned), who, START + 40)
        if who == "承伤角色":
            v.pair.click()
            v.metrics[IN_NEUT].click()
        elif who == "火力角色":
            v.offense.click()
        else:
            v.all_lines.click()
        v.locate(86 if who == "火力角色" else 0)
        if who == "火力角色":
            v.chart.hover = v.pin
        v.mode.setText("三开回归   ·   角色名已隐藏")
        w.resize(1330, 794)
        w.show()
        w.setFocus()
        app.processEvents()
        assert v.series.fight.pilot == who and len(v.fights) == 3
        assert w.grab().save(str(out / (PREFIX + "-" + tag + ".png")))
        modes = {
            "承伤角色": [("in_module", "被毁电"), ("rep_in_module", "收修")],
            "火力角色": [("module", "毁电")],
            "后勤角色": [("rep_out_module", "给修")],
        }
        for key, title in modes[who]:
            dlg = Breakdown(v.series, v.view, v, key)
            dlg.show()
            app.processEvents()
            assert dlg.grab().save(str(out / (PREFIX + "-" + title + "模块.png")))
            peers = dlg.peer_dialog(dlg.grid.rowCount() - 1)
            peers.show()
            app.processEvents()
            assert peers.grid.item(0, 7).text() == ("93.83%" if "毁电" in title else "50.33%")
            assert peers.grab().save(str(out / (PREFIX + "-" + title + "明细.png")))
            peers.close()
            dlg.close()
        if who != "后勤角色":
            tank = who == "承伤角色"
            dlg = Breakdown(v.series, v.view, v, "in_class" if tank else "class")
            dlg.show()
            app.processEvents()
            if tank:
                assert dlg.grab().save(str(out / (PREFIX + "-承伤分类.png")))
            peers = dlg.peer_dialog(0)
            peers.show()
            app.processEvents()
            assert peers.grid.item(0, 1).text() == ("Vargur" if tank else "Babaroga")
            assert peers.grid.item(1, 1).text() == "未记录"
            detail = "承伤来源" if tank else "输出目标"
            assert peers.grab().save(str(out / (PREFIX + "-" + detail + ".png")))
            peers.close()
            if not tank:
                dlg.combo.setCurrentText("毁电模块")
                app.processEvents()
                assert dlg.grab().save(str(out / (PREFIX + "-毁电效率.png")))
            dlg.close()
    w.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=default_logs())
    parser.add_argument("--output", type=Path, default=Path("docs/验证数据"))
    parser.add_argument("--screenshots", action="store_true")
    parser.add_argument("--local-replay", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    sessions, lines, raw, roles = read_raw(args.directory)
    report = {
        "version": VERSION,
        "utc": [utc(START, TIME_FMT), utc(END, TIME_FMT)],
        "static": verify(sessions, raw, roles, args.output),
        "simulated_arrivals": [delayed(sessions, lines, roles, ms) for ms in (100, 200, 1200)],
    }
    result = json.dumps(report, ensure_ascii=False, indent=2)
    (args.output / (PREFIX + ".json")).write_text(result + "\n", encoding="utf-8")
    print(result)
    if args.local_replay:
        local_replay(sessions, roles, args.output)
    if args.screenshots:
        screenshots(sessions, roles, args.output)


if __name__ == "__main__":
    main()
