import json
import os

import pytest

from fleetscope.diagnostics import field_report
from fleetscope.engine import LiveFleet, snapshot
from fleetscope.events import TIME_FMT, utc
from fleetscope.profiles import Pilot, Settings
from fleetscope.reader import BLOCK, MAX_LINE, LiveReader, open_log

NOW = 1796964819
HEADER = f"Listener: Secret Name\nSession Started: {utc(NOW - 80, TIME_FMT)}\n".encode()


def line(txt, t=NOW, channel="combat"):
    return f"[ {utc(t, TIME_FMT)} ] ({channel}) {txt}\r\n".encode()


def ingest(r, fleet, t=NOW):
    batch = r.poll(now=t, force_scan=True)
    fleet.apply(batch)
    session = fleet.sessions["Secret Name"]
    return snapshot("Secret Name", session, Pilot(), int(t), 10)


def test_open_handle_allows_rename(tmp_path):
    f = tmp_path / "active.txt"
    f.write_bytes(HEADER)
    with open_log(f) as src:
        assert not src.writable()
        with f.open("ab") as writer:
            writer.write(b"new\n")
            writer.flush()
        f.rename(tmp_path / "renamed.txt")
        assert src.read() == HEADER + b"new\n"


def test_large_tail_unsupported_and_recovery(tmp_path):
    path = tmp_path / "large.txt"
    path.write_bytes(
        HEADER + b"a\n" * (BLOCK // 2) + line("10 from NPC - Hits") + line("unclassified action")
    )
    r = LiveReader(tmp_path)
    f = LiveFleet()
    s = ingest(r, f)
    assert s.session.partial and s.session.issues["未识别战斗行"] == 1
    assert s.efficiency is None
    with path.open("ab") as out:
        out.write(b"z" * (MAX_LINE + 100))
    ingest(r, f, NOW + 1)
    with path.open("ab") as out:
        out.write(b"\n" + line("20 to Test - Beam Laser II - Hits", NOW + 2))
    s = ingest(r, f, NOW + 2)
    assert s.dps == 2 and s.session.issues["损坏或过长行"] == 1
    assert s.efficiency is None


def test_clock_skew_no_future_poison(tmp_path):
    path = tmp_path / "time.txt"
    path.write_bytes(HEADER + line("Warp disruption attempt from Hunter to you!", NOW + 1000))
    r = LiveReader(tmp_path)
    f = LiveFleet()
    s = ingest(r, f)
    assert s.reason == "检查时钟" and not s.alert
    with path.open("ab") as out:
        out.write(line("10 from NPC - Grazes", NOW + 1))
    s = ingest(r, f, NOW + 2)
    assert s.incoming == 1 and not s.ew and not s.alert


def test_gap_and_calibration_privacy(tmp_path):
    path = tmp_path / "private-1234.txt"
    path.write_bytes(HEADER + line("20 to Secret Enemy - Beam Laser II - Hits"))
    r = LiveReader(tmp_path)
    f = LiveFleet()
    ingest(r, f)
    for i in range(1, 7):
        with path.open("ab") as out:
            out.write(line("20 remote shield boosted by Private Friend - Shield Booster", NOW + i))
        s = ingest(r, f, NOW + i + 0.25)
    report = field_report(s, True)
    assert report["log_timestamp_to_detection_seconds"]["p95"] == 0.25
    assert report["window"]["received_hp_s"] == 20
    text = json.dumps(report)
    assert all(
        word not in text
        for word in ("Secret", "Enemy", "Private", "private-1234", "Booster", "Laser", str(tmp_path))
    )


def test_unknown_header_never_bound(tmp_path):
    p = tmp_path / "no-listener.txt"
    p.write_bytes(
        b"-" * 60
        + b"\nSession Started: 2026.12.11 04:01:00\n"
        + b"-" * 60
        + b"\n"
        + line("50 from NPC - Hits")
    )
    r = LiveReader(tmp_path)
    assert not r.poll(NOW).changes
    p.write_bytes(HEADER + line("50 from NPC - Hits"))
    b = r.poll(NOW + 1, force_scan=True)
    assert len(b.changes) == 1 and b.changes[0].header.pilot == "Secret Name"


def test_corrupt_record_and_incomplete_header_recovery(tmp_path):
    path = tmp_path / "mixed.txt"
    path.write_bytes(
        HEADER + b"[ 2026.12.11 04:53:39 ] (combat) 150 from \xff - Hits\n" + line("25 from NPC - Hits")
    )
    s = ingest(LiveReader(tmp_path), LiveFleet())
    assert s.session.issues["编码异常"] == 1
    assert s.incoming == 2.5


def test_read_incomplete_header_and_pending_crlf(tmp_path):
    p = tmp_path / "new.txt"
    p.write_bytes(HEADER + line("50 from NPC - Hits")[:-1])
    r = LiveReader(tmp_path)
    f = LiveFleet()
    s = ingest(r, f)
    assert s.reason == "等待写入"
    with p.open("ab") as out:
        out.write(b"\n")
    s = ingest(r, f, NOW + 1)
    assert s.session.combat == 1
    os.utime(p, None)
    assert ingest(r, f, NOW + 2).session.combat == 1


def test_bad_config(tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b"{broken}")
    with pytest.raises(ValueError):
        Settings.read(path)


def test_utf8_bom_and_controlled_replace(tmp_path):
    target = tmp_path / "char.txt"
    target.write_bytes(b"\xef\xbb\xbf" + HEADER + line("99 from NPC - Hits"))
    state = LiveFleet()
    r = LiveReader(tmp_path)
    first = ingest(r, state)
    temp = tmp_path / "changed.tmp"
    temp.write_bytes(b"\xef\xbb\xbf" + HEADER + line("77 from NPC - Hits"))
    stamp = target.stat().st_mtime
    os.utime(temp, (stamp, stamp))
    temp.replace(target)
    current = ingest(r, state, NOW + 1)
    assert current.incoming == 7.7 and current.session.generation != first.session.generation
