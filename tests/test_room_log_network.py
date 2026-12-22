"""Version negotiation, bounded queues and real iroh loopback combat-log delivery."""

import time

import pytest

from fleetscope import room, room_wire
from fleetscope.room_metrics import sample_rows
from fleetscope.room_wire import LOG_UP, LogCursor, LogQueue

LINE = "[ 2026.12.19 17:14:13 ] (combat) 500 to Training Dummy - Laser - Hits"


def wait(predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if result := predicate():
            return result
        time.sleep(0.025)
    pytest.fail("room log exchange timed out")


def collect(client, count):
    received = []
    lost = 0

    def poll():
        nonlocal lost
        entries, gaps = client.drain_logs()
        received.extend(entries)
        lost += gaps
        return len(received) >= count

    wait(poll)
    return received, lost


def share(client, pilot):
    row = sample_rows(pilot, int(time.time()))[0]
    del row["sample"]
    row["pilot"] = pilot
    client.publish([row])
    client.set_log_pilots({pilot})


@pytest.fixture
def session():
    host = room.RoomClient("Host", local=True)
    clients = [host]
    host.start()

    def join():
        if len(clients) > 1:
            host.command("invite")
        guest = room.RoomClient(f"Guest-{len(clients)}", wait(lambda: host.state()["invite"]), local=True)
        clients.append(guest)
        guest.start()
        request = wait(lambda: host.state()["pending"])[0]
        host.command("approve", request["id"])
        wait(lambda: all(len(c.state()["members"]) == len(clients) for c in clients))
        return guest

    try:
        wait(lambda: host.state()["log_supported"])
        yield host, join
    finally:
        for client in clients:
            client.stop()
        for client in clients:
            client._thread.join(4)
            assert not client._thread.is_alive()


def test_three_way_log_burst_order_same_second_no_history_and_graceful_tail(session):
    host, join = session
    sender = join()
    share(sender, "Pilot")
    uid = sender.state()["me"]
    sender.send_logs([("Pilot", LINE), ("Pilot", LINE)])
    for peer in (sender, host):
        assert collect(peer, 2) == ([(uid, "Pilot", LINE)] * 2, 0)
        assert LINE not in str(peer.state())
        assert peer.drain_logs() == ([], 0)
    spectator = join()
    wait(lambda: spectator.state()["log_pilots"] == ["Pilot"])
    assert spectator.drain_logs() == ([], 0)

    # Deliberately exceed a single request frame. The same timestamp is valid.
    lines = [LINE.replace("Training Dummy", "A" * 1500 + str(i)) for i in range(100)]
    sender.send_logs([("Pilot", line) for line in lines])
    for peer in (sender, host, spectator):
        assert collect(peer, len(lines)) == ([(uid, "Pilot", line) for line in lines], 0)
    wait(lambda: not host.state()["log_down_pending"] and not sender.state()["log_pending"])
    share(host, "HostPilot")
    host_id = host.state()["me"]
    host.send_logs([("HostPilot", LINE)])
    host.stop()
    for peer in (sender, spectator, host):
        assert collect(peer, 1) == ([(host_id, "HostPilot", LINE)], 0)


def test_authorization_gaps_samples_duplicate_source_and_withdrawal(session):
    host, join = session
    guest = join()
    share(host, "Pilot")
    wait(lambda: guest.state()["log_pilots"] == ["Pilot"])
    share(guest, "Pilot")
    wait(lambda: guest.state()["conflict"])
    guest.send_logs([("Pilot", LINE)])
    wait(lambda: not guest.state()["log_pending"])
    for peer in (host, guest):
        assert peer.drain_logs() == ([], 1)

    sample = sample_rows("sample", int(time.time()))
    guest.publish(sample)
    guest.set_log_pilots({sample[0]["pilot"]})
    guest.send_logs([(sample[0]["pilot"], LINE)])
    assert not guest.state()["log_pending"]
    host.set_log_pilots(set())
    host.send_logs([("Pilot", LINE)])
    assert not host.state()["log_pending"]
    wait(lambda: not guest.state()["log_pilots"])
    share(guest, "Other")
    guest.publish([dict(pilot="Other", reason="日志静默", windows={}, at=int(time.time()))])
    guest.send_logs([("NoConsent", LINE), ("Other", "chat"), ("Other", LINE)])
    guest.mark_log_gap()
    for peer in (guest, host):
        assert collect(peer, 1) == ([(guest.state()["me"], "Other", LINE)], 2)
    guest.send_logs([("Other", LINE)])
    guest.stop()
    assert collect(host, 1)[0][0][1:] == ("Other", LINE)


def test_host_closure_waits_for_multiple_upload_packets_before_final_spectator_poll(session):
    host, join = session
    sender, observer = join(), join()
    share(sender, "Pilot")
    wait(lambda: observer.state()["log_pilots"] == ["Pilot"])
    lines = [LINE.replace("Training Dummy", "P" * 1500 + str(i)) for i in range(80)]
    sender.send_logs([("Pilot", line) for line in lines])
    host.stop()
    for client in (host, sender, observer):
        assert client.wait_stopped(3)
        entries, gaps = client.drain_logs()
        assert not gaps
        assert [line for _, _, line in entries] == lines


def test_legacy_handshake_receives_only_snapshots(session, monkeypatch):
    send = room.Channel.send
    seen = []

    async def legacy(self, packet, *args):
        if "token" in packet:
            packet.pop("log_v", None)
        if "accepted" in packet or "seq" in packet:
            seen.append(set(packet))
        await send(self, packet, *args)

    monkeypatch.setattr(room.Channel, "send", legacy)
    host, join = session
    guest = join()
    assert not guest.state()["log_supported"]
    share(guest, "Older")
    guest.send_logs([("Older", LINE)])
    share(host, "Newer")
    host.send_logs([("Newer", LINE)])
    assert collect(host, 1)[0][0][1:] == ("Newer", LINE)
    wait(lambda: all(m["rows"] for m in guest.state()["members"]))
    assert guest.drain_logs() == ([], 0)
    assert all("logs" not in fields and "log_v" not in fields for fields in seen)
    assert {"accepted"} in seen


def test_chinese_notifications_require_support_on_each_hop(session, monkeypatch):
    host, join = session
    modern = join()
    send = room.Channel.send

    async def legacy(self, packet, *args):
        packet.pop("zh_cap", None)
        await send(self, packet, *args)

    monkeypatch.setattr(room.Channel, "send", legacy)
    older = join()
    assert modern.state()["log_supported"] and older.state()["log_supported"]
    shot = "[ 2026.12.19 17:14:13 ] (combat) 220 对 测试目标 - 425mm磁轨炮 II - 命中"
    cap = "[ 2026.12.19 17:14:13 ] (notify) 激光炮需要18单位电荷。电容器只有1单位。"
    english = (
        "[ 2026.12.19 17:14:13 ] (notify) Laser requires 18 units of charge. The capacitor has only 1 unit."
    )
    for sender, name in [(modern, "新"), (host, "房主"), (older, "旧")]:
        share(sender, name)
        sender.send_logs([(name, entry) for entry in (shot, cap, english)])
        for peer in (host, modern, older):
            compatible = sender is not older and peer is not older
            expected = [shot, cap, english] if compatible else [shot, english]
            entries, gaps = collect(peer, len(expected))
            assert [row[-1] for row in entries] == expected
            assert gaps == int(not compatible)
            assert peer.state()["ready"]


def test_log_cursor_bounded_retries_revoke_and_invalid_line(monkeypatch):
    monkeypatch.setattr(room_wire, "LOG_LIMIT", 3)
    q, cursor = LogQueue(), LogCursor()
    for pilot in ("A", "B", "A", "B"):
        q.append((pilot, LINE))
    assert q.gaps == 1 and len(q.items) == 3
    q.retain({"B"})
    packet = q.packet({"B"}, 0, LOG_UP)
    assert cursor.receive(packet, upload=True) == ({"B"}, set(), [("B", LINE)] * 2, 2)
    assert cursor.receive(packet, upload=True)[2:] == ([], 0)
    q.confirm(cursor.last)
    assert not q.size and not q.items
    q.append(("B", LINE + "\nchat"))
    with pytest.raises(ValueError):
        cursor.receive(q.packet({"B"}, 0, LOG_UP), upload=True)
