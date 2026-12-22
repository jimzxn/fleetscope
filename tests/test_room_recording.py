"""The local room log has a narrower scope than the online room state."""

import json
import zlib

import pytest

from fleetscope import room_recording as logs
from fleetscope.room_metrics import sample_rows
from fleetscope.room_recording import RoomRecorder, RoomRecording


def member():
    return dict(
        id="secret-peer",
        name="指挥",
        age=0.5,
        route="中继 172 ms",
        rows=sample_rows("x", 1000),
        invite="secret-invite",
        pending=["secret-name"],
        ip="secret-address",
    )


def record(writer, m):
    writer.append([m], {(m["id"], r["pilot"]): m["age"] for r in m["rows"]})


def test_privacy_and_stable_local_aliases(tmp_path, monkeypatch):
    ms = 0
    monkeypatch.setattr(RoomRecorder, "elapsed_ms", property(lambda self: ms))
    m = member()
    with RoomRecorder(tmp_path) as writer:
        record(writer, m)
        ms = 500
        writer.append([], {})
        ms = 1000
        record(writer, m)
        ms = 1500
        record(writer, dict(m, id="another-secret"))
        ms = 7000
        record(writer, m)
    raw = writer.path.read_bytes()[logs._HEADER.size :]
    while raw:
        _, n = logs._FRAME.unpack_from(raw)
        if not n:
            break
        body = zlib.decompress(raw[logs._FRAME.size :][:n])
        assert b"secret" not in body and b"invite" not in body and b"pending" not in body
        raw = raw[logs._FRAME.size + n :]
    with RoomRecording(writer.path) as log:
        first = log.frame_at(0)
        assert log.frame_at(-1) is first and log.frame_at(499) is first
        assert log.frame_at(500) == []
        assert log.frame_at(1000) == first
        assert log.frame_at(1500)[0]["id"] != first[0]["id"]
        assert log.frame_at(5000) == []  # A suspended PC did not observe anything.
        assert log.frame_at(8000) == first and not log.recovered
    assert "ages" not in m and "age" not in m["rows"][0]


def test_recover_partial_last_frame_and_handle_bad_first_frame(tmp_path, monkeypatch):
    ms = 0
    monkeypatch.setattr(RoomRecorder, "elapsed_ms", property(lambda self: ms))
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        ms = 1000
        writer.append([], {})
        ms = 1500
        record(writer, member())
    path = writer.path
    original = path.read_bytes()
    for missing, end in [(1, 1500), (8, 1500), (15, 1000)]:
        path.write_bytes(original[:-missing])
        with RoomRecording(path) as log:
            assert log.recovered and log.duration_ms == end
            assert log.frame_at(500)[0]["name"] == "指挥" and not log.frame_at(1000)
    for data in (b"", b"bad file" * 20, original[:36]):
        path.write_bytes(data)
        with pytest.raises(ValueError):
            RoomRecording(path)


@pytest.mark.parametrize(
    "invalid",
    [
        {"id": "secret-device"},
        {"route": "192.168.1.1"},
        {"age": -1},
        {"ages": []},
        {"ages": [float("inf")]},
        {"rows": [{"pilot": "a"}]},
        {"raw": "text"},
    ],
)
def test_invalid_recorded_frames_fail_closed(tmp_path, invalid):
    m = member()
    frame = {k: m[k] for k in ("name", "age", "rows", "route")}
    frame.update(id="1", ages=[1])
    frame.update(invalid)
    body = zlib.compress(json.dumps([frame]).encode())
    path = tmp_path / "invalid.fsroom"
    path.write_bytes(logs._HEADER.pack(logs._MAGIC, 1000) + logs._FRAME.pack(0, len(body)) + body)
    with pytest.raises(ValueError):
        RoomRecording(path)


def test_oversized_and_backwards_frames_are_rejected(tmp_path):
    path = tmp_path / "oversize.fsroom"
    header = logs._HEADER.pack(logs._MAGIC, 1000)
    for data in (b" " * (logs._MAX_BODY + 1) + b"[]", b"[" * 8000):
        packed = zlib.compress(data)
        path.write_bytes(header + logs._FRAME.pack(0, len(packed)) + packed)
        with pytest.raises(ValueError):
            RoomRecording(path)
    packet = zlib.compress(b"[]")
    path.write_bytes(header + b"".join(logs._FRAME.pack(ms, len(packet)) + packet for ms in (0, 500, 1)))
    with pytest.raises(ValueError):
        RoomRecording(path)


HIT = "[ 2026.12.19 17:13:36 ] (combat) 1364 from Target[TEST](Vargur) - 800mm Repeating Cannon II - Hits"


def test_combat_blocks_preserve_duplicate_lines_and_replay_without_network_ids(tmp_path):
    later = HIT.replace("13:36", "13:39")
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        writer.append_logs([("secret-peer", "Alpha", later)], gaps=2)
        writer.append_logs([("secret-peer", "Alpha", HIT)] * 2 + [("secret-guest", "Bravo", HIT)])
        writer.append_logs([], gaps=1)
    with RoomRecording(writer.path) as log:
        assert log.has_logs and log.log_gaps == 3
        assert len(log.frame_at(0)) == 1
        with pytest.raises(ValueError, match="取消"):
            log.load_combat(lambda: True)
        result = log.load_combat()
        assert [line for _, _, line in result.lines] == [HIT, HIT, HIT, later]
        assert set(result.replay.tracks) == {"Alpha", "Bravo"}
        events = result.replay.tracks["Alpha"][0].events
        assert len(events) == 3 and events[0].hull == "Vargur" and events[0].peer == "Target"
        assert events[0] == events[1] and events[2].at == events[0].at + 3
        assert "secret" not in str(result.lines)
        assert log.frame_at(0)[0]["name"] == "指挥"
        for offset, length in log._log_offsets:
            assert b"secret" not in zlib.decompress(writer.path.read_bytes()[offset : offset + length])


def test_old_recording_and_optional_raw_blocks(tmp_path):
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
    path = writer.path
    path.write_bytes(logs._LEGACY + path.read_bytes()[8:])
    with RoomRecording(path) as log:
        assert not log.has_logs and log.log_gaps == 0 and not log.recovered
        assert log.frame_at(0)[0]["name"] == "指挥" and not log.load_combat().lines
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        writer.append_logs([("a", "Alpha", HIT), ("b", "Alpha", HIT)])
        writer.append_logs([("b", "Alpha", HIT)] * 1200)
    with RoomRecording(writer.path) as log:
        result = log.load_combat()
        assert len(result.lines) == 1202 and len(result.replay.tracks) == 2
    writer.path.write_bytes(writer.path.read_bytes()[:-12])
    with RoomRecording(writer.path) as log:
        assert log.recovered and log.has_logs and len(log.load_combat().lines) == 1026


def test_unknown_combat_text_remains_readable_without_fake_metrics(tmp_path):
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        raw = "[ 2026.12.19 17:13:36 ] (combat) Unrecognized <b>raw</b> message"
        writer.append_logs([("a", "Alpha", raw)])
    with RoomRecording(writer.path) as log:
        result = log.load_combat()
        assert result.lines[0][2] == raw and result.replay is None


def test_aliases_do_not_merge_with_real_names_and_large_gap_report_keeps_board(tmp_path):
    with RoomRecorder(tmp_path) as writer:
        writer.append([], {})
        writer.append_logs([("a", "Alpha", HIT), ("b", "Alpha", HIT), ("b", "Alpha · 成员 1", HIT)], 2**32)
        record(writer, member())
    with RoomRecording(writer.path) as log:
        assert len(log.load_combat().replay.tracks) == 3 and log.log_gaps == logs._GAP - 1
        assert log.frame_at(log.duration_ms)


def test_log_limit_is_visible_and_does_not_stop_board(tmp_path, monkeypatch):
    monkeypatch.setattr(logs, "_MAX_LOG_LINES", 2)
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        writer.append_logs([("a", "Alpha", HIT)] * 3)
        assert writer.log_full and writer.log_count == 2
        record(writer, member())
    with RoomRecording(writer.path) as log:
        assert log.log_gaps == 1 and len(log.load_combat().lines) == 2
        assert log.frame_at(log.duration_ms)[0]["name"] == "指挥"


@pytest.mark.parametrize("line", [HIT.replace("combat", "chat"), HIT + "\n" + HIT, "junk"])
def test_reject_unapproved_channel_on_disk_and_on_load(tmp_path, line):
    with RoomRecorder(tmp_path) as writer:
        record(writer, member())
        with pytest.raises(ValueError):
            writer.append_logs([("a", "Alpha", line)])
    path = writer.path
    body = zlib.compress(json.dumps([["1", "Alpha", line]]).encode())
    old = path.read_bytes()
    path.write_bytes(old[:-8] + logs._FRAME.pack(0, len(body) | logs._LOG) + body + old[-8:])
    with RoomRecording(path) as log:
        with pytest.raises(ValueError):
            log.load_combat()
        assert log.frame_at(0)
