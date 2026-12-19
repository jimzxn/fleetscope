"""Rufa fixture validation; all profile edits and file links use a temporary folder."""

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from fleetscope.profiles import Fit, Pilot, RepGroup, Settings
from fleetscope.rufa import Source, preview_source, stats_fields
from fleetscope.rufa_client import ALLOWED, Client, RufaError, discover, read_connection

STATS = """Fleet Test (Kestrel)

DPS: 54.2 (Weapons: 54.2, Drones: 0, Volley: 611)
Capacitor: 412 GJ (stable at 30%)
"""
LOGI = {
    "title": "Logistics",
    "fit": {
        "ship_type_id": 11985,
        "modules": [
            {"type_id": 3608, "state": "active", "charge_type_id": None},
            {"type_id": 12102, "state": "active", "charge_type_id": None},
        ],
    },
}


def test_selective_updates_and_portable_export(tmp_path):
    path = tmp_path / "pilot-private.txt"
    path.write_text(STATS, encoding="utf-8-sig")
    p = preview_source(Source(path=str(path)))
    old = Fit("Keep", ammo="Old", peak=11, capacity=123, repairs=[RepGroup("盾修", 1, 100, 2, 5)])
    f = p.merge(old, ["ship_dps", "volley"])
    assert f.rufa.path == str(path) and f.rufa.synced == ["ship_dps", "volley"]
    assert f.paper == 54.2 and f.volley == 611 and f.capacity == 123 and f.repair_rate == 50
    assert f.name == "Keep" and f.hull == "" and f.peak == 11 and old.paper is None
    cfg = Settings(pilots={"P": Pilot(fits=[f], selected=0)})
    cfg.save(tmp_path / "settings.json")
    assert Settings.read(tmp_path / "settings.json").pilot("P").fit == f
    export = tmp_path / "ship.json"
    f.export(export)
    assert "pilot-private" not in export.read_text() and "rufa" not in json.loads(export.read_text())["fit"]
    assert Fit.read(export).rufa is None
    assert Fit.load(asdict(f)).rufa is None
    path.write_text(STATS.replace("54.2", "64.3"), encoding="utf-8")
    with pytest.raises(RufaError, match="已更改"):
        p.merge(f, ["ship_dps"])
    again = preview_source(Source(path=f.rufa.path))
    updated = again.merge(f, f.rufa.synced)
    assert updated.paper == 64.3 and f.paper == 54.2
    assert path.read_text(encoding="utf-8") == STATS.replace("54.2", "64.3")
    assert updated.rufa.digest != f.rufa.digest


def test_stats_cn_and_result_json_need_no_executable():
    cn = "后勤舰 (茶隼级)\nDPS: 1.2k (武器: 1,120, 无人机: 80, 单轮伤害: 4.56k)\n电容: 1.4k GJ (稳定在 30%)"
    d = stats_fields(cn)
    assert d == dict(
        name="后勤舰", hull="茶隼级", ship_dps=1200, weapon_dps=1120, drone_dps=80, volley=4560, capacity=1400
    )
    text = json.dumps({"format": "stats", "text": cn})
    result = preview_source(Source(text=text))
    assert result.fields == d
    f = result.merge(Fit(), list(d))
    assert f.rufa is None and f.paper == 1200 and f.regular is None
    dump = {
        "variants": [
            {
                "outcome": "complete",
                "metrics": {
                    "paper_dps": {"total": 365.45},
                    "remote_outgoing_per_s": {"shield": 85, "capacitor": 70.2},
                },
            }
        ]
    }
    preview = preview_source(Source(text=json.dumps(dump)))
    f = preview.merge(
        Fit(repairs=[RepGroup("甲修", 1, 200, 4), RepGroup("盾修", 2, 300, 5)]), list(preview.fields)
    )
    assert f.paper == 365.45 and f.repair_rate == 135 and f.regular is None
    assert "70.2" in preview.notes[0]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        "not a fit",
        "{}",
        "null",
        "{",
        "A (B)\nDPS: -3",
        '{"variants":[]}',
        '{"variants":[{"outcome":"failed","issue":{"code":"unsupported"}}]}',
        '{"variants":[{"outcome":"complete","metrics":{"paper_dps":{"total":-42}}}]}',
        '{"fit":{"ship_type_id":602},"pilot":{"default_skill_level":8,"skill_levels":{}}}',
        '{"fit":{},"path":"no-external-effects"}',
        '{"format":"stats","text":""}',
    ],
)
def test_errors_leave_no_fit(text):
    with pytest.raises(ValueError):
        preview_source(Source(text=text))


def test_safety(tmp_path):
    client = Client("", "")
    assert not any(x.startswith(("save", "edit", "attach", "capture", "delete")) for x in ALLOWED)
    with pytest.raises(RufaError):
        client.call("save_fit")
    with pytest.raises(RufaError):
        client.call("export_fit", path="x")
    path = tmp_path / "test.txt"
    path.write_bytes(b"1" * 262145)
    with pytest.raises(RufaError):
        Source(str(path)).read()
    with pytest.raises(RufaError):
        preview_source(Source(text="[Kestrel, Example]", exe=str(path), db=str(path)))
    with pytest.raises(RufaError):
        preview_source(Source(text="[Kestrel, Example]"))


def test_client_cleans_up_even_if_import_is_rejected(monkeypatch):
    actions = []

    class MockClient:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def cancelled(self):
            return False

        def call(self, tool, **kwargs):
            actions.append((tool, kwargs))
            if tool == "derive_fit":
                return {
                    "workspace": 94,
                    "inputs": [{"outcome": "rejected", "issue": {"code": "unsupported_ship"}}],
                }

    monkeypatch.setattr("fleetscope.rufa.Client", MockClient)
    with pytest.raises(RufaError, match="unsupported_ship"):
        preview_source(Source(text="[Unknown, Unsupported]"))
    assert actions[-1] == ("release_workspace", {"workspace": 94})


def test_config_paths_only(tmp_path):
    exe = tmp_path / "rufa.exe"
    db = tmp_path / "eve.db"
    exe.write_bytes(b"dummy")
    db.write_bytes(b"dummy")
    file = tmp_path / "mcp.json"
    data = {
        "mcpServers": {
            "rufa": {
                "command": str(exe),
                "args": ["mcp", "--eve-db", str(db), "extra"],
                "env": {"ignored": "unused"},
            }
        }
    }
    file.write_text(json.dumps(data), encoding="utf8")
    assert read_connection(str(file)) == (str(exe), str(db))
    data["mcpServers"]["rufa"]["command"] = "shell.exe"
    file.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(RufaError):
        read_connection(str(file))
    file = tmp_path / "server.toml"
    file.write_text(
        f'[mcp_servers.rufa_zh]\ncommand="{exe.as_posix()}"\nargs=["mcp","--eve-db","{db.as_posix()}"]',
        encoding="utf8",
    )
    assert read_connection(str(file)) == (str(exe), str(db))


def test_installed_rufa_roundtrip():
    exe, db = discover()
    sample = Path(exe).parent / "examples" / "kestrel-zh-cn.eft"
    if not exe or not db or not sample.is_file():
        pytest.skip("Rufa Chinese installation optional")
    preview = preview_source(Source(str(sample), exe=exe, db=db))
    assert preview.fields["ship_dps"] == pytest.approx(54.22072588093208)
    assert preview.fields["volley"] == pytest.approx(610.56875)
    assert preview.fields["capacity"] == 412 and preview.fields["hull"] == "茶隼级"
    assert preview.fields["ammo"] == "鞭挞轻型导弹"
    assert preview.fields["drone_dps"] == 0
    with pytest.raises(RufaError, match="unsupported_reload"):
        preview_source(Source(str(sample), exe=exe, db=db, reload=True))
    with pytest.raises(RufaError, match="unsupported_ship"):
        preview_source(Source(text="[Basilisk, Example]\n\nLarge Remote Shield Booster II", exe=exe, db=db))
    result = preview_source(Source(text=json.dumps(LOGI), exe=exe, db=db))
    assert result.fields["shield_hp_s"] == 85 and "ship_dps" not in result.fields
    assert any("unsupported_fit_shape" in note for note in result.notes)
    assert result.merge(Fit(ship_dps=70), list(result.fields)).paper == 70
    payload = {
        "candidates": [{"fit": LOGI["fit"], "pilot": {"default_skill_level": 5, "skill_levels": {}}}],
        "metrics": "outgoing_repairs",
        "factor_reload": False,
    }
    selected = preview_source(Source(text=json.dumps(payload), exe=exe, db=db, reload=True, level=0))
    assert selected.fields["shield_hp_s"] == 85 and not selected.source.reload
    assert "默认技能 5" in selected.context and "不含装填" in selected.context
    assert not any("火力未计算" in note for note in selected.notes)
