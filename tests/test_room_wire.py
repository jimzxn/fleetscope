"""Protocol boundaries exercised without accessing a public service."""

import asyncio
from unittest.mock import AsyncMock, Mock

import iroh
import pytest

from fleetscope.app import main
from fleetscope.room import RoomClient
from fleetscope.room_wire import MAX_UPLOAD, Channel, Invite, check_members


def test_public_invite_contains_no_direct_address():
    url = iroh.RelayMode.default_mode().relay_map().urls()[0]
    ep = Mock()
    ep.id.return_value = "a" * 64
    ep.addr.return_value.relay_url.return_value = url
    ep.addr.return_value.direct_addresses.return_value = ["192.168.1.1:5555"]
    code = Invite.new(ep, False).encode()
    assert code.startswith("FS2-P.") and "192.168." not in code
    assert Invite.parse(code).encode() == code
    ep.addr.return_value.direct_addresses.assert_not_called()
    ep.addr.return_value.relay_url.return_value = "https://example.com/"
    with pytest.raises(ValueError):
        Invite.new(ep, False)


@pytest.mark.parametrize(
    "suffix",
    ["10.1.2.3:0", "10.1.2.3:65536", "example.com:8822", "203.0.113.1:5000", "10.2.3.4:5555,invalid"],
)
def test_lan_invitation_must_be_bounded_private_ipv4(suffix):
    code = Invite("a" * 64, "b" * 32, suffix, True).encode()
    with pytest.raises(ValueError):
        RoomClient("test", code)


@pytest.mark.parametrize("bad", ["", "  ", "a\n", "<i>host</i>", "a" * 21])
def test_invalid_nickname(bad):
    with pytest.raises(ValueError):
        RoomClient(bad)


def test_untrusted_roster_validation():
    host = dict(name="host", id="a" * 64, age=1, route="本机", rows=[])
    guest = dict(host, name="guest", id="b" * 64, route="直连 25 ms")
    assert check_members([host, guest], host["id"], guest["id"]) == [host, guest]
    for invalid in [
        [guest, host],
        [host],
        [host, guest, guest],
        [host, dict(guest, age=float("nan"))],
        [host, dict(guest, route="unknown")],
        [host, dict(guest, metadata="no")],
    ]:
        with pytest.raises(ValueError):
            check_members(invalid, host["id"], guest["id"])


def test_frame_size_is_checked_before_reading_or_writing_payload():
    stream = Mock()
    channel = Channel(stream)
    channel.rx.read_exact = AsyncMock(return_value=(MAX_UPLOAD + 1).to_bytes(4, "big"))
    with pytest.raises(ValueError):
        asyncio.run(channel.read())
    channel.rx.read_exact.assert_awaited_once_with(4)
    with pytest.raises(ValueError):
        asyncio.run(channel.send({"data": "a" * MAX_UPLOAD}))
    channel.tx.write_all.assert_not_called()


def test_replay_entry_cannot_run_network_probe(monkeypatch):
    monkeypatch.setattr(RoomClient, "start", lambda _: pytest.fail("unexpected connection"))
    assert main(["--review-only", "--room-self-test", "public"]) == 2
