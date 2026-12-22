import os
from pathlib import Path

from fleetscope.engine import LiveFleet, snapshot
from fleetscope.events import TIME_FMT, timestamp, utc
from fleetscope.profiles import Pilot
from fleetscope.reader import LiveReader
from fleetscope.replay import index_folder, load_files

BASE = timestamp("2026.01.01 00:00:00")


def head(name, start=0):
    return f"  Gamelog\r\n  Listener: {name}\r\n  Session Started: {utc(BASE + start, TIME_FMT)}\r\n".encode()


def line(t=20, n=25, content=""):
    text = content or f"{n} remote armor repaired to 测试员 - Test II"
    return f"[ {utc(BASE + t, TIME_FMT)} ] (combat) {text}\r\n".encode()


def append(path, chunk):
    with path.open("ab") as stream:
        stream.write(chunk)


def update(reader, fleet, t):
    b = reader.poll(BASE + t, force_scan=True)
    fleet.apply(b)
    return b


def test_three_pilots_half_line_rotation_and_relog(tmp_path):
    r = LiveReader(tmp_path)
    f = LiveFleet()
    update(r, f, 18)
    paths = [tmp_path / f"new-{n}.txt" for n in range(3)]
    for n, p in enumerate(paths):
        p.write_bytes(head(f"Pilot {n}")[:-1])
    update(r, f, 19)
    assert not f.sessions
    for n, p in enumerate(paths):
        msg = line(n + 20, 10 + n)
        append(p, b"\n" + msg + msg[: msg.index("测".encode()) + 1])
    update(r, f, 23)
    for s in f.sessions.values():
        assert len(s.events) == 1
    for n, p in enumerate(paths):
        msg = line(n + 20, 10 + n)
        append(p, msg[msg.index("测".encode()) + 1 :] + msg)
    for _ in range(3):
        update(r, f, 23)
    assert len(f.sessions) == 3
    for n in range(3):
        s = f.sessions[f"Pilot {n}"]
        assert len(s.events) == 3 and sum(e.amount for e in s.events) == 3 * (10 + n)
    newer = tmp_path / "relog.txt"
    newer.write_bytes(head("Pilot 1", 24) + line(25, 200))
    update(r, f, 25)
    append(paths[1], line(26, 888))
    update(r, f, 26)
    assert [e.amount for e in f.sessions["Pilot 1"].events] == [200]
    paths[0].write_bytes(head("Pilot X", 27) + line(27, 5))
    update(r, f, 27)
    assert f.sessions["Pilot 0"].error and f.sessions["Pilot X"].events[0].amount == 5
    sibling = tmp_path / "new.tmp"
    sibling.write_bytes(head("Pilot X", 28) + line(28, 1))
    os.replace(sibling, paths[0])
    update(r, f, 28)
    assert [e.amount for e in f.sessions["Pilot X"].events] == [1]


def test_backfill_and_recovery(tmp_path):
    root = tmp_path / "sub"
    r = LiveReader(root)
    f = LiveFleet()
    assert update(r, f, 19).error
    root.mkdir()
    path = root / "1.txt"
    evt = "Warp disruption attempt from Moon to you!"
    path.write_bytes(head("A") + line(20, content=evt))
    update(r, f, 20)

    def snap(t):
        return snapshot("A", f.sessions["A"], Pilot(), BASE + t, 10)

    assert not snap(20).alert and snap(20).last_ew
    append(path, line(21, content=evt))
    update(r, f, 21)
    assert snap(21).alert
    root.rename(tmp_path / "away")
    update(r, f, 22)
    assert not snap(22).enabled
    Path(tmp_path / "away").rename(root)
    append(path, line(23, content=evt))
    update(r, f, 23)
    assert not snap(23).alert and snap(23).efficiency is None
    assert snap(43).efficiency is None
    path.unlink()
    update(r, f, 44)
    assert snap(44).reason == "日志异常"
    path.write_bytes(head("A", 45) + line(45, 100))
    update(r, f, 45)
    assert snap(45).rep_out is None and snap(45).efficiency == 100


def test_cold_file_wakes_and_history(tmp_path):
    r = LiveReader(tmp_path)
    f = LiveFleet()
    p = tmp_path / "cold.txt"
    p.write_bytes(head("A") + line(10))
    os.utime(p, (BASE - 5000, BASE - 5000))
    (tmp_path / "no.txt").write_bytes(b"-----\n  Gamelog\n  Session Started: 2026.01.01 00:00:00\n-------\n")
    update(r, f, 19)
    assert not f.sessions
    append(p, line(20))
    update(r, f, 20)
    assert f.sessions["A"].combat == 2
    append(p, b"[ 2026.01.01 00:")
    update(r, f, 21)
    assert f.sessions["A"].combat == 2
    catalog, fail = index_folder(tmp_path)
    assert len(catalog) == 1 and not fail and catalog[0].count == 2
    replay = load_files([p, p])
    assert len(replay.at("A").events) == 2
