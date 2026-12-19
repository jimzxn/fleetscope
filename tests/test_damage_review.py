"""Damage drill-down, neutralizer reference history and anonymous replay exports."""

import csv
from pathlib import Path

import pytest

from fleetscope.battles import battles_for
from fleetscope.damage import CLASS_FIELDS, IN_CLASS_FIELDS, damage_peers, group_damage
from fleetscope.details import capacitor
from fleetscope.diagnostics import field_report
from fleetscope.engine import Session, snapshot
from fleetscope.events import Event, Header, Record, parse_combat, weapon_class
from fleetscope.neutralizers import NeutUse
from fleetscope.profiles import Pilot
from fleetscope.replay import Replay
from fleetscope.trends import NEUT, Series

T = 1790000000


def track(*rows, pilot="Me", start=0):
    session = Session(Header(pilot, T + start), Path("private-source.txt"))
    for t, event in rows:
        if isinstance(event, str):
            event = parse_combat(T + t, event)
        assert event and event.at == T + t
        session.append(Record(T + t, "combat", event))
    return session


def neut(t, n, target="One", module="Medium II"):
    return t, Event(T + t, "neut_out", n, target, module)


def series_for(*sessions, combined=False):
    replay = Replay(list(sessions))
    battle = next(f for f in battles_for(replay) if f.pilot == sessions[0].pilot)
    return Series(replay, battle, combined)


@pytest.mark.parametrize("incoming", [False, True])
def test_damage_peers_follow_direction_ship_and_exact_group(incoming):
    side = "from" if incoming else "to"
    other = "to" if incoming else "from"
    miss = "Ace misses you completely - Railgun II" if incoming else "Your Railgun II misses Ace completely"
    s = track(
        (0, f"500 {side} Outside[C](Merlin) - Railgun II - Hits"),
        (1, f"300 {side} Ace[C](Vargur) - Railgun II - Hits"),
        (1, f"150 {side} Ace[C](Vargur) - Beam Laser II - Grazes"),
        (1, f"100 {side} Ace[C](Merlin) - Railgun II - Hits"),
        (1, f"120 {side} Ace[C](Merlin) - Warrior II - Hits"),
        (2, f"300 {side} Bob[C](Vargur) - Railgun II - Hits"),
        (2, miss),
        (2, f"999 {other} Ace[C](Vargur) - Railgun II - Hits"),
        (3, f"1 {side} NPC - Hits"),
    )
    series = series_for(s)
    selected = series.select(1, 2, 2)
    events = series.between(selected)
    assert [g.total for g in group_damage(events, incoming=incoming)] == [850, 120]
    rows = damage_peers(events, "class", "炮台", incoming=incoming)
    assert [(r.name, r.hull, r.total, r.hits, r.misses) for r in rows] == [
        ("Ace", "Vargur", 450, 2, 0),
        ("Bob", "Vargur", 300, 1, 0),
        ("Ace", "Merlin", 100, 1, 0),
        ("Ace", "", 0, 0, 1),
    ]
    assert rows[0].share(850) == "52.9%"
    assert sum(g.total for g in damage_peers(events, "weapon", "Railgun II", incoming=incoming)) == 700
    assert damage_peers(events, "quality", "擦伤", incoming=incoming)[0].total == 150
    assert damage_peers(events, "quality", "未命中", incoming=incoming)[0].share(0) == "—"
    assert not damage_peers(events, "class", "未知", incoming=incoming)
    assert damage_peers(s.events, "class", "未知", incoming=incoming)[0].name == "NPC"
    classes = series.damage_curves(selected, incoming=incoming)
    assert list(classes["炮台"]) == [525, 425]
    assert list(classes["无人机"]) == [60, 60]
    assert series.damage_totals(1, 2, incoming=incoming)["炮台"] == 850


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Skimmer AB-42", "无人机"),
        ("Arabellata CD-123", "无人机"),
        ("Heavy Energy Beam", "炮台"),
        ("Gauss Gun", "炮台"),
        ("Accelerator Cannon", "炮台"),
        ("", "未知"),
        ("Unlisted named item", "其他"),
    ],
)
def test_classify_additional_weapon_names(name, expected):
    assert weapon_class(name) == expected


def test_neut_reference_ignores_future_events_and_includes_zeros_across_targets():
    s = track(
        neut(0, 0),
        neut(1, 100),
        neut(2, 20, "Two", "  medium   II  "),
        neut(2, 0, "Two"),
        neut(2, 55, "Two", "Small I"),
        neut(3, 400),
        (2, Event(T + 2, "neut_in", 555, "Two", "Medium II")),
        (2, Event(T + 2, "neut_other", 500, "Two", "Medium II")),
        (2, Event(T + 2, "drain_out", 777, "Two", "Medium II")),
    )
    series = series_for(s)
    assert series.select(0, 0).neut_use.efficiency == "待标定"
    assert series.select(0, 1).neut_use.efficiency == "50.00%"
    view = series.select(1, 2)
    assert view.neut_use == NeutUse(175, 355, 4, 1)
    assert view.neut_use.efficiency == "49.30%"
    assert dict(series.neut_breakdown(view)) == {"One": NeutUse(100, 100, 1), "Two": NeutUse(75, 255, 3, 1)}
    assert dict(series.neut_breakdown(view, by_module=True)) == {
        "Medium II": NeutUse(120, 300, 3, 1),
        "Small I": NeutUse(55, 55, 1),
    }
    assert series.select(2, 2).neut_use == NeutUse(75, 255, 3, 1)
    assert series.select().neut_use == NeutUse(575, 2055, 6, 2)
    assert series.select(1, 2).neut_use == snapshot("Me", s, Pilot(), T + 2, 2).neut_use
    assert series.select(2, 2).stats[4].total == 222


def test_neut_listener_session_boundaries_and_overlapping_header():
    reference = track((0, "40 to Other - Hits"), (10, "1 to Other - Hits"), neut(5, 200))
    a = track(neut(0, 100), neut(1, 50), pilot="Other")
    b = track(neut(4, 20), neut(6, 10), pilot="Other", start=5)
    series = series_for(reference, a, b, combined=True)
    assert series.select().neut_use == NeutUse(380, 440, 5)
    assert series.select(4, 6).neut_use == NeutUse(230, 240, 3)
    assert series_for(b).select().neut_use == NeutUse(30, 40, 2)
    assert series_for(reference, a, b).select().neut_use == NeutUse(200, 200, 1)
    assert series.select(7, 10).neut_use.efficiency == "—"


def test_neut_trim_late_peaks_and_unidentified_module():
    s = track(neut(1, 20), neut(5, 60), neut(3, 80), neut(3, 100), neut(500, 0), neut(501, 50))
    assert series_for(s).select().neut_use == NeutUse(50, 200, 2, 1)
    s.trim(T + 501)
    assert len(s.events) == 2
    assert snapshot("Me", s, Pilot(), T + 500, 1).neut_use.efficiency == "0.00%"
    assert snapshot("Me", s, Pilot(), T + 501, 2).neut_use.efficiency == "25.00%"
    missing = track(neut(0, 40), (1, "<color=0xff7fffff>50 GJ</color> energy neutralized Two"))
    use = series_for(missing).select().neut_use
    assert use.actual == 90 and use.uncalibrated == 1 and use.percent is None
    assert use.efficiency == "待标定" and "缺少模块名" in use.description


def test_neut_csv_incoming_columns_and_anonymous_window(tmp_path):
    s = track(
        (0, "50 from Private Pilot[C](Vargur) - Beam Laser II - Hits"),
        (1, "100 from Private Pilot[C](Curse) - Warrior II - Hits"),
        (2, "25 from NPC - Hits"),
        neut(0, 0),
        neut(1, 200),
        neut(2, 45, "Two"),
        (2, Event(T + 2, "cap_low", 1, module="Private Module")),
    )
    series = series_for(s)
    path = tmp_path / "out.csv"
    series.write_csv(path, series.select(window=2))
    text = path.read_text(encoding="utf-8-sig")
    rows = list(csv.DictReader(text.splitlines()))
    assert len(rows[0]) == 66 and list(rows[0])[39:47] == list(IN_CLASS_FIELDS.values())
    assert list(rows[0])[23:31] == list(CLASS_FIELDS.values())
    assert rows[0]["window_neut_efficiency_pct"] == rows[0]["window_neut_reference_gj"] == ""
    assert rows[1]["window_neut_zero"] == "1" and rows[1]["window_neut_attempts"] == "2"
    assert float(rows[1]["window_neut_efficiency_pct"]) == 50
    assert float(rows[1]["in_turret_damage_per_s"]) == 25 and float(rows[1]["in_turret_damage"]) == 0
    assert float(rows[2]["in_unknown_damage"]) == 25 and float(rows[2]["in_drone_damage_per_s"]) == 50
    assert float(rows[2]["window_neut_efficiency_pct"]) == 61.25
    assert float(rows[2]["window_neut_reference_gj"]) == 400
    series.write_csv(path, series.select(2, 2, 2))
    assert list(csv.DictReader(path.read_text(encoding="utf-8-sig").splitlines())) == rows[2:]
    state = snapshot("Me", s, Pilot(), T + 2, 2, live=False)
    detail = capacitor(state, Pilot())
    assert all(len(row) == len(detail.headers) == 7 for row in detail.rows)
    assert {row[-1][0] for row in detail.rows} == {"100.00%", "22.50%", "—"}
    assert "61.25%" in detail.note
    report = field_report(state, False)
    assert report["window"]["out_neut_efficiency_pct"] == 61.25
    assert series.select().stats[NEUT].total == 245
    for identifier in ("Private Pilot", "private-source", "Vargur", "Medium II", "Warrior II", "Curse"):
        assert identifier not in text and identifier not in str(report)
