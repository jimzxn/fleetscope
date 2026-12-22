"""Regression coverage for per-module calibration, zero-only fragments and paired writes."""

from collections import Counter
from pathlib import Path
from random import Random

import pytest

from fleetscope.alignment import ALIGN_SECONDS, PairBuffer
from fleetscope.battles import battles_for, zero_repair
from fleetscope.engine import LiveFleet, Session, snapshot
from fleetscope.events import Event, Header, Record, Transit
from fleetscope.profiles import Pilot
from fleetscope.reader import Batch, Change
from fleetscope.repairs import RepairPeaks, RepairUse, repair_type
from fleetscope.replay import Replay
from fleetscope.trends import Series

T = 1780000000


def session(key, rows, offset=0):
    s = Session(Header(key, T + offset), Path(f"{key}.txt"))
    for t, k, n, module in rows:
        e = Event(T + t, k, n, "Peer", module)
        s.append(Record(e.at, "combat", e))
    return s


def test_no_zero_fragment_or_bridge_across_gaps_and_gates():
    rows = [
        (0, "hit_in", 1364, ""),
        (11, "armor_in", 0, "II"),
        (11, "armor_in", 0, "II"),
        (50, "armor_in", 0, "II"),
        (89, "armor_in", 0, "II"),
        (100, "hit_in", 230, ""),
    ]
    for extend in (False, True):
        s = session("A", rows)
        replay = Replay([s])
        late, early = battles_for(replay, 90, extend)
        assert [e.at - T for e in early.events] == [0, 11, 11, 50]
        assert [e.at - T for e in late.events] == [89, 100]
        assert early.ended_at == T + 90
        assert Series(replay, early).select().curves[1][0] == 136.4
        s.navigation = [Transit(T + 10, "X", "Y"), Transit(T + 90, "Y", "Z")]
        late, early = battles_for(replay, 90, extend)
        assert early.duration == late.duration == 1
        assert early.label == "跳门至 Y"
        assert len(s.events) == 6


@pytest.mark.parametrize("kind", ["armor_in", "shield_in", "armor_out", "shield_out"])
def test_isolated_zeros_and_attempts_on_both_sides(kind):
    s = session("A", [(0, kind, 0, "A"), (1, kind, 0, "A"), (100, kind, 0, "A")])
    assert not battles_for(Replay([s]))
    assert not battles_for(Replay([s]), extend=True)
    s = session(
        "A",
        [
            (0, kind, 0, "A"),
            (91, kind, 0, "A"),
            (94, kind, 500, "A"),
            (183, kind, 0, "A"),
            (184, kind, 0, "A"),
        ],
    )
    (f,) = battles_for(Replay([s]))
    assert [e.at - T for e in f.events] == [91, 94, 183]
    assert f.kind == "后勤" and f.ended_at == T + 184


def test_session_efficiency_not_a_simple_average():
    s = session(
        "A",
        [
            (0, "armor_out", 100, "Small I"),
            (1, "armor_out", 50, "  small   i "),
            (1, "shield_out", 200, "Small I"),
            (1, "armor_out", 400, "Large I"),
            (2, "armor_out", 0, "Small I"),
            (2, "shield_in", 9999, "Small I"),
            (5, "armor_out", 800, "Small I"),
        ],
    )
    a = snapshot("A", s, Pilot(), T + 2, 5)
    assert a.repair_use == RepairUse(750, 900, 5, 1)
    assert a.efficiency == pytest.approx(100 * 750 / 900)
    assert snapshot("A", s, Pilot(), T + 4, 3).efficiency == 0
    assert snapshot("A", s, Pilot(), T + 8, 3).efficiency is None
    assert snapshot("A", s, Pilot(), T + 5, 10).repair_use.possible == 3800
    assert snapshot("A", s, Pilot(), T + 2, 5).repair_use == a.repair_use
    r = Replay([s])
    v = Series(r, battles_for(r)[0])
    assert v.select(0, 2).repair_use == a.repair_use
    assert v.select(2, 2).repair_use.percent == 0


def test_first_zero_unknown_does_not_inflate_and_peaks_survive_trimming():
    s = session(
        "A",
        [
            (0, "armor_out", 0, "A"),
            (1, "shield_out", 100, "B"),
            (2, "armor_out", 300, "A"),
            (501, "armor_out", 75, "A"),
        ],
    )
    value = snapshot("A", s, Pilot(), T + 1, 5)
    assert value.efficiency is None and value.repair_use.uncalibrated == 1
    assert snapshot("A", s, Pilot(), T + 2, 5).efficiency == pytest.approx(40000 / 700)
    s.trim(T + 501)
    assert len(s.events) == 1 and snapshot("A", s, Pilot(), T + 501, 5).efficiency == 25


def test_late_and_equal_second_reference_peaks_match_bruteforce():
    rng = Random(2540)
    events = [Event(T + rng.randrange(80), "armor_out", rng.randint(0, 400), module="M") for _ in range(250)]
    peaks = RepairPeaks()
    history = []
    for e in events:
        peaks.observe(e)
        history.append(e)
        for dt in range(0, 81, 5):
            assert peaks.peak(repair_type(e), T + dt) == max(
                (v.amount for v in history if v.at <= T + dt), default=0
            )


def test_aggregate_per_pilot_and_session_and_replay_csv(tmp_path):
    import csv

    s1 = session("A", [(0, "armor_out", 100, "M"), (1, "armor_out", 0, "M")])
    s2 = session("A", [(2, "armor_out", 300, "M")], offset=2)
    s3 = session("B", [(0, "armor_out", 200, "M"), (2, "armor_out", 50, "M")])
    replay = Replay([s1, s2, s3])
    f = next(f for f in battles_for(replay) if f.pilot == "B")
    data = Series(replay, f, combined=True)
    view = data.select()
    assert view.repair_use == RepairUse(650, 900, 5, 1)
    data.write_csv(tmp_path / "data.csv", view)
    with (tmp_path / "data.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert float(rows[1]["window_rep_efficiency_pct"]) == 75
    assert float(rows[-1]["window_rep_efficiency_pct"]) == pytest.approx(100 * 650 / 900)
    assert rows[-1]["window_rep_zero"] == "1"


def test_zeros_never_change_random_substantive_partition():
    rng = Random(9283)
    kinds = ["armor_out", "armor_in", "shield_out", "hit_in", "hit_out", "point_in", "cap_low"]
    for extend in (False, True):
        for gap in (1, 15, 90, 600):
            rows = [(rng.randrange(6000), rng.choice(kinds), rng.randrange(4), "M") for _ in range(860)]
            s = session("A", rows)
            short = session("A", [r for r in rows if not (r[1] in kinds[:3] and r[2] == 0)])
            for x in (s, short):
                x.navigation = [Transit(T + t, "A", "B") for t in (850, 2803, 4550)]
            complete = battles_for(Replay([s]), gap, extend)
            expected = battles_for(Replay([short]), gap, extend)
            assert [tuple(e for e in f.events if not zero_repair(e)) for f in complete] == [
                f.events for f in expected
            ]
            ids = Counter(id(e) for f in complete for e in f.events)
            assert all(n == 1 for n in ids.values())
            assert all(f.end <= f.ended_at for f in complete)


def change(pilot, *events):
    return Change(
        Path(pilot), Header(pilot, T - 20), 1, [Record(e.at, "combat", e) for e in events], live=True
    )


def test_buffer_joins_mirrors_one_for_one_without_delaying_alerts():
    fleet = LiveFleet()
    buf = PairBuffer()

    def tick(time, *changes):
        ready = buf.process(Batch(changes=list(changes), sampled=T + time), time)
        fleet.apply(ready)

    tick(0, change("A"), change("B"))
    out = Event(T, "armor_out", 416, "B", "II")
    inc = Event(T, "armor_in", 416, "A", "II")
    tick(0.01, change("A", out, out, Event(T, "scram_in", peer="Enemy"), Event(T, "hit_out", 750, "C")))
    a = fleet.sessions["A"]
    assert a.combat == 2 and snapshot("A", a, Pilot(), T, 5).alert == "受电子战"
    tick(0.05, change("B", inc))
    assert snapshot("A", a, Pilot(), T, 5).sums["armor_out"] == 416
    tick(0.15, change("B", inc))
    assert (
        snapshot("A", a, Pilot(), T, 5).sums["armor_out"]
        == snapshot("B", fleet.sessions["B"], Pilot(), T, 5).sums["armor_in"]
        == 832
    )
    assert a.combat == 4 and buf.pairs == 2 and not buf.waiting
    assert a.last_file_delay == pytest.approx(0.01, abs=1e-6)


def test_deadline_and_recovery_do_not_discard_or_duplicate():
    buf = PairBuffer()
    out = Event(T, "hit_out", 100, "B")
    inc = Event(T, "hit_in", 100, "A")

    def step(t, *changes):
        ready = buf.process(Batch(changes=list(changes), sampled=T + t), t)
        return [r.event for c in ready.changes for r in c.records]

    assert step(0, change("A", out), change("B")) == []
    assert not step(ALIGN_SECONDS - 0.01)
    assert step(ALIGN_SECONDS) == [out]
    assert step(1, change("B", inc)) == [inc]
    assert not step(1.1) and buf.timeouts == 1 and not buf.waiting
    assert not step(1.2, change("A", out))
    broken = change("B")
    broken.error = "日志已移除"
    assert step(1.3, broken) == [out]
    assert step(1.4, change("A", out)) == [out]
    assert not step(2)
