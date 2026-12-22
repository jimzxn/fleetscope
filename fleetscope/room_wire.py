"""FleetScope v2 wire format. Only bind an endpoint on explicit create/join."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import secrets
from dataclasses import dataclass

from .room_metrics import validate_rows

ALPN = b"fleetscope/room/2"
MAX_MEMBERS = 12
MAX_UPLOAD = 32 * 1024
MAX_DOWNLOAD = (MAX_UPLOAD + 512) * MAX_MEMBERS
LAN_RANGES = tuple(
    ipaddress.ip_network(value)
    for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.1/32")
)


def nickname(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[\w .-]{1,20}", name) or not name.strip():
        raise ValueError("昵称请填写 1 到 20 个字，可使用汉字、字母、数字、空格、点、下划线或短横线")
    return name.strip()


def lan_address(value: str) -> bool:
    try:
        address, port = value.split(":")
        ip = ipaddress.IPv4Address(address)
        return (
            any(ip in network for network in LAN_RANGES)
            and port.isascii()
            and port.isdecimal()
            and 1024 <= int(port) <= 65535
        )
    except ValueError:
        return False


@dataclass(frozen=True)
class Invite:
    host: str
    token: str
    route: str
    lan: bool

    def encode(self):
        mode = "L" if self.lan else "P"
        return f"FS2-{mode}.{self.host}.{self.token}.{self.route}"

    @classmethod
    def new(cls, endpoint, lan: bool):
        addr = endpoint.addr()
        if lan:
            choices = [a for a in addr.direct_addresses() if lan_address(a)]
            if not choices:
                raise ValueError("没有可用的局域网 IPv4 地址，请检查网络或改用公网模式")
            route = ",".join(choices[:8])
        else:
            relay = addr.relay_url()
            if not relay:
                raise ValueError("尚未连通公网中继，请检查网络后重试")
            route = relay.split("/")[2].split(".")[0]
            if relay != relay_url(route):
                raise ValueError("中继地址不受支持")
        return cls(str(endpoint.id()), secrets.token_urlsafe(24), route, lan)

    @classmethod
    def parse(cls, value: str):
        error = ValueError("邀请格式无效，请复制完整的 FS2- 邀请码")
        if len(value) > 512:
            raise error
        match = re.fullmatch(r"FS2-([LP])\.([0-9a-f]{64})\.([A-Za-z0-9_-]{32})\.(.+)", value.strip())
        if not match:
            raise error
        mode, host, token, route = match.groups()
        if mode == "L":
            addresses = route.split(",")
            if len(addresses) > 8 or not all(map(lan_address, addresses)):
                raise error
        elif not re.fullmatch(r"[a-z0-9-]{1,32}", route):
            raise error
        return cls(host, token, route, mode == "L")

    def address(self):
        import iroh

        remote = iroh.EndpointId.from_string(self.host)
        if self.lan:
            return iroh.EndpointAddr(remote, None, self.route.split(","))
        return iroh.EndpointAddr(remote, relay_url(self.route), [])


def relay_url(label):
    import iroh

    # Never allow the invitation to specify an arbitrary relay or DNS name.
    for url in iroh.RelayMode.default_mode().relay_map().urls():
        if url.split("/")[2].split(".")[0] == label:
            return url
    raise ValueError("邀请码中的中继不可用，请核对双方版本并重新邀请")


def route(conn) -> str:
    for path in conn.paths():
        if path.is_selected:
            label = "直连" if path.is_ip else "中继"
            return f"{label} {min(path.rtt_ms, 99999)} ms"
    return "协商中"


def check_members(members, host, me):
    if type(members) is not list or not 1 <= len(members) <= MAX_MEMBERS:
        raise ValueError
    seen = set()
    for m in members:
        if type(m) is not dict or m.keys() != {"id", "name", "age", "route", "rows"}:
            raise ValueError
        uid = m["id"]
        if not isinstance(uid, str) or not re.fullmatch("[0-9a-f]{64}", uid) or uid in seen:
            raise ValueError
        seen.add(uid)
        m["name"] = nickname(m["name"])
        if type(m["age"]) not in (float, int) or not 0 <= m["age"] <= 86400 or not math.isfinite(m["age"]):
            raise ValueError
        if not isinstance(m["route"], str) or not re.fullmatch(
            r"本机|协商中|离线|(?:直连|中继) [0-9]{1,5} ms", m["route"]
        ):
            raise ValueError
        m["rows"] = validate_rows(m["rows"])
    if members[0]["id"] != host or me not in seen:
        raise ValueError
    return members


class Channel:
    """A bounded request/reply stream. QUIC handles integrity and ordered delivery."""

    def __init__(self, stream):
        self.tx = stream.send()
        self.rx = stream.recv()

    async def send(self, packet, limit=MAX_UPLOAD):
        body = json.dumps(packet, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
        if len(body) > limit:
            raise ValueError
        await asyncio.wait_for(self.tx.write_all(len(body).to_bytes(4, "big") + body), 6)

    async def read(self, limit=MAX_UPLOAD, timeout=10):
        async with asyncio.timeout(timeout):
            length = int.from_bytes(await self.rx.read_exact(4), "big")
            if not 2 <= length <= limit:
                raise ValueError
            data = json.loads((await self.rx.read_exact(length)).decode("utf-8"))
            if type(data) is not dict:
                raise ValueError
            return data

    async def end(self, reason):
        await self.send({"end": reason})
        await self.tx.finish()
        await asyncio.wait_for(self.tx.stopped(), 1)
