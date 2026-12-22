"""Replay boundary, interval and export invariants. All examples are synthetic."""

import csv
from collections import Counter
from itertools import pairwise
from pathlib import Path
from random import Random

import pytest

from fleetscope.battles import HITS, REPS, aligned_events, battles_for, interval_text
from fleetscope.damage import CLASS_FIELDS, group_damage
from fleetscope.engine import Session
from fleetscope.events import TIME_FMT, Event, Header, Record, Transit, timestamp, utc
from fleetscope.replay import Replay, load_files
from fleetscope.trend_chart import samples
from fleetscope.trends import LANES, NEUT, Series

BASE = timestamp("2026.09.12 23:59:40")


def session(events, key="A", start=0, extra=0):
    s = Session(Header(key, BASE + start), Path("demo.txt"))
    for t, kind, value in events:
        s.append(Record(BASE + t, "combat", Event(BASE + t, kind, value, peer="Fake Peer")))
    if extra:
        s.append(Record(BASE + extra, "hint"))
    return s


def write(path, rows):
    source = f"Listener: A\nSession Started: {utc(BASE, TIME_FMT)}\n"
    for t, channel, text in rows:
        source += f"[ {utc(BASE + t, TIME_FMT)} ] ({channel}) {text}\n"
    path.write_text(source, encoding="utf-8-sig")


def test_confirmed_jump_and_same_second_order(tmp_path):
    path = tmp_path / "demo.txt"
    write(
        path,
        [
            (0, "None", "Undocking from station to New Test solar system."),
            (1, "combat", "100 from Alpha - Hits"),
            (2, "notify", "The stargate denies you permission to jump for the moment."),
            (3, "None", "Autopilot jumping to Somewhere"),
            (4, "notify", "Jumping from New Test to Fake"),
            (5, "combat", "250 to Alpha - Hits"),
            (5, "None", "Jumping from New Test to T3-11"),
            (5, "combat", "50 from Beta - Hits"),
            (6, "combat", "200 to Beta - Smashes"),
            (2, "combat", "22 from Alpha - Hits"),  # a late row must not shift the gate boundary
        ],
    )
    replay = load_files([path])
    current, previous = battles_for(replay)
    assert len(replay.tracks["A"][0].navigation) == 2
    assert previous.label == "跳门至 T3-11" and previous.system == "New Test"
    assert current.system == "T3-11" and current.cause == "记录截止"
    assert previous.end == current.start == BASE + 5
    assert [e.amount for e in previous.events] == [100, 22, 250]
    assert [e.amount for e in current.events] == [50, 200]
    assert Series(replay, current, combined=True).select().stats[0].total == 200
    assert Series(replay, previous, combined=True).select().stats[1].total == 122


def test_undock_location_and_failed_gate_do_not_force_split(tmp_path):
    path = tmp_path / "demo.txt"
    write(
        path,
        [
            (1, "None", "Undocking from Fictional Station to New Orbit solar system."),
            (3, "combat", "10 to Z - Hits"),
            (4, "None", "Starting clone jumping"),
            (7, "notify", "Session change already in progress"),
            (11, "None", "Stargate (Vesper) is too far away."),
            (12, "combat", "150 to Z - Hits"),
            (18, "None", "Jumping from New Orbit to 0-NEW"),
            (19, "None", "Jumping from 0-NEW to Zeta"),
            (20, "combat", "100 remote armor repaired by V - Test"),
            (22, "None", "Jumping from Zeta to Eta"),
        ],
    )
    support, fight = battles_for(load_files([path]))
    assert support.kind == "后勤" and support.system == "Zeta"
    assert support.destination == "Eta"
    assert fight.system == "New Orbit" and fight.destination == "0-NEW"
    assert fight.duration == 10 and fight.ended_at == BASE + 18


def test_gap_equal_threshold_is_a_new_fight():
    s = session([(0, "hit_out", 0), (89, "hit_in", 200), (179, "hit_out", 450)], extra=305)
    r = Replay([s])
    last, first = battles_for(r)
    assert first.start == BASE and first.end == BASE + 89
    assert first.duration == 90 and first.cause == "空档"
    assert first.ended_at == BASE + 179
    assert last.duration == 1 and last.cause == "空档"
    assert len(battles_for(r, gap=91)) == 1
    assert len(battles_for(r, gap=30)) == 3
    with pytest.raises(ValueError):
        battles_for(r, gap=0)


def test_hits_vs_repairs_and_misses():
    s = session(
        [
            (0, "point_seen", 0),
            (1, "miss_in", 0),
            (4, "hit_in", 900),
            (11, "shield_in", 300),
            (44, "armor_out", 0),
            (56, "miss_out", 0),
            (85, "shield_out", 300),
            (111, "hit_out", 20),
            (119, "point_in", 0),
            (150, "scram_seen", 0),
        ]
    )
    replay = Replay([s])
    last, support, first = battles_for(replay)
    assert first.start == BASE + 1 and first.end == BASE + 11
    assert first.ended_at == BASE + 94 and first.cause == "空档"
    assert support.kind == "后勤" and len(support.events) == 3
    assert last.kind == "交火" and last.cause == "记录截止" and last.end == BASE + 119
    (merged,) = battles_for(replay, extend=True)
    assert len(merged.events) == 8 and merged.duration == 119
    s.navigation = [Transit(BASE + 20, "New", "Old")]
    # The zero repair after the gate no longer anchors the intervening miss.
    following, miss, before = battles_for(replay, extend=True)
    assert miss.kind == "其他" and [e.kind for e in miss.events] == ["armor_out", "miss_out"]
    assert before.cause == "跳门" and following.kind == "交火"


def test_earlier_end_evidence_wins_without_padding():
    s = session([(0, "hit_in", 120), (3, "armor_in", 22)], extra=210)
    s.navigation = [Transit(BASE + 190, "Alpha", "Gamma")]
    r = Replay([s])
    (f,) = battles_for(r)
    assert f.cause == "空档" and f.ended_at == BASE + 90
    assert f.duration == 4
    assert Series(r, f).select().stats[1].mean == 30
    (f,) = battles_for(r, gap=300)
    assert f.label == "跳门至 Gamma" and f.duration == 4


def test_seen_only_and_unrelated_combat():
    s = session([(0, "scram_seen", 0), (13, "point_seen", 0)])
    assert battles_for(Replay([s])) == []
    solo = session([(0, "miss_in", 0), (91, "point_in", 0), (125, "cap_low", 30)])
    assert [f.kind for f in battles_for(Replay([solo]))] == ["其他", "其他"]


def test_per_pilot_gates_and_relogin():
    old = session([(0, "hit_out", 101), (7, "hit_in", 103), (12, "hit_in", 104)], extra=110)
    new = session([(10, "hit_out", 201), (14, "hit_out", 204)], start=10)
    ally = session([(0, "hit_out", 301), (5, "hit_out", 302), (9, "hit_out", 303), (14, "hit_out", 304)], "B")
    old.navigation = [Transit(BASE + 6, "A1", "A2")]
    r = Replay([old, new, ally])
    fights = battles_for(r)
    assert len(fights) == 4 and sum(f.pilot == "B" for f in fights) == 1
    assert Counter(f.cause for f in fights)["换会话"] == 1
    b = next(f for f in fights if f.pilot == "B")
    assert [e.amount for e in aligned_events(r, b)["A"]] == [101, 103, 201, 204]
    assert Series(r, b, True).select().stats[1].total == 103
    assert Series(r, b).select().stats[1].total == 0
    assert Series(r, b, True).select().stats[0].total == 1716


@pytest.mark.parametrize("extend", [True, False])
@pytest.mark.parametrize("gap", [15, 30, 90, 600])
def test_randomized_exact_partition_and_splits(gap, extend):
    rng = Random(998)
    kinds = ["point_seen", "armor_out", "hit_in", "hit_out", "neut_in", "miss_out", "scram_in", "cap_low"]
    s = session([(rng.randrange(18000), rng.choice(kinds), 17) for _ in range(630)])
    r = Replay([s])
    s.navigation = [Transit(BASE + t, "A", "B") for t in (500, 501, 505, 1190, 1596, 9000)]
    fights = battles_for(r, gap, extend)
    by_id = {id(e): i for i, f in enumerate(fights) for e in f.events}
    assert Counter(id(e) for f in fights for e in f.events) == Counter(
        id(e) for e in s.events if e.direction != "seen"
    )
    anchors = HITS | REPS if extend else HITS
    for a, b in pairwise(e for e in s.events if e.kind in anchors):
        same = b.at - a.at < gap and not any(a.at < n.at <= b.at for n in s.navigation)
        assert same == (by_id[id(a)] == by_id[id(b)])
    for f in fights:
        assert not any(f.start < n.at <= f.end for n in s.navigation)
        assert f.ended_at >= f.end


def test_trends_crop_without_resetting_window_and_keep_totals_local():
    s = session(
        [
            (0, "hit_in", 5000),
            (1, "hit_out", 200),
            (1, "hit_out", 100),
            (1, "shield_in", 51),
            (2, "hit_in", 120),
            (2, "armor_in", 99),
            (2, "armor_out", 120),
            (4, "hit_out", 2000),
        ]
    )
    r = Replay([s])
    (f,) = battles_for(r)
    data = Series(r, f)
    a, b = data.select(1, 3, 2), data.select(1, 3, 1)
    assert a.duration == 3
    assert list(a.curves[0]) == [150, 150, 0]
    assert list(a.curves[1]) == [2500, 60, 60]
    assert list(a.curves[2]) == [0, 0, 0]  # one round each of shield and armor
    assert all(x == y[1:4] for x, y in zip(a.curves, data.select(window=2).curves, strict=True))
    assert list(b.curves[1]) == [0, 120, 0]
    assert a.stats[1].total == b.stats[1].total == 120
    assert a.stats[2].total == b.stats[2].total == 150
    assert a.stats[2].mean is b.stats[2].mean is None
    assert data.select(2, 2, 120).stats[3].mean is None
    assert len(data.between(a)) == 6
    assert data.breakdown(a, 0) == [("Fake Peer", 2, 300)]
    assert data.select().stats[1].total == 5120
    for args in ((-1, 4, 10), (2, 1, 10), (0, 5, 1), (1, 1, 0), (1, 2, 121)):
        with pytest.raises(ValueError):
            data.select(*args)


def test_signed_cap_ew_export_and_midnight(tmp_path):
    s = session(
        [
            (0, "hit_in", 21),
            (19, "drain_in", 33),
            (19, "neut_in", 41),
            (19, "transfer_in", 14),
            (19, "neut_out", 400),
            (19, "cap_low", 23),
            (20, "scram_in", 0),
            (20, "drain_out", 15),
            (20, "transfer_out", 400),
            (20, "hit_out", 20),
        ]
    )
    r = Replay([s])
    (fight,) = battles_for(r)
    series = Series(r, fight)
    view = series.select(19, 20, 1)
    assert list(view.curves[4]) == [-60, 15]
    assert view.stats[4].total == -45 and view.stats[4].peak == -60
    assert list(view.curves[NEUT]) == [0, 0]
    assert view.stats[NEUT].total == 400 and view.stats[NEUT].mean is None
    assert "2026.09.13" in interval_text(fight.start, fight.end, True)
    path = tmp_path / "review.csv"
    series.write_csv(path, view)
    with path.open(encoding="utf-8-sig") as src:
        values = list(csv.DictReader(src))
    assert len(values) == 2
    assert values[0]["low_cap_count"] == "1" and values[1]["ewar_count"] == "1"
    assert values[0]["utc"].endswith("23:59:59") and values[1]["utc"].endswith("00:00:00")
    assert float(values[0]["external_net_gj_per_s"]) == -60
    assert float(values[0]["out_neut_gj"]) == 400 and values[0]["out_neut_gj_per_s"] == ""
    assert float(values[1]["out_unknown_damage"]) == 20
    assert "Fake Peer" not in path.read_text(encoding="utf-8-sig")
    assert "transfer_out" not in LANES


def test_outgoing_groups_attempts_and_crop_preserve_the_curve(tmp_path):
    path = tmp_path / "fire.txt"
    write(
        path,
        [
            (0, "combat", "500 to Target - Beam Laser II - Smashes"),
            (0, "combat", "Your Beam Laser II misses Target completely"),
            (1, "combat", "50 to Target - Warrior II - Hits"),
            (1, "combat", "50 to Target - Warrior II - Hits"),
            (1, "combat", "0 to Target - Infiltrator II - Hits"),
            (1, "combat", "300 from Other - Warrior II - Hits"),
            (1, "combat", "Other misses you completely - Warrior II"),
            (2, "combat", "150 to Target - Nova Torpedo - Grazes"),
            (3, "combat", "Your AutoCannon II misses Target completely"),
            (4, "combat", "75 to Target - Private Unmapped Module - Wrecks"),
            (4, "combat", "25 to Target - Hits"),
        ],
    )
    r = load_files([path])
    data = Series(r, battles_for(r)[0])
    whole = data.select(window=2)
    part = data.select(1, 3, 2)
    assert whole.stats[0].total == 850
    assert part.stats[0].total == 250
    assert part.curves[0] == whole.curves[0][1:4]
    assert data.damage_totals(-1, 0)["炮台"] == 500
    assert data.damage_totals(1, 3)["炮台"] == 0
    curves = data.damage_curves(part)
    assert list(curves["炮台"]) == [250, 0, 0]
    assert list(curves["无人机"]) == [50, 50, 0]
    assert list(curves["导弹"]) == [0, 75, 75]
    assert all(sum(c[i] for c in curves.values()) == value for i, value in enumerate(part.curves[0]))
    groups = group_damage(data.between(part))
    assert [(g.name, g.hits, g.misses, g.total, g.share(part.stats[0].total)) for g in groups] == [
        ("导弹", 1, 0, 150, "60.0%"),
        ("无人机", 3, 0, 100, "40.0%"),
        ("炮台", 0, 1, 0, "0.0%"),
    ]
    assert group_damage(data.between(data.select(3, 3)))[0].share(0) == "—"
    assert [g.name for g in group_damage(data.between(part), "weapon")] == [
        "Nova Torpedo",
        "Warrior II",
        "Infiltrator II",
        "AutoCannon II",
    ]
    assert [(g.name, g.total) for g in group_damage(data.between(part), "quality")] == [
        ("擦伤", 150),
        ("命中", 100),
        ("未命中", 0),
    ]
    csv_path = tmp_path / "fire.csv"
    data.write_csv(csv_path, whole)
    text = csv_path.read_text(encoding="utf-8-sig")
    assert "Target" not in text and "Private Unmapped Module" not in text
    rows = list(csv.DictReader(text.splitlines()))
    for row in rows:
        assert sum(float(row[k]) for k in CLASS_FIELDS.values()) == float(row["out_damage"])
        assert sum(float(row[k + "_per_s"]) for k in CLASS_FIELDS.values()) == float(row["out_damage_per_s"])
    assert float(rows[-1]["out_other_damage"]) == 75 and float(rows[-1]["out_unknown_damage"]) == 25
    data.write_csv(csv_path, part)
    clipped = list(csv.DictReader(csv_path.read_text(encoding="utf-8-sig").splitlines()))
    assert clipped == rows[1:4]


def test_neutralization_targets_modules_mirrors_zero_and_unknown_direction(tmp_path):
    path = tmp_path / "neuts.txt"
    write(
        path,
        [
            (0, "combat", "<color=0xff7fffff>327 GJ</color> energy neutralized B - Heavy I"),
            (0, "combat", "<color=0xff7fffff>327 GJ</color> energy neutralized B - Heavy I"),
            (1, "combat", "<color=0xff7fffff>0 GJ</color> energy neutralized C - Heavy II"),
            (2, "combat", "1,000 GJ energy neutralized B - Hidden"),
            (2, "combat", "+12 GJ energy drained from C - Nosferatu"),
            (3, "combat", "<color=0xffe57f7f>100 GJ</color> energy neutralized D - Incoming"),
            (3, "combat", "<color=0xFF7FFFFF>51.5 GJ</color> energy neutralized B - Heavy II"),
        ],
    )
    other = session([(0, "neut_in", 327), (0, "neut_in", 327), (3, "neut_in", 51.5)], key="B")
    r = Replay([load_files([path]).tracks["A"][0], other])
    fight = next(f for f in battles_for(r) if f.pilot == "A")
    series = Series(r, fight)
    view = series.select(window=2)
    assert fight.kind == "其他" and view.duration == 4
    assert view.stats[NEUT].mean is None  # no two rounds share both module and target
    assert view.stats[NEUT].total == 705.5 and view.stats[4].total == -88
    assert series.breakdown(view, NEUT) == [("B", 3, 705.5), ("C", 1, 0)]
    assert series.breakdown(view, NEUT, by_module=True) == [("Heavy I", 2, 654), ("Heavy II", 2, 51.5)]
    combined = Series(r, fight, combined=True)
    assert combined.select(window=2).stats[NEUT] == view.stats[NEUT]
    assert combined.select().stats[4].total == -793.5
    zoom = series.select(1, 1, 2)
    assert zoom.stats[NEUT].total == 0 and zoom.stats[NEUT].peak == 0
    dest = tmp_path / "neut.csv"
    series.write_csv(dest, zoom)
    (row,) = csv.DictReader(dest.read_text(encoding="utf-8-sig").splitlines())
    assert row["out_neut_count"] == "1" and float(row["out_neut_gj"]) == 0
    assert row["out_neut_gj_per_s"] == ""


def test_downsampling_preserves_extremes_and_order():
    arr = [0] * 10000
    arr[123], arr[124] = 8300, -450
    coords = list(samples(arr, 78))
    assert len(coords) <= 78 * 4
    assert coords == sorted(set(coords))
    assert (123, 8300) in coords and (124, -450) in coords
    assert coords[0] == (0, 0) and coords[-1] == (9999, 0)
