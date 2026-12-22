"""Cross-check round boundaries in the dashboard, battle views, module rows and CSV."""

import csv
from pathlib import Path

import pytest

from fleetscope.battles import battles_for
from fleetscope.details import capacitor, repairs
from fleetscope.engine import Session, snapshot
from fleetscope.events import Event, Header, Record, parse_record, timestamp
from fleetscope.modules import snapshot_group
from fleetscope.profiles import Pilot
from fleetscope.replay import Replay
from fleetscope.trends import IN_NEUT, NET, NEUT, Series

T = timestamp("2026.01.01 00:00:00")


def track(*rows, owner="Me"):
    session = Session(Header(owner, T), Path("rounds.txt"))
    for sec, *data in rows:
        session.append(Record(T + sec, "combat", Event(T + sec, *data)))
    return session


def battle(session, *others):
    replay = Replay([session, *others])
    fight = next(f for f in battles_for(replay) if f.pilot == session.pilot)
    return Series(replay, fight, combined=bool(others))


@pytest.mark.parametrize(
    "kind,lane,field,csv_name",
    [
        ("armor_in", 2, "rep_in", "received_hp"),
        ("shield_out", 3, "rep_out", "sent_hp"),
        ("neut_out", NEUT, "neut_out", "out_neut_gj"),
        ("neut_in", IN_NEUT, "neut_in", "in_neut_gj"),
    ],
)
def test_complete_rounds_crop_pending_zero_and_csv(kind, lane, field, csv_name, tmp_path):
    session = track(
        (0, kind, 416, "Peer", "Item II"),
        (0, kind, 416, "Peer", "item  ii"),
        (6, kind, 0, "Peer", "Item II"),
        (0, kind, 416, "Peer", "Item II"),  # late delivery
        (14, kind, 13, "Peer", "Item II"),
    )
    series = battle(session)
    view = series.select(window=5)
    assert view.stats[lane].total == 1261
    assert view.stats[lane].mean == 1248 / 14
    assert view.stats[lane].peak == 208
    assert view.stats[lane].covered == 14
    assert series.round_terms(lane, 4) == [(1248, 6)]
    assert series.round_terms(lane, 6) == [(0, 8)]
    assert series.round_terms(lane, 14) == []
    assert [view.rate_at(lane, i) for i in range(15)] == [208] * 6 + [0] * 8 + [None]
    assert series.select(window=120).stats[lane] == view.stats[lane]
    assert series.select(4, 9).stats[lane].mean == 416 / 6
    middle = series.select(1, 3)
    assert middle.stats[lane].total == 0 and middle.stats[lane].mean == 208
    (row,) = series.module_groups(middle, {kind}, include_covered=True)
    assert row.use.attempts == 0 and row.rate(3) == row.details()[0].rate(3) == 208
    assert series.select(14, 14).stats[lane].mean is None
    assert getattr(snapshot("Me", session, Pilot(), T, 5), field) is None
    for width in (5, 10, 30):
        state = snapshot("Me", session, Pilot(), T + 6, width)
        assert getattr(state, field) == state.series({kind: 1}, 7, width)[-1] == 208
        assert getattr(snapshot("Me", session, Pilot(), T + 14, width), field) == 0
    assert getattr(snapshot("Me", session, Pilot(), T + 6, 5, cutoff=T + 1), field) is None
    path = tmp_path / "rates.csv"
    series.write_csv(path, view)
    rows = list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines()))
    assert [float(r[csv_name]) for r in rows] == [1248] + [0] * 13 + [13]
    assert [r[csv_name + "_per_s"] for r in rows] == ["208.0"] * 6 + ["0.0"] * 8 + [""]


def test_two_heavy_neuts_survive_short_window_without_changing_net_or_attempts():
    session = track(
        (0, "neut_in", 327, "A", "Heavy I"),
        (0, "neut_in", 327, "A", "Heavy II"),
        (24, "neut_in", 200, "A", "Heavy I"),
        (24, "neut_in", 310, "A", "Heavy II"),
    )
    series = battle(session)
    v = series.select()
    assert series.round_terms(IN_NEUT, 4) == [(654, 24)]
    assert v.stats[IN_NEUT].mean == 27.25 and v.stats[NET].total == -1164
    s = snapshot("Me", session, Pilot(), T + 36, 5)
    assert s.neut_in == 27.25 and s.net == 0 and not s.in_neut_use.attempts
    assert s.series({"neut_in": 1}, 13, 5) == [27.25] * 13
    panel = capacitor(s, Pilot())
    assert len(panel.rows) == 2 and all(row[-1][0] == "—" for row in panel.rows)
    group = snapshot_group(s, "neut_in", "Heavy I", 5)
    assert group.rate(5) == 327 / 24 and group.use.attempts == 0
    assert snapshot("Me", session, Pilot(), T + 48, 5).neut_in == 0


def test_independent_operators_and_overlaps_cover_each_second_once():
    a = track(
        (0, "armor_in", 60, "X", "M", "One"),
        (1, "armor_in", 999, "X", "M", "Two"),
        (2, "armor_in", 15, "Y", "M", "One"),
        (5, "armor_in", 35, "Y", "M", "One"),
        (6, "armor_in", 999, "X", "M", "One"),
        (8, "hit_in", 12),
    )
    b = track((1, "armor_in", 30, "X", "M", "One"), (4, "armor_in", 9, "X", "M", "One"), owner="B")
    series = battle(a, b)
    view = series.select()
    assert list(view.curves[2]) == [10, 20, 25, 25, 15, 10, 0, 0, 0]
    (module,) = series.module_groups(view, {"armor_in"})
    assert module.rate(9) == view.stats[2].mean == 105 / 6
    assert sorted(g.rate(9) for g in module.details("B")) == [10]
    assert snapshot("Me", a, Pilot(), T + 6, 5).rep_in == 15


def test_stacked_repairers_cross_second_and_consecutive_single_rounds():
    records = [(t, "armor_out", 100, "X", "M") for t in [0, 0, 0, 6, 6, 6, 12, 13, 13, 18]]
    s = track(*records)
    view = battle(s).select()
    assert list(view.curves[3]) == [50] * 18 + [0]
    assert view.repair_use.attempts == 10 and view.repair_use.actual == 1000
    state = snapshot("Me", s, Pilot(), T + 18, 5)
    assert state.rep_out == 50 and repairs(state, Pilot()).rows[0][4] == "50.00"
    fast = track(*[(t, "armor_out", 60 + t, "X", "M") for t in range(5)])
    assert list(battle(fast).select().curves[3]) == [60, 61, 62, 63, 0]


def test_jump_and_relogin_do_not_close_another_round():
    a = track((0, "neut_out", 200, "X", "M"))
    a.append(parse_record("[ 2026.01.01 00:00:01 ] (None) Jumping from Alpha to Beta"))
    a.append(Record(T + 2, "combat", Event(T + 2, "neut_out", 100, "X", "M")))
    assert snapshot("Me", a, Pilot(), T + 2, 5).neut_out is None
    ref = track((0, "hit_in", 100), (6, "hit_in", 10), owner="Other")
    relog = Session(Header("Me", T + 4), Path("second.txt"))
    relog.append(Record(T + 5, "combat", Event(T + 5, "neut_out", 100, "X", "M")))
    view = battle(ref, a, relog).select()
    assert view.stats[NEUT].total == 400 and view.stats[NEUT].mean is None
