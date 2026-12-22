"""Opt-in two-endpoint smoke test. Never touches the game directory, log files or user settings."""

from __future__ import annotations

import json
import time

from .room import RoomClient
from .room_metrics import sample_rows


def probe(public=False):
    clients = []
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
                    c.publish(sample_rows(state["me"], int(time.time())))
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
        for _ in range(12 if public else 2):
            paths.append(state["members"][0]["route"])
            time.sleep(0.5)
            state = wait(guest, lambda s: s["ready"] and all(m["rows"] for m in s["members"]))
        return dict(
            ok=True,
            connected_seconds=elapsed,
            paths=paths,
            pilots=2,
            relay_bytes=state["relay_bytes"],
            direct_bytes=state["direct_bytes"],
        )
    except RuntimeError as exc:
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
