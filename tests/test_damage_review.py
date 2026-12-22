"""Damage drill-down, neutralizer reference history and anonymous replay exports."""

import csv
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from fleetscope.battles import battles_for
from fleetscope.damage import CLASS_FIELDS, IN_CLASS_FIELDS, damage_peers, group_damage
from fleetscope.damage_types import (
    HYBRID_DEFAULT,
    LASER_DEFAULT,
    TYPE_BARS,
    Split,
    damage_profile,
    damage_type,
    type_bar,
    type_breakdown,
    type_totals,
)
from fleetscope.details import capacitor
from fleetscope.diagnostics import field_report
from fleetscope.engine import Session, snapshot
from fleetscope.events import Event, Header, Record, parse_combat, weapon_class
from fleetscope.neutralizers import NeutUse
from fleetscope.profiles import Pilot
from fleetscope.replay import Replay
from fleetscope.rufa_client import DB_SHA, discover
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


@pytest.mark.parametrize(
    "module, profile, column",
    [
        ("Caldari Navy Mjolnir Heavy Missile", "电磁", "电磁"),
        ("inferno   fury heavy missile", "热能", "热能"),
        ("Scourge Javelin XL Torpedo", "动能", "动能"),
        ("Nova Rage Rocket", "爆炸", "爆炸"),
        ("Acolyte II", "电磁", "电磁"),
        ("Federation Navy Garde", "热能", "热能"),
        ("Warden II", "动能", "动能"),
        ("Republic Fleet Warrior", "爆炸", "爆炸"),
        ("Einherji II", "爆炸", "爆炸"),
        ("Large EMP Smartbomb II", "电磁", "电磁"),
        ("Scorch Bomb", "热能", "热能"),
        ("'Oblivion' Kinetic Doomsday", "动能", "动能"),
        ("Large Proton Smartbomb II", "爆炸", "爆炸"),
        ("'Augmented' Vespa", "热能 + 动能", "混合"),
        ("‘Integrated’ Warrior", "动能 + 爆炸", "混合"),
        ("Arabellata SW-900-I", "电磁 + 热能", "混合"),
        ("Gecko", "四属性混合", "混合"),
        ("425mm Railgun II", "热能 + 动能", "混合"),
        ("Heavy Entropic Disintegrator II", "热能 + 爆炸", "混合"),
        ("Medium Vorton Projector II", "电磁 + 动能", "混合"),
        ("800mm Repeating Cannon II", "射弹 · 弹种不详", "混合"),
        ("Republic Fleet EMP L", "电磁 + 动能 + 爆炸", "混合"),
        ("Imperial Navy Radio L", "电磁", "电磁"),
        ("Heavy Beam Laser II", "激光 · 电磁或电热", "未分类"),
        ("Medium Breacher Pod Launcher", "突破者 · 无视抗性", "未分类"),
        ("Heavy Assault Missile", "未知", "未分类"),
        ("Inferno Heavy Missile Launcher II", "未知", "未分类"),
        ("Pilot Nova", "未知", "未分类"),
        ("", "未知", "未分类"),
    ],
)
def test_incoming_damage_profiles(module, profile, column):
    assert damage_type(module) == profile
    assert type_bar(profile) == column


def test_optional_pyfa_damage_attributes_match_offline_rules():
    """Use the pinned local catalog as an independent reference, never at runtime."""
    _, database = discover()
    if not database:
        pytest.skip("Optional Pyfa catalog not installed")
    path = Path(database)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != DB_SHA:
            pytest.skip("Different Pyfa catalog")
    attributes = {114: "电磁", 118: "热能", 117: "动能", 116: "爆炸"}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        items = db.execute("""
            SELECT t.typeName, t.typeName_zh, group_concat(a.attributeID || '=' || a.value)
            FROM invtypes t JOIN invgroups g USING (groupID) JOIN dgmtypeattribs a USING (typeID)
            WHERE t.published = 1 AND g.categoryID IN (7, 8, 18, 66)
              AND a.attributeID IN (114, 116, 117, 118) AND a.value > 0
            GROUP BY t.typeID
        """).fetchall()
        turrets = db.execute("""
            SELECT groupID, typeName, typeName_zh FROM invtypes
            WHERE published = 1 AND groupID IN (53, 55, 74, 1986, 4060)
        """).fetchall()
    assert len(items) == 1068 and len(turrets) == 642
    for group, name, zh in turrets:
        assert weapon_class(zh) == weapon_class(name) == ("电弧投射器" if group == 4060 else "炮台"), zh
        assert damage_profile(zh) == damage_profile(name), zh
        if group in (53, 74) and not name.startswith("Civilian "):
            assert damage_profile(name) == (LASER_DEFAULT if group == 53 else HYBRID_DEFAULT), name
    for name, zh, fields in items:
        present = {int(k): float(v) for k, v in (field.split("=") for field in fields.split(","))}
        expected = " + ".join(label for key, label in attributes.items() if key in present)
        assert damage_type(name) == ("四属性混合" if len(present) == 4 else expected), name
        profile = damage_profile(name)
        assert damage_profile(zh) == profile and weapon_class(zh) == weapon_class(name), zh
        assert not isinstance(profile, Split) or not profile.family, name
        bars = type_totals({profile: sum(present.values())})
        assert dict(bars) == pytest.approx({attributes[k]: v for k, v in present.items()}), name


@pytest.mark.parametrize(
    "weapon, weights",
    [
        ("Heavy Beam Laser II", (60, 40, 0, 0)),
        ("Mega Pulse Laser II", (60, 40, 0, 0)),
        ("Heavy Modulated Energy Beam I", (60, 40, 0, 0)),
        ("250mm Railgun II", (0, 40, 60, 0)),
        ("Heavy Neutron Blaster II", (0, 40, 60, 0)),
        ("425mm Prototype Gauss Gun", (0, 40, 60, 0)),
        ("125mm 'Scout' Accelerator Cannon", (0, 40, 60, 0)),
        ("Heavy Entropic Disintegrator II", (0, 60, 0, 40)),
        ("Imperial Navy Multifrequency L", (28, 20, 0, 0)),
        ("Scorch L", (36, 8, 0, 0)),
        ("Radio L", (20, 0, 0, 0)),
        ("Conflagration M", (1, 1, 0, 0)),
        ("Heavy Beam Laser II [Radio M]", (1, 0, 0, 0)),
        ("Mega Pulse Laser II, Scorch L", (9, 2, 0, 0)),
        ("425mm Railgun II (Caldari Navy Antimatter Charge L)", (0, 5, 7, 0)),
        ("Heavy Neutron Blaster II, Void M", (0, 1, 1, 0)),
        ("Caldari Navy Antimatter Charge L", (0, 20, 28, 0)),
        ("Void L", (0, 1, 1, 0)),
        ("Null L", (0, 6, 5, 0)),
        ("Civilian Light Electron Blaster", (0, 3, 2, 0)),
        ("Barrage M", (0, 0, 5, 6)),
        ("Republic Fleet EMP M", (9, 0, 1, 2)),
        ("GalvaSurge Condenser Pack M", (500, 0, 151, 0)),
        ("‘Augmented’ Vespa", (0, 13, 19, 0)),
        ("'Integrated' Hammerhead", (0, 19, 13, 0)),
        ("Praedormitan Missile", (0, 0, 1, 1)),
        ("Gecko", (1, 1, 1, 1)),
    ],
)
def test_incoming_ratio_uses_charge_then_weapon_family(weapon, weights):
    profile = damage_profile(weapon)
    expected = {k: w for k, w in zip(TYPE_BARS[:4], weights, strict=True) if w}
    for hp in (sum(weights), 0.05, 1111.25):
        amounts, estimates = type_breakdown({profile: hp})
        assert dict(amounts) == pytest.approx({k: hp * w / sum(weights) for k, w in expected.items()})
        assert amounts.total() == pytest.approx(hp)
        assert estimates == (amounts if len(expected) > 1 else {})


def test_profiles_keep_ratios_separate_before_aggregation_and_conserve_raw_hits():
    first = track(
        (0, "100 from One[C](Zealot) - Heavy Pulse Laser II - Hits"),
        (1, "110 from One[C](Zealot) - Scorch L - Grazes"),
        (2, "120 from Two[C](Eagle) - Antimatter Charge L - Hits"),
        (2, "32 from Two[C](Eagle) - 'Augmented' Vespa - Hits"),
        (2, "200 from Two[C](Eagle) - 250mm Railgun II - Smashes"),
        (2, "90 from One[C](Zealot) - Hammerhead II - Hits"),
        (2, "One misses you completely - Heavy Beam Laser II"),
        (2, "100 from Three - 800mm Repeating Cannon II - Hits"),
        (2, "10 from Four - Medium Vorton Projector II - Hits"),
        (2, "20 from Five - Medium Breacher Pod Launcher - Hits"),
        (2, "30 from Railgun II[C](Heavy Beam Laser II) - Hits"),
        (2, "999 to Three - Heavy Beam Laser II - Hits"),
    )
    series = series_for(first)
    view = series.select(0, 2)
    raw = series.between(view)
    live = snapshot("Me", first, Pilot(), T + 2, 3)
    assert live.damage_types == view.damage_types
    bars, estimates = type_breakdown(view.damage_types)
    assert bars == {"电磁": 150, "热能": 293, "动能": 209, "混合": 110, "未分类": 50}
    assert estimates == {"电磁": 150, "热能": 203, "动能": 209}
    assert bars.total() == live.sums["hit_in"] == view.stats[1].total == 812
    rows = group_damage(raw, "type", incoming=True)
    assert sum(g.hits for g in rows) == 10 and sum(g.misses for g in rows) == 1
    assert sum(g.total for g in rows) == 812
    for element in TYPE_BARS:
        peers = damage_peers(raw, "element", element, incoming=True)
        assert sum(p.total for p in peers) == bars[element]
        assert sum(p.estimated for p in peers) == estimates[element]
    peers = damage_peers(raw, "element", "热能", incoming=True)
    assert [(p.name, p.hits, p.total, p.estimated) for p in peers] == [
        ("One", 3, 150, 60),
        ("Two", 3, 143, 143),
    ]
    assert type_totals(series.select(1, 1, 120).damage_types) == {"电磁": 90, "热能": 20}


def test_incoming_types_conserve_hp_and_match_live_window_and_cutoff():
    s = track(
        (0, "900 from Prior - Warrior II - Hits"),
        (1, "120 from One[C](Drake) - Caldari Navy Scourge Heavy Missile - Hits"),
        (1, "40 from Two - <b>Hammerhead II</b> - Grazes"),
        (1, "30 from Two - 425mm Railgun II - Hits"),
        (2, "10.5 from Two - 425mm Railgun II - Hits"),
        (2, "10 from Warrior II[C](Nova) - Hits"),  # A name or a hull is not ammunition.
        (2, "Two misses you completely - Warrior II"),
        (2, "0 from One - Acolyte II - Hits"),
        (2, "99 to Two - Warrior II - Wrecks"),
        (2, Event(T + 2, "neut_in", 405, "One", "Warrior II")),
        (3, "700 from Future - Acolyte II - Hits"),
    )
    series = series_for(s)
    view = series.select(1, 2, 30)
    now = snapshot("Me", s, Pilot(), T + 2, 2)
    expected = {"动能": 120, "热能": 40, HYBRID_DEFAULT: 40.5, "未知": 10}
    assert now.damage_types == view.damage_types == series.select(1, 2, 1).damage_types == expected
    assert type_totals(now.damage_types) == {"动能": 144.3, "热能": 56.2, "未分类": 10}
    assert type_totals(expected).total() == now.incoming * 2 == view.stats[1].total == 210.5
    assert view.curves[1][-1] == (900 + 210.5) / 30
    assert snapshot("Me", s, Pilot(), T + 2, 5, cutoff=T + 2).damage_types == {
        HYBRID_DEFAULT: 10.5,
        "未知": 10,
    }
    assert not snapshot("Me", s, Pilot(), T + 8, 5).damage_types
    assert not snapshot("Me", s, Pilot(), T + 2, 5, directory_error="error").damage_types
    events = series.between(view)
    groups = group_damage(events, "type", incoming=True)
    assert sum(g.hits for g in groups) == 6 and sum(g.misses for g in groups) == 1
    assert next(g for g in groups if g.name == "爆炸").total == 0
    peers = damage_peers(events, "type", HYBRID_DEFAULT.label, incoming=True)
    assert [(p.name, p.hits, p.total) for p in peers] == [("Two", 2, 40.5)]


def test_incoming_types_are_combined_as_hp_and_cropped_to_selection():
    first = track((0, "800 from One - Acolyte I - Hits"), (2, "200 from Two - Warden II - Hits"))
    other = track(
        (1, "100 from Three - 220mm Vulcan AutoCannon II - Hits"),
        (1, "100 from Three - Ogre II - Hits"),
        (2, "500 to One - Hammerhead II - Hits"),
        (3, "999 from One - Warden II - Hits"),
        pilot="Support",
    )
    solo = series_for(first, other)
    combined = series_for(first, other, combined=True)
    assert solo.select(1, 1).damage_types == {}
    assert type_totals(combined.select(1, 2).damage_types) == {"动能": 200, "混合": 100, "热能": 100}
    all_hp = type_totals(combined.select().damage_types)
    assert all_hp["电磁"] / all_hp.total() == pytest.approx(2 / 3)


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
