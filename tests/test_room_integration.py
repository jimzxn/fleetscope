"""Exercise real iroh endpoints on loopback, without public discovery or relays."""

import asyncio
import threading
import time
from unittest.mock import Mock

import pytest

from fleetscope import room
from fleetscope.room import RoomClient
from fleetscope.room_metrics import sample_rows


def counts(state):
    return {member["name"]: len(member["rows"]) for member in state["members"]}


class LocalRoom:
    def __init__(self):
        self.clients = []
        self.feeds = {}
        self.next_publish = 0
        self.host = self.start("房主")

    def start(self, name, invite=""):
        client = RoomClient(name, invite, local=True)
        self.clients.append(client)
        client.start()
        return client

    def wait(self, client, condition):
        deadline = time.monotonic() + 12
        while True:
            now = time.monotonic()
            if now >= self.next_publish:
                for peer, source in self.feeds.items():
                    if peer.state()["ready"]:
                        peer.publish(sample_rows(source, int(time.time())) if source else [])
                self.next_publish = now + 0.5
            state = client.state()
            if condition(state):
                return state
            if now >= deadline:
                pending = [p["name"] for p in state["pending"]]
                pytest.fail(f"{state['status']}, members={counts(state)}, pending={pending}")
            time.sleep(0.03)

    def renew(self):
        previous = self.host.state()["invite"]
        self.host.command("invite")
        return self.wait(self.host, lambda s: s["invite"] and s["invite"] != previous)["invite"]

    def request(self, name, invite):
        guest = self.start(name, invite)
        state = self.wait(self.host, lambda s: any(p["name"] == name for p in s["pending"]))
        assert name not in counts(state)
        guest_state = guest.state()
        assert not guest_state["ready"]
        assert not any(counts(guest_state).values())
        return guest, next(p["id"] for p in state["pending"] if p["name"] == name)

    def approve(self, guest, request_id):
        self.host.command("approve", request_id)
        state = self.wait(guest, lambda s: s["ready"] and s["members"])
        assert state["members"][0]["id"] == self.host.state()["me"]
        assert not state["invite"]
        return state["me"]

    def closed(self, guest, reason):
        state = self.wait(guest, lambda s: not s["active"])
        assert not state["ready"] and not state["members"]
        assert state["status"] == room.ENDINGS[reason]


@pytest.fixture
def local():
    session = LocalRoom()
    try:
        session.wait(session.host, lambda s: s["ready"] and s["invite"])
        yield session
    finally:
        for client in reversed(session.clients):
            client.stop()
        for client in session.clients:
            session.wait(client, lambda s: not s["active"])


def test_three_peers_approval_conflict_unshare_and_kick(local):
    host = local.host
    host_id = host.state()["me"]
    local.feeds[host] = host_id
    local.wait(host, lambda s: counts(s) == {"房主": 1})
    first, request_id = local.request("后勤", host.state()["invite"])
    first_id = local.approve(first, request_id)
    local.feeds[first] = first_id
    local.wait(host, lambda s: counts(s) == {"房主": 1, "后勤": 1})

    second, request_id = local.request("火力", local.renew())
    second_id = local.approve(second, request_id)
    local.feeds[second] = second_id
    for peer in (host, first, second):
        state = local.wait(peer, lambda s: counts(s) == {"房主": 1, "后勤": 1, "火力": 1})
        assert len(state["members"]) == 3
        assert {m["id"] for m in state["members"]} == {host_id, first_id, second_id}
        assert all(m["age"] >= 0 and "中继" not in m["route"] for m in state["members"])
        for member in state["members"]:
            assert member["rows"] == sample_rows(member["id"], member["rows"][0]["at"])

    local.feeds[second] = first_id
    local.wait(second, lambda s: s["conflict"])
    for peer in (host, first):
        local.wait(peer, lambda s: counts(s) == {"房主": 1, "后勤": 1, "火力": 0})
    local.feeds[second] = second_id
    local.wait(second, lambda s: not s["conflict"] and counts(s).get("火力") == 1)
    local.feeds[first] = None
    for peer in (host, second):
        local.wait(peer, lambda s: counts(s) == {"房主": 1, "后勤": 0, "火力": 1})

    host.command("kick", second_id)
    local.closed(second, "kick")
    local.wait(first, lambda s: counts(s) == {"房主": 1, "后勤": 0})
    host.stop()
    local.closed(first, "close")


def test_invitation_replacement_replay_denial_and_lock(local):
    host = local.host
    old = host.state()["invite"]
    current = local.renew()
    local.closed(local.start("旧码", old), "invite")
    guest, request_id = local.request("申请者", current)
    host.command("deny", request_id)
    local.closed(guest, "deny")
    local.closed(local.start("重用", current), "invite")
    assert not host.state()["pending"]

    before_lock = local.renew()
    host.command("lock", True)
    local.wait(host, lambda s: s["locked"] and not s["invite"])
    local.closed(local.start("锁房", before_lock), "invite")
    host.command("lock", False)
    local.wait(host, lambda s: not s["locked"])
    valid = local.renew()
    member, request_id = local.request("队友", valid)
    local.approve(member, request_id)
    local.closed(local.start("再次加入", valid), "invite")
    local.wait(host, lambda s: counts(s) == {"房主": 0, "队友": 0})
    assert not host.state()["pending"]


def test_invitation_expires_while_room_stays_open(local, monkeypatch):
    monkeypatch.setattr(room, "INVITE_TTL", 2)
    expired = local.renew()
    local.wait(local.host, lambda s: s["ready"] and not s["invite"])
    local.closed(local.start("已过期", expired), "invite")
    assert not local.host.state()["pending"]
    assert local.host.state()["ready"]


def test_cancelled_application_disappears_before_approval(local):
    host = local.host
    guest, request_id = local.request("撤回申请", host.state()["invite"])
    guest.stop()
    local.wait(guest, lambda s: not s["active"])
    local.wait(host, lambda s: not s["pending"])
    host.command("approve", request_id)
    local.renew()  # Wait for the host to process the stale click.
    assert counts(host.state()) == {"房主": 0}


def test_dissolve_while_waiting_for_approval_does_not_retry(local):
    host = local.host
    guest, _ = local.request("待审批", host.state()["invite"])
    guest.local = False  # Retry like a real client, still on loopback.
    host.stop()
    local.closed(guest, "close")


def test_dissolve_before_slow_guest_can_poll_again(local, monkeypatch):
    send = room.Channel.send
    stalled, resume = threading.Event(), threading.Event()

    async def slow_send(self, packet, *args):
        if "rows" in packet and packet["seq"] == 2:
            stalled.set()
            while not resume.is_set():
                await asyncio.sleep(0.02)
        await send(self, packet, *args)

    monkeypatch.setattr(room.Channel, "send", slow_send)
    host = local.host
    guest, request_id = local.request("延迟队员", host.state()["invite"])
    local.approve(guest, request_id)
    guest.local = False
    try:
        assert stalled.wait(3)
        host.stop()
        local.wait(host, lambda s: not s["active"])
    finally:
        resume.set()
    local.closed(guest, "close")
    assert host.drain_logs()[1] > 0  # The final upload could not be confirmed.


def test_stop_interrupts_an_unfinished_endpoint_bind(monkeypatch):
    import iroh

    started, cancelled = threading.Event(), threading.Event()

    async def slow_bind(options):
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.set()

    monkeypatch.setattr(iroh.Endpoint, "bind", slow_bind)
    client = RoomClient("房主", local=True)
    client.start()
    try:
        assert started.wait(2)
    finally:
        client.stop()
        client._thread.join(2)
    assert cancelled.is_set() and not client._thread.is_alive()
    assert not client.state()["active"] and client.state()["status"] == "已离开房间"


def test_duplicate_switches_on_bad_or_frozen_sample_even_with_fresh_heartbeats(monkeypatch):
    clock = 100.0
    monkeypatch.setattr(room, "monotonic", lambda: clock)
    client = RoomClient("房主", local=True)
    host = room._Host(client, Mock(**{"id.return_value": "a" * 64}))
    guest = host.members["b" * 64] = room._Peer("队员", updated=clock)
    (original,) = sample_rows("pilot", 5000)
    client.publish([dict(original, reason="日志静默", windows={})])
    assert host._board()[0]["rows"][0]["reason"] == "日志静默"
    guest.rows = sample_rows("pilot", 8600)
    assert [m["rows"] for m in host._board()] == [[], guest.rows]

    # Returning to normal doesn't displace an equally healthy replacement.
    client.publish([original])
    assert [m["rows"] for m in host._board()] == [[], guest.rows]
    clock += 3
    client.publish(sample_rows("pilot", 5003))
    guest.updated = clock
    extra = sample_rows("other", 8603)
    guest.rows.extend(extra)
    board = host._board()
    assert board[0]["rows"] == sample_rows("pilot", 5003)
    assert board[1]["rows"] == extra

    # Removing the winner restores the one remaining source at its real age.
    clock += 8
    client.publish([])
    guest.updated = clock
    guest.rows = guest.rows[:1]
    board = host._board()
    assert board[1]["rows"] == guest.rows and board[1]["age"] == 11
    assert not host.conflicts
    guest.rows = sample_rows("pilot", 4999)  # Wall clock moved backwards.
    assert host._board()[1]["age"] == 0
    guest.rows.clear()
    host._board()
    assert not host.samples and not host.owners


def test_joining_earlier_does_not_displace_an_existing_publisher(local):
    host = local.host
    earlier, request_id = local.request("先加入", host.state()["invite"])
    local.approve(earlier, request_id)
    later, request_id = local.request("先共享", local.renew())
    pilot_source = local.approve(later, request_id)
    local.feeds[later] = pilot_source
    expected = {"房主": 0, "先加入": 0, "先共享": 1}
    local.wait(earlier, lambda s: counts(s) == expected)
    local.feeds[earlier] = pilot_source
    local.wait(earlier, lambda s: s["conflict"])
    for peer in (host, earlier, later):
        local.wait(peer, lambda s: counts(s) == expected)
    assert not later.state()["conflict"]


def test_same_endpoint_rejoins_after_connection_loss(local, monkeypatch):
    connections = []
    exchange = room._Host._exchange

    async def track_connection(self, uid, peer, conn, channel):
        connections.append((uid, asyncio.get_running_loop(), conn))
        await exchange(self, uid, peer, conn, channel)

    monkeypatch.setattr(room._Host, "_exchange", track_connection)
    host = local.host
    invite = host.state()["invite"]
    assert invite.startswith("FS2-L.")
    guest, request_id = local.request("队友", invite)
    guest_id = local.approve(guest, request_id)
    # Both endpoints are already bound to loopback. Enable normal LAN retries.
    assert guest.lan
    guest.local = False
    local.feeds[guest] = guest_id
    for client in (host, guest):
        local.wait(client, lambda s: counts(s) == {"房主": 0, "队友": 1})

    ((_, loop, conn),) = connections
    loop.call_soon_threadsafe(conn.close, 0, b"test interruption")
    interrupted = local.wait(guest, lambda s: not s["ready"])
    assert interrupted["active"] and not interrupted["members"]
    local.wait(host, lambda s: counts(s) == {"房主": 0, "队友": 0})

    local.feeds[host] = host.state()["me"]
    for client in (host, guest):
        state = local.wait(client, lambda s: s["ready"] and counts(s) == {"房主": 1, "队友": 1})
        assert not state["pending"] and not state["invite"]
        assert len(state["members"]) == 2
        assert state["members"][1]["id"] == guest_id
    assert guest.state()["me"] == guest_id
    assert [uid for uid, _, _ in connections] == [guest_id, guest_id]
    assert connections[1][2] is not conn
