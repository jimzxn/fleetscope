"""Room publication, aggregation, synthetic connectivity samples and wire validation."""

import json
from pathlib import Path

import pytest

from fleetscope.damage_types import type_breakdown
from fleetscope.engine import LiveFleet, Session, snapshot
from fleetscope.events import Event, Header, Record, Transit, timestamp
from fleetscope.profiles import WINDOWS, Pilot
from fleetscope.replay import read_session
from fleetscope.room_metrics import build_rows, row_view, sample_rows, total_view, validate_rows

SAMPLE = Path(__file__).resolve().parents[1] / "docs" / "验证数据" / "三开回放-1.4.0"
NOW = timestamp("2026.12.19 17:14:13")


def test_three_pilots_two_hosts_equal_local_each_second():
    hosts = LiveFleet(), LiveFleet()
    for path in SAMPLE.glob("*.txt"):
        session = read_session(path)
        hosts[int(session.pilot == "承伤角色")].sessions[session.pilot] = session
    all_sessions = hosts[0].sessions | hosts[1].sessions
    assert len(all_sessions) == 3
    for at in range(NOW - 50, NOW + 131):
        shared = []
        for host in hosts:
            rows = build_rows(host, set(host.sessions), at, {})
            shared.extend(validate_rows(json.loads(json.dumps(rows, allow_nan=False))))
        for width in WINDOWS:
            for row in shared:
                name = row["pilot"]
                local = snapshot(name, all_sessions[name], Pilot(), at, width)
                remote = row_view(row, width)
                assert remote.enabled == local.enabled
                if not local.enabled:
                    assert remote.status == local.reason
                    continue
                for field in ("dps", "incoming", "net", "rep_in", "rep_out", "neut_in", "neut_out"):
                    assert getattr(remote, field) == getattr(local, field)
                assert type_breakdown(remote.damage_types) == type_breakdown(local.damage_types)
                assert remote.efficiency == (
                    "待标定" if local.repair_use.uncalibrated else local.repair_use.label()
                )
            total = total_view(shared, width)
            if at == NOW:
                assert total.rep_out == total.rep_in == 208
            if at == NOW - 12:
                assert total.neut_in == total.neut_out == 27.25


def _add_pilot(fleet, name, *records, live=True):
    session = Session(Header(name, NOW - 60), Path("secret-path.txt"))
    fleet.sessions[name] = session
    for age, kind, amount, *detail in records:
        event = Event(NOW - age, kind, amount, "secret-peer", *detail)
        session.append(Record(event.at, "combat", event), observed=NOW, live=live)
    return session


def test_opt_in_no_raw_alerts_no_files_or_targets():
    fleet = LiveFleet()
    session = _add_pilot(
        fleet,
        "Pilot",
        (5, "hit_in", 249, "secret-item", "secret-ship"),
        (2, "scram_in", 0),
        (1, "point_out", 0),
        (0, "cap_low", 0),
    )
    session.append(Record(NOW, "None", transit=Transit(NOW, "secret-system", "secret-destination")))
    _add_pilot(fleet, "secret-alt", (0, "hit_out", 123))
    assert build_rows(fleet, set(), NOW, {}) == []
    (row,) = build_rows(fleet, {"Pilot", "nonexistent"}, NOW, {})
    assert "secret" not in json.dumps(row)
    assert row_view(row, 5).incoming == 0
    assert row_view(row, 10).incoming == 24.9
    assert row_view(row, 10).status == "短反尝试 2s · 电容不足 0s"
    assert row_view(row, 10).alert
    (old,) = build_rows(fleet, {"Pilot"}, NOW + 7, {})
    assert not row_view(old, 10).alert
    assert "短反尝试" in row_view(old, 10).status
    assert "短反尝试" not in row_view(old, 5).status
    fleet.last_batch.error = "secret-error"
    (disabled,) = build_rows(fleet, {"Pilot"}, NOW, {})
    assert disabled["windows"] == {} and "secret" not in json.dumps(disabled)
    assert row_view(disabled, 5).status == "日志异常"
    assert not total_view([disabled], 5).enabled


def test_weighted_efficiency_cutoff_unmeasured_zero_and_stale():
    fleet = LiveFleet()
    _add_pilot(fleet, "A", (24, "armor_out", 900), (0, "armor_out", 0))
    _add_pilot(fleet, "B", (0, "armor_out", 100))
    _add_pilot(fleet, "C", (0, "armor_out", 0))
    _add_pilot(fleet, "D", (0, "scram_in", 0), live=False)
    a, b, c, d = build_rows(fleet, set(fleet.sessions), NOW, {})
    assert row_view(a, 5).efficiency == "0.0%"
    assert row_view(a, 5).rep_out == 37.5
    assert row_view(b, 5).rep_out is None
    assert row_view(c, 5).efficiency == "待标定"
    assert not row_view(d, 5).alert
    assert total_view([a, b], 5).efficiency == "10.0%"
    assert total_view([a, b, c], 5).efficiency == "待标定"
    (reset,) = build_rows(fleet, {"A"}, NOW, {"A": NOW})
    assert row_view(reset, 5).rep_out is None
    assert row_view(reset, 5).efficiency == "0.0%"
    (silent,) = build_rows(fleet, {"A"}, NOW + 121, {})
    assert row_view(silent, 10).status == "日志静默"
    assert not row_view(silent, 10).enabled


def test_network_sample_is_labelled_unique_and_preserves_estimated_damage():
    (a,) = sample_rows("secret-peer-01", NOW)
    (b,) = sample_rows("secret-peer-02", NOW)
    (c,) = sample_rows("secret-peer-01", NOW + 1)
    assert a["pilot"].startswith("演示-") and a["pilot"] == c["pilot"] != b["pilot"]
    assert "secret" not in json.dumps(a)
    assert row_view(a, 10).dps != row_view(c, 10).dps
    for width in WINDOWS:
        total = total_view([a, b], width)
        actual, estimated = type_breakdown(total.damage_types)
        assert sum(actual.values()) == pytest.approx(width * total.incoming)
        assert 0 < sum(estimated.values()) < sum(actual.values())


@pytest.mark.parametrize("name", ["", "A\u0000B", "A\n", " A", "a\u202eb", "a" * 65, "<b>x</b>", {}])
def test_reject_bad_names(name):
    (row,) = sample_rows("peer", NOW)
    with pytest.raises(ValueError):
        validate_rows([dict(row, pilot=name)])


def test_reject_invalid_shape_excess_or_duplicate_rows():
    (row,) = sample_rows("peer", NOW)
    for invalid in (
        {},
        None,
        [1],
        [dict(row, reason="arbitrary")],
        [dict(row, at=False)],
        [dict(row, path="file")],
        [dict(row, windows={})],
        [dict(row, pilot="One"), dict(row, pilot="ONE")],
        [dict(row, pilot=str(i)) for i in range(17)],
    ):
        with pytest.raises(ValueError):
            validate_rows(invalid)


@pytest.mark.parametrize(
    "field,value",
    [
        ("unknown", "chat"),
        ("dps", -1),
        ("dps", float("nan")),
        ("net", float("-inf")),
        ("incoming", 42),
        ("rep_in", True),
        ("neut_out", 10**400),
        ("neut_in", []),
        ("hp", [0] * 6),
        ("estimated", [999999] * 4),
        ("repair", [32, 20, False]),
        ("repair", [10, 20, 1]),
        ("ew", [{}, NOW]),
        ("ew", ["scram", NOW + 1]),
        ("ew", ["custom", NOW]),
        ("alert", True),
        ("cap", NOW - 10),
        ("cap", False),
    ],
)
def test_reject_bad_metrics(field, value):
    rows = sample_rows("peer", NOW)
    rows[0]["windows"]["10"][field] = value
    with pytest.raises(ValueError):
        validate_rows(rows)
