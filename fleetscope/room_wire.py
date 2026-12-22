"""FleetScope v2 wire format. Only bind an endpoint on explicit create/join."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import math
import re
import secrets
from collections import deque
from dataclasses import dataclass

from .room_lines import validate_line
from .room_metrics import MAX_PILOTS, validate_pilot, validate_rows

ALPN = b"fleetscope/room/2"
MAX_MEMBERS = 12
MAX_UPLOAD = 32 * 1024
MAX_DOWNLOAD = (MAX_UPLOAD + 512) * MAX_MEMBERS
LOG_VERSION = 1
LOG_LIMIT = 2048
LOG_BYTES = 2 * 1024 * 1024
LOG_UP = 64 * 1024
LOG_DOWN = 256 * 1024
# Allow room for the extra pilot names and intended recipients only after negotiation.
RAW_UPLOAD = MAX_UPLOAD + LOG_UP + 8192
RAW_DOWNLOAD = MAX_DOWNLOAD + LOG_DOWN + 65536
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


def check_link(age, route):
    if type(age) not in (float, int) or not 0 <= age <= 86400 or not math.isfinite(age):
        raise ValueError
    if not isinstance(route, str) or not re.fullmatch(r"本机|协商中|离线|(?:直连|中继) [0-9]{1,5} ms", route):
        raise ValueError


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
        check_link(m["age"], m["route"])
        m["rows"] = validate_rows(m["rows"])
    if members[0]["id"] != host or me not in seen:
        raise ValueError
    return members


def _serial(value):
    if type(value) is not int or not 0 <= value < 2**53:
        raise ValueError
    return value


def _log_id(uid):
    if not isinstance(uid, str) or not re.fullmatch("[0-9a-f]{64}", uid):
        raise ValueError
    return uid


class LogQueue:
    """A bounded per-recipient FIFO. Never replay a backlog to a new audience."""

    def __init__(self):
        self.items = deque()
        self.size = self.serial = self.gaps = 0

    def append(self, fields, audience=frozenset()):
        self.serial += 1
        row = (self.serial, *fields)
        cost = len(json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode()) + 1
        while self.items and (len(self.items) >= LOG_LIMIT or self.size + cost > LOG_BYTES):
            self.size -= self.items.popleft()[2]
            self.gaps += 1
        self.items.append((row, audience, cost))
        self.size += cost

    def retain(self, pilots):
        kept = deque()
        for row, audience, cost in self.items:
            if row[-2] in pilots:
                kept.append((row, audience, cost))
            else:
                self.gaps += 1
                self.size -= cost
        self.items = kept

    def confirm(self, ack):
        if _serial(ack) > self.serial:
            raise ValueError
        while self.items and self.items[0][0][0] <= ack:
            self.size -= self.items.popleft()[2]

    def packet(self, pilots, ack, limit):
        audience = self.items[0][1] if self.items else frozenset()
        batch = []
        for row, targets, cost in self.items:
            if cost > limit or targets != audience:
                break
            batch.append(list(row))
            limit -= cost
        return dict(
            batch=batch,
            to=sorted(audience),
            pilots=sorted(pilots),
            ack=ack,
            gaps=self.gaps,
            more=len(batch) < len(self.items),
        )


class LogCursor:
    """Suppress retransmits by queue sequence, never by timestamp or text."""

    def __init__(self):
        self.last = self.gaps = 0

    def receive(self, packet, *, upload):
        if type(packet) is not dict or type(packet.get("more")) is not bool:
            raise ValueError
        pilots, targets, batch = packet["pilots"], packet["to"], packet["batch"]
        if (
            type(pilots) is not list
            or len(pilots) > MAX_PILOTS * (1 if upload else MAX_MEMBERS)
            or type(targets) is not list
            or len(targets) > (MAX_MEMBERS if upload else 0)
            or type(batch) is not list
            or len(batch) > LOG_LIMIT
        ):
            raise ValueError
        for pilot in pilots:
            validate_pilot(pilot)
        audience = {_log_id(uid) for uid in targets}
        gaps = _serial(packet["gaps"])
        if gaps < self.gaps or gaps - self.gaps > 2**32:
            raise ValueError
        new, previous = [], 0
        for item in batch:
            if type(item) is not list or len(item) != (3 if upload else 4):
                raise ValueError
            serial = _serial(item[0])
            if serial <= previous:
                raise ValueError
            previous = serial
            if serial <= self.last:
                continue
            if not upload:
                _log_id(item[1])
            validate_pilot(item[-2])
            validate_line(item[-1])
            new.append(tuple(item[1:]))
        delta = gaps - self.gaps
        self.last, self.gaps = max(previous, self.last), gaps
        return set(pilots), audience, new, delta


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

    async def end(self, reason, logs=None):
        if logs is None:
            await self.send({"end": reason})
        else:
            await self.send({"end": reason, "logs": logs}, RAW_DOWNLOAD)
        await self.tx.finish()
        await asyncio.wait_for(self.tx.stopped(), 1)
