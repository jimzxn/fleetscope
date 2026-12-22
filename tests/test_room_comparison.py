"""Cross-check absolute UTC comparison paths against individual local battle curves."""

from pathlib import Path

import pytest

from fleetscope.battles import battles_for
from fleetscope.engine import Session
from fleetscope.events import Event, Header, Record, timestamp
from fleetscope.replay import Replay, read_session
from fleetscope.room_comparison import Comparison
from fleetscope.trends import ALL_LANES, IN_NEUT, NET, NEUT, Series

BASE = timestamp("2026.12.21 23:59:55")
SAMPLE = Path(__file__).resolve().parents[1] / "docs/验证数据/三开回放-1.4.0"


def session(name, entries):
    s = Session(Header(name, BASE + entries[0][0]), Path("local"))
    for offset, kind, amount, *params in entries:
        at = BASE + offset
        s.append(Record(at, "combat", Event(at, kind, amount, *params)))
    return s


def expand(paths):
    """The only seconds omitted inside a run are between two equal endpoints."""
    values = {}
    for path in paths:
        assert path
        previous = None
        for at, value in path:
            assert at not in values
            if previous is not None:
                assert previous < at
                if at > previous + 1:
                    assert values[previous] == value
                    values.update(dict.fromkeys(range(previous + 1, at), value))
            values[at] = value
            previous = at
    return values


@pytest.mark.parametrize("window", [1, 5, 10, 30, 120])
def test_three_pilot_recording_exactly_matches_every_second_of_local_series(window):
    replay = Replay([read_session(p) for p in SAMPLE.glob("*.txt")])
    fights = battles_for(replay)
    model = Comparison(replay, fights, window)
    assert model.window == window and len(model.pilots) == 3
    assert model.first == min(f.start for f in fights)
    assert model.last == max(f.end for f in fights)
    for fight in fights:
        pilot = fight.pilot
        series = Series(replay, fight)
        view = series.select(window=window)
        for lane in ALL_LANES:
            samples = expand(model.paths(pilot, lane, fight.start, fight.end))
            for i in range(fight.duration):
                expected = view.rate_at(lane, i)
                assert model.value(pilot, lane, fight.start + i) == expected
                assert samples.get(fight.start + i) == expected
            for a, b in ((0, fight.duration - 1), (fight.duration // 2, fight.duration - 1), (1, 1)):
                start, end = fight.start + a, fight.start + b
                assert model.total(pilot, lane, start, end) == series.select(a, b).stats[lane].total
                clipped = expand(model.paths(pilot, lane, start, end))
                assert clipped == {s: y for s, y in samples.items() if start <= s <= end}
                assert model.peak(pilot, lane, start, end) == max(map(abs, clipped.values()), default=None)


def test_net_capacitor_is_signed_and_counts_incoming_neutralization_once():
    pilot = session(
        "A",
        [
            (0, "neut_in", 80),
            (0, "drain_in", 10),
            (0, "transfer_in", 15),
            (0, "drain_out", 5),
            (0, "transfer_out", 999),
            (0, "neut_out", 300),
            (2, "neut_in", 40),
            (2, "neut_out", 150),
            (5, "transfer_in", 50),
            (6, "drain_out", 15),
            (200, "neut_in", 30),
        ],
    )
    replay = Replay([pilot])
    model = Comparison(replay, battles_for(replay), 2)
    assert [model.value("A", NET, BASE + i) for i in range(7)] == [-35, -35, -20, -20, 0, 25, 32.5]
    assert model.peak("A", NET, BASE, BASE + 6) == 35
    assert model.peak("A", NET, BASE + 5, BASE + 6) == 32.5
    assert model.total("A", NET, BASE, BASE + 6) == -45
    assert model.total("A", NET, BASE + 1, BASE + 1) == 0
    assert model.value("A", IN_NEUT, BASE) == 40
    assert model.value("A", NEUT, BASE) == 150
    assert model.value("A", IN_NEUT, BASE + 2) is None
    assert model.total("A", IN_NEUT, BASE, BASE + 6) == 120
    assert model.total("A", NEUT, BASE, BASE + 6) == 450
    assert model.total("A", NET, BASE, BASE + 200) == -75
    assert model.value("A", NET, BASE + 200) == -15
    assert model.value("A", IN_NEUT, BASE + 200) is None
    for lane in ALL_LANES:
        assert model.peak("A", lane, BASE + 7, BASE + 199) is None
        assert model.total("A", lane, BASE + 7, BASE + 199) is None
        assert not list(model.paths("A", lane, BASE + 7, BASE + 199))


def test_fractional_capacitor_uses_local_prefixes_and_totals_across_partial_fights():
    pilot = session(
        "A",
        [
            (0, "neut_in", 40.1),
            (1, "neut_in", 20),
            (200, "neut_in", 0.1),
            (201, "neut_in", 0.2),
            (400, "neut_in", 15),
            (401, "neut_in", 1),
        ],
    )
    replay = Replay([pilot])
    fights = battles_for(replay)
    model = Comparison(replay, fights, 1)
    for lane, sign in ((NET, -1), (IN_NEUT, 1)):
        assert model.total("A", lane, BASE + 200, BASE + 200) == sign * 0.1
        assert model.value("A", lane, BASE + 200) == sign * 0.1
        assert model.total("A", lane, BASE + 1, BASE + 400) == pytest.approx(sign * 35.3)
        for fight in fights:
            series = Series(replay, fight)
            assert model.total("A", lane, fight.start, fight.end) == series.select().stats[lane].total


@pytest.mark.parametrize(
    ("kind", "lane"),
    [("shield_in", 2), ("armor_in", 2), ("neut_out", NEUT), ("neut_in", IN_NEUT)],
)
def test_rounds_keep_stacked_activations_confirmed_zero_and_uncovered_tail(kind, lane):
    pilot = session(
        "A",
        [
            (0, kind, 24, "B", "Mod"),
            (0, kind, 6, "B", "Mod"),
            (3, kind, 0, "B", "Mod"),
            (5, kind, 25, "B", "Mod"),
            (8, kind, 40, "C", "Mod"),
            (9, kind, 60, "C", "Mod"),
        ],
    )
    replay = Replay([pilot])
    model = Comparison(replay, battles_for(replay), 120)
    assert list(model.paths("A", lane, BASE, BASE + 9)) == [
        [(BASE, 10), (BASE + 2, 10), (BASE + 3, 0), (BASE + 4, 0)],
        [(BASE + 8, 40)],
    ]
    assert model.value("A", lane, BASE + 3) == 0
    assert model.peak("A", lane, BASE + 3, BASE + 4) == 0
    assert model.value("A", lane, BASE + 5) is None
    assert model.peak("A", lane, BASE + 5, BASE + 7) is None
    assert model.value("A", lane, BASE + 9) is None
    assert model.total("A", lane, BASE + 9, BASE + 9) == 60
    assert model.total("A", lane, BASE, BASE + 9) == 155


def test_staggered_fights_midnight_smoothing_and_single_covered_second():
    a = session("alpha", [(0, "hit_out", 120), (0, "hit_out", 30), (12, "hit_in", 45), (200, "hit_out", 3)])
    b = session("Bravo", [(5, "hit_in", 101), (6, "hit_out", 50)])
    replay = Replay([a, b])
    model = Comparison(replay, battles_for(replay), 10)
    assert model.pilots == ("alpha", "Bravo")
    assert (model.first, model.last) == (BASE, BASE + 200)
    assert model.value("Bravo", 0, BASE + 4) is None
    assert model.value("Bravo", 0, BASE + 5) == 0.0
    assert model.value("Bravo", 1, BASE + 5) == 10.1
    assert model.value("Bravo", 1, BASE + 7) is None
    assert model.value("alpha", 3, BASE + 5) is None
    assert not list(model.paths("alpha", 3, BASE, BASE + 200))
    assert model.total("alpha", 3, BASE, BASE + 1) == 0.0
    assert model.total("alpha", 0, BASE + 5, BASE + 12) == 0.0
    assert list(model.paths("alpha", 0, BASE + 5, BASE + 200)) == [
        [(BASE + 5, 15.0), (BASE + 9, 15.0), (BASE + 10, 0.0), (BASE + 12, 0.0)],
        [(BASE + 200, 0.3)],
    ]
    assert model.total("alpha", 0, BASE, BASE + 200) == 153.0
    assert model.total("alpha", 0, BASE + 13, BASE + 199) is None
    assert model.value("alpha", 0, BASE + 199) is None
    assert list(model.paths("alpha", 1, BASE + 12, BASE + 12)) == [[(BASE + 12, 4.5)]]
    assert model.total("spectator", 0, BASE, BASE + 100) is None
    assert model.value("spectator", 1, BASE) is None
    assert not list(model.paths("spectator", 3, BASE, BASE + 10))


def test_adjacent_fights_are_separate_even_at_identical_rates():
    replay = Replay([session("A", [(0, "hit_out", 100), (1, "hit_out", 100)])])
    model = Comparison(replay, battles_for(replay, gap=1), 10)
    assert list(model.paths("A", 0, BASE, BASE + 1)) == [[(BASE, 10.0)], [(BASE + 1, 10.0)]]


def test_completed_zero_parallel_repairs_gaps_and_final_unclosed_landing():
    healer = session(
        "Logi",
        [
            (0, "armor_out", 150, "A", "Rep"),
            (2, "shield_out", 40, "B", "Boost"),
            (3, "armor_out", 0, "A", "Rep"),
            (4, "shield_out", 20, "B", "Boost"),
            (6, "armor_out", 90, "A", "Rep"),
            (9, "armor_out", 40, "C", "Rep"),
            (10, "armor_out", 100, "C", "Rep"),
        ],
    )
    replay = Replay([healer])
    data = Comparison(replay, battles_for(replay), 5)
    assert list(data.paths("Logi", 3, BASE, BASE + 12)) == [
        [
            (BASE, 50.0),
            (BASE + 1, 50.0),
            (BASE + 2, 70.0),
            (BASE + 3, 20.0),
            (BASE + 4, 0.0),
            (BASE + 5, 0.0),
        ],
        [(BASE + 9, 40.0)],
    ]
    assert data.value("Logi", 3, BASE + 5) == 0.0
    assert data.value("Logi", 3, BASE + 6) is None
    assert data.value("Logi", 3, BASE + 10) is None
    assert data.peak("Logi", 3, BASE + 4, BASE + 5) == 0.0
    assert data.peak("Logi", 3, BASE + 6, BASE + 8) is None
    assert data.total("Logi", 3, BASE + 10, BASE + 10) == 100.0
    assert data.total("Logi", 3, BASE, BASE + 10) == 440.0


def test_sparse_48_hour_room_has_no_fabricated_coverage_between_sessions():
    span = 48 * 3600
    replay = Replay([session(f"P{i}", [(0, "hit_in", 30), (span, "hit_out", 60)]) for i in range(192)])
    model = Comparison(replay, battles_for(replay), 30)
    assert model.last - model.first == span
    for pilot in model.pilots:
        assert model.value(pilot, 1, BASE + span // 2) is None
        assert list(model.paths(pilot, 1, BASE, BASE + span)) == [[(BASE, 1.0)], [(BASE + span, 0.0)]]


def test_cancel_during_indexing_and_invalid_parameters():
    replay = Replay([session("A", [(i, "hit_out", 2) for i in range(2200)])])
    fights = battles_for(replay)
    calls = 0

    def cancel():
        nonlocal calls
        calls += 1
        return calls >= 3

    with pytest.raises(ValueError, match="已取消"):
        Comparison(replay, fights, 10, cancel=cancel)
    with pytest.raises(ValueError):
        Comparison(replay, [], 10)
    for window in (0, 121):
        with pytest.raises(ValueError):
            Comparison(replay, fights, window)
