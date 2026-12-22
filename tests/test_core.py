from dataclasses import asdict
from pathlib import Path

import pytest

from fleetscope.engine import Header, Session, matched_repairs, snapshot
from fleetscope.events import Event, Record, parse_combat, parse_header, parse_record, timestamp, weapon_class
from fleetscope.profiles import Fit, Pilot, RepGroup, Settings
from fleetscope.replay import demo_replay

BASE = timestamp("2026.01.01 00:00:00")
ACTOR = "<font size=14><u><b>Curse</b></u></font><b> [CORP]</b> <font size=12><color=0xFFFFFFFF> <b>Azure Star</b> -</color></font>"


def test_header_and_timestamp():
    body = b"\xef\xbb\xbf  Listener: Pilot One\r\n  Session Started: 2026.01.01 00:00:00\r\n"
    assert parse_header(body) == Header("Pilot One", BASE)
    assert parse_header(body[:-2]) is None
    assert parse_record(b"[ 2026.02.30 99:99:99 ] (combat) x") is None
    assert parse_record("[ 2026.01.01 00:00:00 ] (combat) ---").issue
    assert parse_record("[ 2026.01.01 00:00:00 ] (hint) Warp scramble attempt from Ion to you!").event is None


@pytest.mark.parametrize(
    ("raw", "kind", "amount"),
    [
        ("<color=0xffe57f7f><b>750 GJ</b> energy neutralized NPC - NPC", "neut_in", 750),
        ("<color=0xFF7FFFFF><b>1,050 GJ</b> energy neutralized NPC - Heavy Neutralizer", "neut_out", 1050),
        ("<color=0xff123456>25 GJ energy neutralized NPC", "neut_other", 25),
        ("25 GJ energy neutralized NPC", "neut_other", 25),
        ("-58 GJ energy drained to Pilot B - Nosferatu", "drain_in", 58),
        ("+6 GJ energy drained from Pilot B - Nosferatu", "drain_out", 6),
        ("-5 GJ energy drained from Pilot B - Nosferatu", "drain_other", 5),
        ("320 remote capacitor transmitted to Pilot B - Transmitter", "transfer_out", 320),
        ("351 remote capacitor transmitted by Pilot B - Transmitter", "transfer_in", 351),
        ("0 remote armor repaired to Pilot B - Armor II", "armor_out", 0),
        ("568 remote shield boosted by Pilot C - Shield II", "shield_in", 568),
        ("You're jammed by NPC - NPC", "ecm_in", 0),
        (ACTOR + " jammed - ECM II", "ecm_out", 0),
        ("Your target locks broken by NPC - Burst Jammer II", "lock_in", 0),
        ("Warp scramble attempt from Hunter to you!", "scram_in", 0),
        ("Warp disruption attempt from you to Hunter", "point_out", 0),
        ("Warp disruption attempt from Not you to Another", "point_seen", 0),
        ("Warp disruption attempt from Pilot One to You idiot", "point_seen", 0),
        ("Your group of Beam Laser II misses Foo completely - Beam Laser II", "miss_out", 0),
        ("84 NPC misses you completely - Beam Laser II", "miss_in", 0),
        ("0 from NPC - Grazes", "hit_in", 0),
        ("317 to Wreck of: D - X - Howitzer II - Glances Off", "hit_out", 317),
    ],
)
def test_combat(raw, kind, amount):
    e = parse_combat(BASE, raw)
    assert (e.kind, e.amount, e.at) == (kind, amount, BASE)


def test_rich_data():
    e = parse_combat(BASE, f"<color=0xffccff66><b>0</b> remote armor repaired to {ACTOR} - Remote Armor II")
    assert e.who == "Azure Star · Curse" and e.module == "Remote Armor II"
    e = parse_combat(BASE, f"Warp disruption attempt from {ACTOR} to {ACTOR.replace('Azure Star', 'you')}")
    assert e.kind == "point_seen" and e.peer == "Azure Star" and e.target == "you"
    e = parse_combat(BASE, "260 from Azure Star[ABC](Gnosis) - 425mm AutoCannon II - Grazes")
    assert e.peer == "Azure Star" and e.hull == "Gnosis" and e.module == "425mm AutoCannon II"
    assert weapon_class(e.module) == "炮台"
    assert weapon_class("Caldari Navy Wasp") == "无人机"
    assert weapon_class("Scourge Heavy Missile") == "导弹"
    assert weapon_class("Huntsman SW-600-I") == "无人机"
    assert weapon_class("Medium Vorton Projector II") == "电弧投射器"
    assert weapon_class("Large Plasma Smartbomb") == "立体炸弹"
    assert weapon_class("'Oblivion' Kinetic Doomsday") == "末日武器"
    assert weapon_class("Unrecognised device") == "其他"
    assert weapon_class("") == "未知"


def test_cap_warning():
    r = parse_record(
        "[ 2026.01.01 00:00:00 ] (notify) Laser II requires 14.5 units of charge. The capacitor has only 3.2 units."
    )
    assert r.event.kind == "cap_low" and r.event.amount == 3.2 and r.event.required == 14.5


def test_demo_and_seek():
    demo = demo_replay()
    p = next(iter(demo.demo))
    s = snapshot(p, demo.at(p), demo.demo[p], demo.now, 10, live=False)
    assert s.rep_out == 801 / 4 and s.efficiency == pytest.approx(100 / 3) and s.rep_in == 600 / 21
    assert s.neut_in == 155 / 5
    assert s.repair_use.zeros == 2 and s.repair_use.possible == 3 * 801
    assert len([e for e in s.events if e.kind == "armor_out"]) == 3 and not s.alert
    assert s.last_ew.kind == "scram_in" and s.margin == pytest.approx(-19.4)
    before = demo.now
    demo.playing = True
    demo.speed = 5
    demo.step(1)
    assert demo.now == before + 5
    demo.jump(-1)
    assert demo.now < before + 5
    demo.seek(demo.end + 20)
    assert demo.now == demo.end and not demo.playing
    demo.seek(demo.start - 50)
    assert demo.now == demo.start
    assert matched_repairs([t[0] for t in demo.tracks.values()])[0] > 40


def session(items):
    sess = Session(Header("A", BASE), Path("pilot.txt"))
    for dt, kind, n in items:
        at = BASE + dt
        sess.append(Record(at, "combat", Event(at, kind, n, "B")), BASE + dt + 0.5, live=True)
    return sess


@pytest.mark.parametrize("width", [5, 10, 30])
def test_windows(width):
    cases = [
        (0, "armor_out", 100),
        (width - 1, "armor_out", 5),
        (width, "shield_out", 90),
        (width, "shield_out", 90),
        (2 * width, "armor_out", 5),
        (2 * width - 1, "shield_in", 50),
        (2 * width - 1, "armor_out", 0),
    ]
    data = session(cases)
    assert snapshot("A", data, Pilot(), BASE + 2 * width - 2, width).efficiency == pytest.approx(18500 / 280)
    s = snapshot("A", data, Pilot(), BASE + 2 * width - 1, width)
    assert s.rep_out == 5 / width and s.efficiency == pytest.approx(18000 / 280) and s.rep_in is None
    assert s.series({"shield_out": 1}, 45, width)[-1] is None
    assert s.series({"armor_out": 1, "shield_out": 1}, 45, width)[-1] == s.rep_out
    assert snapshot("A", data, Pilot(), BASE + 2 * width - 1, width, cutoff=BASE + width + 1).efficiency == 0
    assert snapshot("A", data, Pilot(), BASE + 3 * width, width).rep_out == 0
    assert not snapshot("A", data, Pilot(), BASE + 200, width).enabled


def test_cap_apply_and_alert_scope():
    data = session(
        [
            (10, "transfer_in", 100),
            (10, "drain_out", 20),
            (11, "neut_in", 250),
            (11, "drain_in", 20),
            (12, "neut_out", 10000),
            (12, "neut_other", 50),
            (14, "transfer_out", 500),
            (15, "hit_out", 11000),
            (16, "hit_in", 500),
            (17, "point_seen", 0),
            (18, "point_out", 0),
            (19, "scram_in", 0),
        ]
    )
    p = Pilot(fits=[Fit("A", peak=65, regular=55, ship_dps=1000)], selected=0)
    s = snapshot("A", data, p, BASE + 19, 10)
    assert s.net == -15 and s.margin == -5 and s.dps == 1100 and s.apply == 110 and s.incoming == 50
    assert s.alert == "受电子战" and s.last_ew.kind == "scram_in" and len(s.ew) == 2
    assert not snapshot("A", data, p, BASE + 19, 10, live=False).alert
    assert not snapshot("A", data, p, BASE + 19, 10, alerts=False).alert
    assert snapshot("A", data, p, BASE + 19, 10, cutoff=BASE + 16).apply is None
    data = session([(10, "point_seen", 0), (11, "point_out", 0), (12, "armor_out", 0)])
    assert not snapshot("A", data, p, BASE + 12, 10).alert


def test_out_of_order_and_unreadable():
    data = session([(100, "armor_out", 100), (70, "armor_out", 100), (70, "armor_out", 100)])
    assert [e.at for e in data.events] == [BASE + 70, BASE + 70, BASE + 100]
    assert snapshot("A", data, Pilot(), BASE + 70, 10).rep_out is None
    assert snapshot("A", data, Pilot(), BASE + 100, 10).rep_out == 200 / 30
    data.error = "读取错误"
    assert not snapshot("A", data, Pilot(), BASE + 100, 10).enabled
    data.trim(BASE + 1000)
    assert not data.events


def test_profile_roundtrip(tmp_path):
    fit = Fit(
        "突击",
        "Example",
        "Nova",
        volley=1050,
        cycle=2.5,
        drone_dps=100,
        capacity=3000,
        recharge=150,
        regular=0,
        full=63,
        repairs=[RepGroup("甲修", 3, 550, 5, 120)],
    )
    assert (
        fit.paper == 520
        and fit.reserve(2, -12) == -25
        and fit.reserve(1, 10) is None
        and fit.reserve(0, 5) == 55
    )
    assert fit.repairs[0].rate == 330 and fit.repairs[0].cost == 72
    fit.export(tmp_path / "fit.json")
    assert Fit.read(tmp_path / "fit.json") == fit
    cfg = Settings(order=["A"], pilots={"A": Pilot("双开", "后勤", False, True, [fit], 0, 2)})
    cfg.save(tmp_path / "cfg.json")
    assert asdict(Settings.read(tmp_path / "cfg.json")) == asdict(cfg)


@pytest.mark.parametrize(
    "bad",
    [
        {"peak": float("inf")},
        {"prop": -1},
        {"cycle": 0},
        {"burst": "nan"},
        {"repairs": [{"qty": 1.2}]},
        {"repairs": [{"cycle": 0}]},
    ],
)
def test_bad_profile(bad):
    with pytest.raises(ValueError):
        Fit.load(bad)
