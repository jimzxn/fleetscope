"""Opt-in two-endpoint smoke test. Never touches the game directory, log files or user settings."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

from .engine import LiveFleet, Session
from .events import Header, parse_record
from .room import RoomClient
from .room_metrics import build_rows, sample_rows
from .room_recording import RoomRecorder, RoomRecording


def probe(public=False):
    clients = []
    feeds = {}
    started = time.monotonic()
    paths = []

    def start(name, code=""):
        client = RoomClient(name, code, local=not public)
        clients.append(client)
        client.start()
        return client

    def wait(client, predicate, seconds=30):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            for c in clients:
                state = c.state()
                if not state["active"]:
                    raise RuntimeError(state["status"])
                if state["ready"]:
                    now = int(time.time())
                    if c in feeds:
                        c.publish(build_rows(feeds[c], {c.name}, now, {}))
                    else:
                        c.publish(sample_rows(state["me"], now))
            state = client.state()
            if predicate(state):
                return state
            time.sleep(0.1)
        raise RuntimeError("超时 · " + client.state()["status"])

    try:
        host = start("TestHost")
        code = wait(host, lambda s: s["invite"])["invite"]
        guest = start("TestGuest", code)
        request = wait(host, lambda s: s["pending"])["pending"][0]
        host.command("approve", request["id"])
        state = wait(guest, lambda s: len(s["members"]) == 2 and all(m["rows"] for m in s["members"]))
        elapsed = round(time.monotonic() - started, 2)
        # Simulated display rows cannot share logs. Exercise the normal live
        # path with isolated in-memory sessions, never the user's log files.
        at = int(time.time())
        stamp = time.strftime("%Y.%m.%d %H:%M:%S", time.gmtime(at))
        sent = []
        received = {c: [] for c in clients}
        for i, c in enumerate(clients):
            if not c.state()["log_supported"]:
                raise RuntimeError("联机原文协商失败")
            shot = "500 to Test Target - Laser - Hits" if i == 0 else "501 对 测试目标 - 脉冲激光器 II - 命中"
            line = f"[ {stamp} ] (combat) {shot}"
            fleet = feeds[c] = LiveFleet()
            session = fleet.sessions[c.name] = Session(Header(c.name, at), Path())
            for _ in range(2):
                session.append(parse_record(line))
                sent.append((c.state()["me"], c.name, line))
            c.set_log_pilots({c.name})
        names = {c.name for c in clients}
        wait(guest, lambda s: set(s["log_pilots"]) == names)
        for c in clients:
            c.send_logs([(pilot, line) for _, pilot, line in sent if pilot == c.name])

        def delivered(_):
            for c in clients:
                entries, gaps = c.drain_logs()
                received[c].extend(entries)
                if gaps or len(received[c]) > len(sent):
                    raise RuntimeError("联机原文重复或缺失")
            return all(len(rows) == len(sent) for rows in received.values())

        state = wait(guest, delivered)
        if any(sorted(rows) != sorted(sent) for rows in received.values()):
            raise RuntimeError("收发战斗原文不符")
        with tempfile.TemporaryDirectory(prefix="fleetscope-room-test-") as tmp:
            expected = []
            with RoomRecorder(Path(tmp)) as writer:
                for _ in range(12 if public else 2):
                    paths.append(state["members"][0]["route"])
                    members = state["members"]
                    ages = {(m["id"], r["pilot"]): m["age"] for m in members for r in m["rows"]}
                    writer.append(members, ages)
                    if not expected:
                        writer.append_logs(received[guest])
                    expected.append((writer.elapsed_ms, members))
                    time.sleep(0.5)
                    state = wait(guest, lambda s: s["ready"] and all(m["rows"] for m in s["members"]))
            with RoomRecording(writer.path) as recording:
                review = recording.load_combat()
                if (
                    recording.log_gaps
                    or sorted(review.lines) != sorted((at, pilot, line) for _, pilot, line in sent)
                    or not review.replay
                    or set(review.replay.tracks) != names
                    or any(len(review.replay.at(name, at).events) != 2 for name in names)
                    or any(c.drain_logs() != ([], 0) for c in clients)
                ):
                    raise RuntimeError("战斗原文复盘不符")
                for ms, roster in reversed(expected):
                    frame = recording.frame_at(ms)
                    for source, stored in zip(roster, frame, strict=True):
                        rows = [dict(row, age=source["age"]) for row in source["rows"]]
                        if stored["rows"] != rows or stored["name"] != source["name"]:
                            raise RuntimeError("录制与联机数据不符")
        return dict(
            ok=True,
            connected_seconds=elapsed,
            paths=paths,
            pilots=2,
            replayed_frames=len(expected),
            replayed_lines=len(review.lines),
            relay_bytes=state["relay_bytes"],
            direct_bytes=state["direct_bytes"],
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return dict(ok=False, error=str(exc))
    finally:
        for client in reversed(clients):
            client.stop()


def run(directory, public=False):
    result = probe(public)
    if directory:
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "room-test.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return 0 if result["ok"] else 1
