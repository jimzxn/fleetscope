"""Private, opt-in fleet rooms. One asyncio worker owns each ephemeral iroh endpoint."""

from __future__ import annotations

import asyncio
import secrets
import threading
from copy import deepcopy
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from time import monotonic

from .room_metrics import validate_rows
from .room_wire import ALPN, MAX_DOWNLOAD, MAX_MEMBERS, Channel, Invite, check_members, nickname, route

INVITE_TTL = 600
REJOIN_TTL = 45
SNAPSHOT_TTL = 10
CONFLICT = "同一角色已有其他成员共享，重复项已排除"
ENDINGS = {
    "invite": "邀请已失效、已使用或房间已锁定，请向房主索取新邀请",
    "deny": "申请未获批准或已超时",
    "kick": "房主已移除你",
    "full": "房间已满，请稍后再试",
    "close": "房主已关闭房间",
}


class RoomClient:
    """The UI exchanges immutable snapshots and commands, never network objects."""

    def __init__(self, name: str, invite: str = "", *, local=False, lan=False):
        self.name = nickname(name)
        self.ticket = Invite.parse(invite) if invite else None
        self.lan = self.ticket.lan if self.ticket else lan or local
        self.local = local  # Loopback only in the automated test harness.
        self._stop = threading.Event()
        self._commands = SimpleQueue()
        self._published = ([], monotonic())
        self._state = dict(
            status="正在连接",
            active=False,
            ready=False,
            locked=False,
            invite="",
            pending=[],
            members=[],
            me="",
            conflict="",
            relay_bytes=0,
            direct_bytes=0,
        )
        self._updated = monotonic()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="FleetScopeRoom", daemon=False)

    def start(self):
        self._update(active=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self.publish([])

    def state(self):
        with self._lock:
            state = self._state.copy()
            elapsed = monotonic() - self._updated
        state = deepcopy(state)
        for member in state["members"]:
            member["age"] += elapsed
        return state

    def _update(self, **fields):
        with self._lock:
            if "members" in fields:
                self._updated = monotonic()
            self._state.update(fields)

    def publish(self, rows):
        self._published = (deepcopy(validate_rows(rows)), monotonic())

    def command(self, action, value=None):
        self._commands.put((action, value))

    def _run(self):
        try:
            status = asyncio.run(self._serve())
        except (ImportError, OSError):
            status = "网络组件加载失败，请完整解压测试包并检查防火墙"
        except ValueError as exc:
            status = "房间数据不兼容，请核对版本"
            if str(exc).startswith(("没有可用", "邀请码", "尚未连通", "中继地址")):
                status = str(exc)
        except Exception as exc:
            status = f"联机失败（{type(exc).__name__}），请检查网络并重试"
        finally:
            self._published = ([], monotonic())
            self.ticket = None
        self._update(
            status=status,
            active=False,
            ready=False,
            members=[],
            pending=[],
            invite="",
            me="",
            conflict="",
        )

    async def _serve(self):
        import iroh

        # Minimal deliberately omits address lookup/publication. Only the invitation
        # supplies a destination. LAN mode never enables external relay services.
        options = iroh.EndpointOptions(
            preset=iroh.preset_minimal(),
            alpns=[] if self.ticket else [ALPN],
            relay_mode=iroh.RelayMode.disabled() if self.lan else iroh.RelayMode.default_mode(),
            bind_addr="127.0.0.1:0" if self.local else None,
        )
        endpoint = await asyncio.wait_for(iroh.Endpoint.bind(options), 8)
        try:
            self._update(me=str(endpoint.id()))
            if self.ticket:
                task = asyncio.create_task(self._join(endpoint))
            else:
                task = asyncio.create_task(_Host(self, endpoint).run())
            while not task.done() and not self._stop.is_set():
                await asyncio.sleep(0.06)
            if task.done():
                return task.result()
            # Allow an in-flight update to carry a graceful leave/close.
            try:
                return await asyncio.wait_for(task, 1.2)
            except TimeoutError:
                return "已离开房间"
        finally:
            await asyncio.wait_for(endpoint.close(), 4)

    async def _join(self, endpoint):
        import iroh

        address = self.ticket.address()
        deadline = monotonic() + REJOIN_TTL
        me = str(endpoint.id())
        while not self._stop.is_set():
            self._update(status="正在连接房主 · 局域网" if self.lan else "正在连接房主 · 自动穿透")
            conn = None
            try:
                conn = await asyncio.wait_for(endpoint.connect(address, ALPN), 14)
                if str(conn.remote_id()) != self.ticket.host:
                    return "房主身份不符，已断开"
                self._traffic(conn)
                channel = Channel(await conn.open_bi())
                await channel.send({"token": self.ticket.token, "name": self.name})
                self._update(status="已连接，等待房主批准")
                decision = await channel.read(512, 100)
                if decision != {"accepted": True}:
                    return ENDINGS.get(decision.get("end"), "房主未批准")
                uid = 0
                while not self._stop.is_set():
                    uid += 1
                    rows, at = self._published
                    await channel.send({"seq": uid, "rows": rows if monotonic() - at < SNAPSHOT_TTL else []})
                    packet = await channel.read(MAX_DOWNLOAD)
                    if "end" in packet:
                        return ENDINGS.get(packet["end"], "房间已关闭")
                    if packet.get("seq") != uid or type(packet.get("locked")) is not bool:
                        raise ValueError
                    members = check_members(packet["members"], self.ticket.host, me)
                    path = route(conn)
                    self._traffic(conn)
                    members[0]["route"] = path
                    for member in members:
                        if member["id"] == me:
                            member["route"] = "本机"
                    self._update(
                        ready=True,
                        status="已加入 · " + path,
                        members=members,
                        locked=packet["locked"],
                        conflict=CONFLICT if packet.get("conflict") else "",
                    )
                    deadline = monotonic() + REJOIN_TTL
                    await asyncio.sleep(0.5)
                await channel.end("leave")
                break
            except (iroh.IrohError, TimeoutError, OSError):
                if self.local or monotonic() >= deadline:
                    return "与房主失去连接，请检查网络并索取新邀请"
                self._update(ready=False, status="连接中断，正在重连", members=[])
                await asyncio.sleep(1)
            finally:
                if conn:
                    conn.close(0, b"done")
        return "已离开房间"

    def _traffic(self, conn):
        # Keep peak per-path counters for the connection probe, never addresses.
        for p in conn.paths():
            key = "relay_bytes" if p.is_relay else "direct_bytes"
            self._update(**{key: max(self._state[key], p.stats.udp_rx_bytes + p.stats.udp_tx_bytes)})


@dataclass
class _Peer:
    name: str
    path: str = "本机"
    rows: list = field(default_factory=list)
    updated: float = field(default_factory=monotonic)
    connection: object = None


class _Host:
    def __init__(self, client, endpoint):
        self.client = client
        self.ep = endpoint
        self.me = str(endpoint.id())
        self.members = {self.me: _Peer(client.name)}
        self.pending = {}
        self.locked = False
        self.invite = None
        self.expires = 0
        self.tasks = set()
        self.conflicts = set()
        self.owners = {}

    def _issue(self):
        self.invite = Invite.new(self.ep, self.client.lan)
        self.expires = monotonic() + INVITE_TTL

    def _commands(self):
        while True:
            try:
                action, value = self.client._commands.get_nowait()
            except Empty:
                break
            if action == "lock":
                self.locked = bool(value)
                if self.locked:
                    self.invite = None
                    for _, future in self.pending.values():
                        if not future.done():
                            future.set_result(False)
            elif action == "invite" and not self.locked:
                if self.client.lan or self.ep.addr().relay_url():
                    self._issue()
            elif action in ("approve", "deny") and value in self.pending:
                future = self.pending[value][1]
                if not future.done():
                    future.set_result(action == "approve" and not self.locked)
            elif action == "kick" and value != self.me:
                self.members.pop(value, None)

    def _board(self):
        now = monotonic()
        local = self.members[self.me]
        local.rows, local.updated = self.client._published
        if now - local.updated >= SNAPSHOT_TTL:
            local.rows = []
        if not local.rows:
            local.updated = now
        table = []
        eligible = {
            (row["pilot"].casefold(), uid)
            for uid, peer in self.members.items()
            if now - peer.updated < SNAPSHOT_TTL
            for row in peer.rows
        }
        self.owners = {key: uid for key, uid in self.owners.items() if (key, uid) in eligible}
        self.conflicts.clear()
        for uid, peer in list(self.members.items()):
            age = now - peer.updated
            if uid != self.me and age > REJOIN_TTL and peer.connection is None:
                del self.members[uid]
                continue
            rows = []
            for row in peer.rows:
                key = row["pilot"].casefold()
                if age < SNAPSHOT_TTL and self.owners.setdefault(key, uid) != uid:
                    self.conflicts.add(uid)
                else:
                    rows.append(row)
            table.append(
                dict(
                    id=uid,
                    name=peer.name,
                    age=round(age, 3),
                    route=peer.path,
                    rows=rows,
                )
            )
        return table

    async def run(self):
        if not self.client.lan:
            self.client._update(status="正在连接公网中继，准备自动穿透")
            try:
                await asyncio.wait_for(self.ep.online(), 20)
            except TimeoutError:
                return "公网中继不可达，请检查网络、防火墙或改用局域网"
        self._issue()
        accept = asyncio.create_task(self._accept())
        try:
            while not self.client._stop.is_set():
                if accept.done():
                    accept.result()
                    return "已停止接收连接"
                self._commands()
                status = "局域网房间" if self.client.lan else "公网房间 · 自动穿透"
                if self.invite and monotonic() >= self.expires:
                    self.invite = None
                if not self.client.lan and not self.ep.addr().relay_url():
                    status = "中继重连中，已有直连仍可用"
                    self.invite = None
                self.client._update(
                    ready=True,
                    status=status,
                    members=self._board(),
                    invite=self.invite.encode() if self.invite else "",
                    locked=self.locked,
                    pending=[dict(id=uid, name=p[0]) for uid, p in self.pending.items()],
                    conflict=CONFLICT if self.conflicts else "",
                )
                await asyncio.sleep(0.1)
        finally:
            accept.cancel()
            await asyncio.gather(accept, return_exceptions=True)
            if self.tasks:
                _, pending = await asyncio.wait(self.tasks, timeout=0.9)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
        return "已关闭房间"

    async def _accept(self):
        while incoming := await self.ep.accept_next():
            if len(self.tasks) >= MAX_MEMBERS + 4:
                await incoming.refuse()
                continue
            task = asyncio.create_task(self._incoming(incoming))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _incoming(self, incoming):
        import iroh

        conn = None
        try:
            async with asyncio.timeout(8):
                accepting = await incoming.accept()
                conn = await accepting.connect()
                channel = Channel(await conn.accept_bi())
                hello = await channel.read(512)
            uid = str(conn.remote_id())
            name = nickname(hello["name"])
            denial = await self._admit(uid, name, hello["token"], conn)
            if denial:
                await channel.end(denial)
                return
            peer = self.members[uid]
            if peer.connection:
                peer.connection.close(0, b"rejoined")
            peer.connection = conn
            peer.rows = []
            await channel.send({"accepted": True})
            await self._exchange(uid, peer, conn, channel)
        except (iroh.IrohError, TimeoutError, OSError, ValueError, TypeError, KeyError, RecursionError):
            # A failed or malformed stream can only affect this remote endpoint.
            pass
        finally:
            if conn:
                uid = str(conn.remote_id())
                peer = self.members.get(uid)
                if peer and peer.connection is conn:
                    peer.connection = None
                    peer.path = "离线"
                    peer.rows = []
                conn.close(0, b"done")

    async def _admit(self, uid, name, token, conn):
        if uid == self.me or uid in self.pending:
            return "deny"
        if uid in self.members:
            # Rejoin only via the same QUIC-authenticated ephemeral endpoint.
            return None if self.members[uid].name == name else "deny"
        if self.locked or not self.invite or monotonic() >= self.expires:
            return "invite"
        if not secrets.compare_digest(self.invite.token, token):
            return "invite"
        if len(self.members) + len(self.pending) >= MAX_MEMBERS:
            return "full"
        self.invite = None
        decision = asyncio.get_running_loop().create_future()
        self.pending[uid] = (name, decision)
        disconnected = asyncio.create_task(conn.closed())
        try:
            done, _ = await asyncio.wait(
                [decision, disconnected], timeout=90, return_when=asyncio.FIRST_COMPLETED
            )
            if disconnected in done or decision not in done or not decision.result() or self.locked:
                return "deny"
        finally:
            del self.pending[uid]
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
        if conn.close_reason() or self.locked:
            return "deny"
        self.members[uid] = _Peer(name)
        return None

    async def _exchange(self, uid, peer, conn, channel):
        seq = 0
        while peer.connection is conn:
            data = await channel.read()
            if peer.connection is not conn:
                return
            if self.client._stop.is_set() or self.members.get(uid) is not peer:
                await channel.end("close" if self.client._stop.is_set() else "kick")
                return
            if data == {"end": "leave"}:
                del self.members[uid]
                return
            seq += 1
            if type(data["seq"]) is not int or data["seq"] != seq:
                raise ValueError
            peer.rows = validate_rows(data["rows"])
            peer.updated = monotonic()
            peer.path = route(conn)
            await channel.send(
                dict(
                    seq=seq,
                    members=self._board(),
                    locked=self.locked,
                    conflict=uid in self.conflicts,
                ),
                MAX_DOWNLOAD,
            )
            # Even an over-eager participant cannot solicit unbounded full rosters.
            await asyncio.sleep(0.18)
