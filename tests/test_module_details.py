"""Direction-safe module groups and incoming capacitor statistics."""

import csv
from pathlib import Path

import pytest

from fleetscope.battles import battles_for
from fleetscope.details import capacitor, repairs
from fleetscope.diagnostics import field_report
from fleetscope.engine import Session, snapshot
from fleetscope.events import Event, Header, Record, parse_combat
from fleetscope.modules import CAP_MODULES, EW_MODULES, MODULE_KINDS, snapshot_group
from fleetscope.neutralizers import IncomingNeutUse
from fleetscope.profiles import Pilot
from fleetscope.replay import Replay
from fleetscope.trends import IN_NEUT, NET, NEUT, Series

T = 1790001000


def session(*rows, owner="Listener", start=0):
    s = Session(Header(owner, T + start), Path("private.txt"))
    for row in rows:
        sec, *data = row
        e = parse_combat(T + sec, data[0]) if len(data) == 1 else Event(T + sec, *data)
        assert e is not None
        s.append(Record(T + sec, "combat", e))
    return s


def timeline(*sessions, combined=False):
    r = Replay(list(sessions))
    return Series(r, next(f for f in battles_for(r) if f.pilot == sessions[0].pilot), combined)


def test_incoming_positive_magnitude_signed_once_and_csv(tmp_path):
    s = session(
        (0, "<color=0xffe57f7f>200 GJ</color> energy neutralized Ace[C](Curse) - Medium II"),
        (0, "<color=0xff7fffff>40 GJ</color> energy neutralized Ace[C](Curse) - Medium II"),
        (1, "<color=0xffe57f7f>0 GJ</color> energy neutralized Ace[C](Curse) - Medium II"),
        (1, "<color=0xffe57f7f>30 GJ</color> energy neutralized Bob[C](Bhaalgorn) - Medium II"),
        (1, "500 GJ energy neutralized Ace[C](Curse) - Medium II"),
        (1, "-25 GJ energy drained to Bob[C](Bhaalgorn) - Nos I"),
        (1, "+11 GJ energy drained from Ace[C](Curse) - Nos I"),
        (1, "100 remote capacitor transmitted by Ally[C](Guardian) - Cap II"),
        (1, "200 remote capacitor transmitted to Ally[C](Guardian) - Cap II"),
        (2, "1 from NPC - Hits"),
    )
    series = timeline(s)
    v = series.select(window=2)
    assert [x.total for x in v.stats[NET:]] == [-144, 40, 230]
    assert list(v.curves[IN_NEUT]) == [200, 0, 0]
    assert v.stats[IN_NEUT].mean == 200 and v.stats[IN_NEUT].covered == 1
    assert list(v.curves[NET]) == [-100, -72, 28]
    assert v.in_neut_use == IncomingNeutUse(230, 430, 3, 1)
    assert list(series.in_neut_count) == [0, 1, 3, 3]
    cut = series.select(1, 1, window=2)
    assert cut.in_neut_use == IncomingNeutUse(30, 230, 2, 1)
    assert cut.stats[IN_NEUT].total == 30 and cut.stats[IN_NEUT].mean is None
    assert cut.stats[NEUT].total == 0
    assert series.breakdown(cut, IN_NEUT, by_module=True) == [("Medium II", 2, 30)]
    assert len(series.module_groups(v, CAP_MODULES)) == 6
    x = snapshot(s.pilot, s, Pilot(), T + 1, 2)
    assert x.in_neut_use == v.in_neut_use and x.net == -72
    report = field_report(x, False)
    assert report["window"]["in_neut_gj_s"] == 200
    assert report["window"]["in_neut_efficiency_pct"] == pytest.approx(100 * 230 / 430, abs=1e-4)
    assert sum(row.get("net_gj", 0) for row in report["active_seconds"]) == -144
    assert sum(row.get("in_neut_gj", 0) for row in report["active_seconds"]) == 230
    path = tmp_path / "details.csv"
    series.write_csv(path, cut)
    text = path.read_text("utf-8-sig")
    (row,) = csv.DictReader(text.splitlines())
    assert list(row)[59:] == [
        "in_neut_gj",
        "in_neut_gj_per_s",
        "in_neut_count",
        "window_in_neut_attempts",
        "window_in_neut_zero",
        "window_in_neut_reference_gj",
        "window_in_neut_efficiency_pct",
    ]
    assert list(row.values())[59:65] == ["30.0", "", "2", "3", "1", "430.0"]
    assert float(row["window_in_neut_efficiency_pct"]) == pytest.approx(100 * 230 / 430)
    assert float(row["external_net_gj"]) == 56 and float(row["out_neut_gj"]) == 0
    for private in ("Ace", "Curse", "Medium II", "Bhaalgorn", "private.txt", "Nos I"):
        assert private not in text and private not in str(report)


def test_module_then_peer_and_reverse_use_the_same_selection_and_history():
    s = session(
        (0, "neut_out", 120, "A", "Medium II", "Hurricane"),
        (1, "neut_out", 60, "B", "Medium II", "Hurricane"),
        (1, "neut_out", 0, "B", "  medium  ii ", "Hurricane"),
        (1, "neut_out", 45, "B", "Small I", "Hurricane"),
        (2, "neut_out", 30, "B", "Medium II", "Curse"),
        (2, "neut_out", 90, "A", "Medium II", "Hurricane"),
        (2, "neut_in", 500, "B", "Medium II", "Curse"),
        (3, "neut_out", 999, "B", "Medium II", "Curse"),
    )
    series = timeline(s)
    view = series.select(1, 2, 30)
    main, small = series.module_groups(view, {"neut_out"})
    assert main.name == "Medium II" and small.name == "Small I"
    assert main.use.efficiency == "37.50%"
    assert [
        (p.first.peer, p.first.hull, p.use.actual, p.use.zeros, p.use.efficiency) for p in main.details()
    ] == [
        ("A", "Hurricane", 90, 0, "75.00%"),
        ("B", "Hurricane", 60, 1, "25.00%"),
        ("B", "Curse", 30, 0, "25.00%"),
    ]
    targets = series.module_groups(view, {"neut_out"}, by_module=False)
    assert [(g.name, g.use.actual, g.use.possible) for g in targets[0].details()] == [
        ("Medium II", 60, 240),
        ("Small I", 45, 45),
    ]
    x = snapshot(s.pilot, s, Pilot(), T + 2, 2)
    live = snapshot_group(x, "neut_out", "MEDIUM ii", 2)
    assert [(g.name, g.use) for g in live.details()] == [(g.name, g.use) for g in main.details()]
    assert live.rate(2) == 60  # A's prior round closed at second 2
    assert main.rate(2) == 45  # A covers second 1, B in the Curse covers second 2
    assert snapshot_group(x, "neut_in", "Medium II", 2).use.actual == 500
    assert snapshot_group(x, "neut_other", "Medium II", 2) is None
    assert snapshot_group(x, "neut_out", "unknown", 2) is None


@pytest.mark.parametrize("kind", ["neut_in", "transfer_out", "armor_in", "shield_out"])
def test_inspector_and_nested_rows_use_same_module_spelling_key(kind):
    s = session(
        (0, kind, 120, "Pilot", "Medium II", "Guardian"),
        (1, kind, 0, "Pilot", "  medium   ii ", "Guardian"),
    )
    x = snapshot(s.pilot, s, Pilot(), T + 1, 2)
    if kind in CAP_MODULES:
        panel = capacitor(x, Pilot())
    else:
        panel = repairs(x, Pilot(), incoming=kind.endswith("_in"))
    assert panel.module_rows == {0: (kind, "Medium II")}
    nested = snapshot_group(x, *panel.module_rows[0], 2)
    assert nested.use.attempts == 2 and nested.use.zeros == 1
    assert nested.use.efficiency == panel.rows[0][-1][0] == "50.00%"


def test_incoming_source_ship_and_missing_hull_have_independent_references():
    s = session(
        (0, "neut_in", 150, "A", "M", "Curse"),
        (1, "neut_in", 10, "A", "M", "Hurricane"),
        (1, "neut_in", 60, "B", "M", "Curse"),
        (1, "neut_in", 50, "A", "M", "Curse"),
        (1, "neut_in", 40, "A", "M", ""),
        (1, "neut_in", 0, "A", "M", "Curse"),
        (2, "neut_in", 300, "B", "M", "Curse"),
    )
    series = timeline(s)
    view = series.select(1, 1)
    assert view.in_neut_use == IncomingNeutUse(160, 410, 5, 1)
    (module,) = series.module_groups(view, {"neut_in"})
    assert [(p.name, p.use.actual, p.use.possible) for p in module.details()] == [
        ("B · Curse", 60, 60),
        ("A · Curse", 50, 300),
        ("A", 40, 40),
        ("A · Hurricane", 10, 10),
    ]
    assert series.select().in_neut_use.possible == 1100
    assert series.select(1, 1).in_neut_use == view.in_neut_use


@pytest.mark.parametrize(
    "kind",
    [
        "neut_in",
        "neut_out",
        "armor_in",
        "armor_out",
        "shield_in",
        "shield_out",
        "transfer_in",
        "transfer_out",
        "drain_in",
        "drain_out",
    ],
)
def test_directed_modules_never_merge_by_name_and_clip_before_future_peak(kind):
    reverse = kind.rsplit("_", 1)[0] + ("_out" if kind.endswith("_in") else "_in")
    s = session(
        (0, kind, 100, "Peer", "Shared", "Guardian"),
        (1, kind, 50, "Peer", "Shared", "Guardian"),
        (1, reverse, 400, "Peer", "Shared", "Guardian"),
        (2, kind, 200, "Peer", "Shared", "Guardian"),
    )
    series = timeline(s)
    groups = series.module_groups(series.select(1, 1), MODULE_KINDS)
    assert len(groups) == 2
    row = next(g for g in groups if g.first.kind == kind)
    assert row.use.actual == 50 and row.use.efficiency == "50.00%"
    assert row.details()[0].first.hull == "Guardian"
    x = snapshot(s.pilot, s, Pilot(), T + 1, 1)
    assert snapshot_group(x, kind, "Shared", 1).use == row.use
    if kind in CAP_MODULES:
        panel = capacitor(x, Pilot())
    else:
        panel = repairs(x, Pilot(), incoming=kind.endswith("_in"))
    index = next(i for i, key in panel.module_rows.items() if key == (kind, "Shared"))
    assert panel.rows[index][-1][0] == "50.00%"


def test_neut_in_zero_missing_baseline_trim_and_new_session(tmp_path):
    s = session(
        (0, "neut_in", 0, "A", "Module"),
        (5, "neut_in", 50, "A", "Module"),
        (4, "neut_in", 80, "A", "Module"),
        (501, "neut_in", 0, "A", "Module"),
        (502, "neut_in", 40, "A", "Module"),
    )
    replay = Replay([s])
    early = Series(replay, battles_for(replay)[-1])
    zero = early.select(0, 0)
    assert zero.in_neut_use.efficiency == "待标定"
    path = tmp_path / "zero.csv"
    early.write_csv(path, zero)
    (row,) = csv.DictReader(path.read_text("utf-8-sig").splitlines())
    assert row["window_in_neut_reference_gj"] == row["window_in_neut_efficiency_pct"] == ""
    assert early.select(5, 5).in_neut_use.possible == 80
    s.trim(T + 502)
    assert snapshot(s.pilot, s, Pilot(), T + 501, 1).in_neut_use.efficiency == "0.00%"
    assert timeline(s).select().in_neut_use.efficiency == "25.00%"
    s2 = session((505, "neut_in", 20, "A", "Module"), (506, "neut_in", 10, "A", "Module"), start=505)
    assert timeline(s, s2).select().in_neut_use == IncomingNeutUse(30, 40, 2, 0)
    missing = session((0, "neut_in", 80, "A", ""), (0, "neut_in", 50, "", "Module"))
    assert timeline(missing).select().in_neut_use.uncalibrated == 2


def test_same_module_multi_listener_weighting_and_ewar():
    a = session(
        (0, "neut_in", 90, "X", "M", "Ship"),
        (0, "point_in", 0, "A", "", "Ship"),
        (0, "scram_seen", 0, "Witness", "", "Ship"),
        (2, "neut_in", 0, "X", "M", "Ship"),
    )
    b = session((1, "neut_in", 10, "X", "M", "Ship"), (1, "point_in", 0, "Y", "", "Boat"), owner="Second")
    s = timeline(a, b, combined=True)
    v = s.select()
    (m,) = s.module_groups(v, {"neut_in"})
    assert m.use == IncomingNeutUse(100, 190, 3, 1)
    assert m.details("Listener")[0].use.efficiency == "50.00%"
    assert m.details("Second")[0].use.efficiency == "100.00%"
    (ew,) = s.module_groups(v, EW_MODULES)
    assert ew.first.kind == "point_in" and ew.use.attempts == 2
    assert {x.first.peer for x in ew.details()} == {"A", "Y"}
    assert ew.use.percent is None
