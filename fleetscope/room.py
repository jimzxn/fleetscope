"""Private, opt-in fleet rooms. One asyncio worker owns each ephemeral iroh endpoint."""

from __future__ import annotations

import asyncio
import secrets
import threading
from collections import deque
from copy import deepcopy
from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from time import monotonic

from .room_lines import chinese_cap_warning, validate_line
from .room_metrics import MAX_PILOTS, validate_rows
from .room_wire import (
    ALPN,
    LOG_DOWN,
    LOG_LIMIT,
    LOG_UP,
    LOG_VERSION,
    MAX_DOWNLOAD,
    MAX_MEMBERS,
    MAX_UPLOAD,
    RAW_DOWNLOAD,
    RAW_UPLOAD,
    Channel,
    Invite,
    LogCursor,
    LogQueue,
    check_members,
    nickname,
    route,
)

INVITE_TTL = 600
REJOIN_TTL = 45
SNAPSHOT_TTL = 10
ROOM_CLOSED = "fleetscope-room-closed"
CONFLICT = "同一角色已有其他成员共享，重复项已排除"
ENDINGS = {
    "invite": "邀请已失效、已使用或房间已锁定，请向房主索取新邀请",
    "deny": "申请未获批准或已超时",
    "kick": "房主已移除你",
    "full": "房间已满，请稍后再试",
    "close": "房主已关闭房间",
}


def source_rank(row, age):
    """Prefer usable samples over heartbeats, without comparing remote clocks."""
    return age >= SNAPSHOT_TTL, bool(row["reason"]), age >= 3


def _real(rows):
    # A newly written combat line can precede the next metrics refresh.
    return {r["pilot"] for r in rows if not r.get("sample") and r["reason"] != "日志异常"}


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
        self._log_pilots = set()
        self._host_zh_cap = self.ticket is None
        self._out = LogQueue()
        self._gap_ack = 0
        self._received = deque(maxlen=LOG_LIMIT)
        self._gaps = 0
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
            log_supported=False,
            log_pilots=[],
            log_down_pending=0,
        )
        self._updated = monotonic()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name="FleetScopeRoom", daemon=False)

    def start(self):
        self._update(active=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def wait_stopped(self, timeout=1.0) -> bool:
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def state(self):
        with self._lock:
            state = self._state.copy()
            state["log_pending"] = len(self._out.items)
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
        rows = deepcopy(validate_rows(rows))
        with self._lock:
            if self._out.items:
                self._out.retain(_real(rows))
            self._published = (rows, monotonic())

    def set_log_pilots(self, pilots: set[str]):
        with self._lock:
            if len(pilots) > MAX_PILOTS:
                raise ValueError
            self._log_pilots = set(pilots) if self._state["log_supported"] else set()
            self._out.retain(self._log_pilots)

    def send_logs(self, entries: list[tuple[str, str]]):
        if not entries:
            return
        with self._lock:
            if self._stop.is_set() or not self._state["ready"] or not self._state["log_supported"]:
                return
            allowed = self._log_pilots & _real(self._published[0])
            audience = frozenset(m["id"] for m in self._state["members"] if m["route"] != "离线")
            for pilot, line in entries:
                if pilot not in allowed:
                    continue
                try:
                    validate_line(line)
                except ValueError:
                    self._out.gaps += 1
                    continue
                if not self._host_zh_cap and chinese_cap_warning(line):
                    self._out.gaps += 1
                    continue
                self._out.append((pilot, line), audience)

    def mark_log_gap(self):
        with self._lock:
            if self._log_pilots:
                self._out.gaps += 1

    def _receive(self, entries, gaps):
        with self._lock:
            self._gaps += gaps + max(0, len(self._received) + len(entries) - LOG_LIMIT)
            self._received.extend(entries)

    def drain_logs(self) -> tuple[list[tuple[str, str, str]], int]:
        with self._lock:
            entries, gaps = list(self._received), self._gaps
            self._received.clear()
            self._gaps = 0
        return entries, gaps

    def _upload(self, ack):
        with self._lock:
            rows, at = self._published
            if monotonic() - at >= SNAPSHOT_TTL:
                rows = []
                self._out.retain(set())
            pilots = self._log_pilots & _real(rows)
            return rows, at, self._out.packet(pilots, ack, LOG_UP)

    def _confirm(self, ack, gaps):
        with self._lock:
            self._out.confirm(ack)
            self._gap_ack = gaps

    def _pending(self):
        with self._lock:
            return bool(self._out.items) or self._gap_ack < self._out.gaps

    def command(self, action, value=None):
        self._commands.put((action, value))

    def _run(self):
        try:
            status = asyncio.run(self._serve())
        except TimeoutError:
            status = "已离开房间" if self._stop.is_set() else "联机超时，请检查网络后重试"
        except (ImportError, OSError):
            status = "网络组件加载失败，请完整解压程序包并检查防火墙"
        except ValueError as exc:
            status = "房间数据不兼容，请核对版本"
            if str(exc).startswith(("没有可用", "邀请码", "尚未连通", "中继地址")):
                status = str(exc)
        except Exception as exc:
            status = f"联机失败（{type(exc).__name__}），请检查网络并重试"
        finally:
            self._published = ([], monotonic())
            self.ticket = None
            with self._lock:
                self._gaps += len(self._out.items) + self._out.gaps - self._gap_ack
                self._out = LogQueue()
                self._log_pilots.clear()
        self._update(
            status=status,
            active=False,
            ready=False,
            members=[],
            pending=[],
            invite="",
            me="",
            conflict="",
            log_supported=False,
            log_pilots=[],
            log_down_pending=0,
        )

    async def _until_stopped(self, task):
        while not task.done() and not self._stop.is_set():
            await asyncio.wait((task,), timeout=0.06)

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
        binding = asyncio.create_task(iroh.Endpoint.bind(options))
        try:
            await asyncio.wait_for(self._until_stopped(binding), 8)
        finally:
            if not binding.done():
                binding.cancel()
                await asyncio.gather(binding, return_exceptions=True)
        if binding.cancelled():
            return "已离开房间"
        endpoint = binding.result()
        try:
            if self._stop.is_set():
                return "已离开房间"
            self._update(me=str(endpoint.id()))
            if self.ticket:
                task = asyncio.create_task(self._join(endpoint))
            else:
                task = asyncio.create_task(_Host(self, endpoint).run())
            await self._until_stopped(task)
            if task.done():
                return task.result()
            if not self._state["ready"]:
                # No roster exchange to finish while connecting or awaiting approval.
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                return "已离开房间"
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
        cursor = LogCursor()
        while not self._stop.is_set():
            self._update(status="正在连接房主 · 局域网" if self.lan else "正在连接房主 · 自动穿透")
            conn = None
            try:
                conn = await asyncio.wait_for(endpoint.connect(address, ALPN), 14)
                if str(conn.remote_id()) != self.ticket.host:
                    return "房主身份不符，已断开"
                self._traffic(conn)
                channel = Channel(await conn.open_bi())
                await channel.send(
                    {"token": self.ticket.token, "name": self.name, "log_v": LOG_VERSION, "zh_cap": True}
                )
                self._update(status="已连接，等待房主批准")
                decision = await channel.read(512, 100)
                if decision.get("accepted") is not True:
                    return ENDINGS.get(decision.get("end"), "房主未批准")
                raw = type(decision.get("log_v")) is int and decision["log_v"] == LOG_VERSION
                self._host_zh_cap = decision.get("zh_cap") is True
                uid = 0
                closing = more = False
                while not self._stop.is_set() or (raw and (not closing or more or self._pending())):
                    # A final poll catches lines queued by peers since our last refresh.
                    closing = self._stop.is_set()
                    uid += 1
                    rows, _, upload = self._upload(cursor.last)
                    request = dict(seq=uid, rows=rows)
                    if raw:
                        request["logs"] = upload
                    await channel.send(request, RAW_UPLOAD if raw else MAX_UPLOAD)
                    packet = await channel.read(RAW_DOWNLOAD if raw else MAX_DOWNLOAD)
                    if "end" not in packet:
                        if (
                            packet.get("seq") != uid
                            or type(packet.get("locked")) is not bool
                            or (raw and "logs" not in packet)
                        ):
                            raise ValueError
                        members = check_members(packet["members"], self.ticket.host, me)
                    pilots = set()
                    if raw and "logs" in packet:
                        reply = packet["logs"]
                        pilots, _, entries, gaps = cursor.receive(reply, upload=False)
                        self._confirm(reply["ack"], upload["gaps"])
                        self._receive(entries, gaps)
                    if "end" in packet:
                        return ENDINGS.get(packet["end"], "房间已关闭")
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
                        log_supported=raw,
                        log_pilots=sorted(pilots),
                    )
                    deadline = monotonic() + REJOIN_TTL
                    more = raw and packet["logs"]["more"]
                    if not self._stop.is_set():
                        await asyncio.sleep(0.18 if more or self._pending() else 0.5)
                await channel.end("leave")
                break
            except (iroh.IrohError, TimeoutError, OSError):
                if self._state["log_supported"] and (self._log_pilots or self._state["log_pilots"]):
                    self._receive([], 1)
                # A slow peer may have missed the final request/reply exchange.
                # Recognize only the host's explicit QUIC close marker.
                if conn and ROOM_CLOSED in (conn.close_reason() or ""):
                    return ENDINGS["close"]
                if self.local or monotonic() >= deadline:
                    return "与房主失去连接，请检查网络并索取新邀请"
                self._update(
                    ready=False, status="连接中断，正在重连", members=[], log_supported=False, log_pilots=[]
                )
                self.set_log_pilots(set())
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
    raw: bool = False
    zh_cap: bool = False
    pilots: set = field(default_factory=set)
    cursor: LogCursor = field(default_factory=LogCursor)
    delivery: LogQueue = field(default_factory=LogQueue)


class _Host:
    def __init__(self, client, endpoint):
        self.client = client
        self.ep = endpoint
        self.me = str(endpoint.id())
        self.members = {self.me: _Peer(client.name, raw=True)}
        self.pending = {}
        self.locked = False
        self.invite = None
        self.expires = 0
        self.tasks = set()
        self.conflicts = set()
        self.owners = {}
        self.samples = {}
        self.closing = None
        self.uploaded = asyncio.Event()

    def _begin_close(self):
        if self.closing is not None:
            return
        # Wait for one final upload from every connected, log-capable client.
        # A spectator may poll before the last batch from another player arrives.
        self.close_by = monotonic() + 0.76
        self.closing = {uid for uid, peer in self.members.items() if peer.raw and peer.connection}
        while self.client._pending():
            self._board()

    def _finish_upload(self, uid):
        if self.closing is not None:
            self.closing.discard(uid)
            if not self.closing:
                self.uploaded.set()

    async def _wait_uploads(self, uid):
        self._finish_upload(uid)
        if self.closing:
            try:
                await asyncio.wait_for(self.uploaded.wait(), max(0, self.close_by - monotonic()))
            except TimeoutError:
                pass

    def _report_incomplete(self):
        if self.closing:
            self.client._receive([], 1)
            for peer in self.members.values():
                if peer.raw and peer.connection:
                    peer.delivery.gaps += 1
            self.closing.clear()
            self.uploaded.set()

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

    def _select_sources(self, now):
        # A heartbeat can repeat one frozen character while others still update.
        # Track changes per character, retaining only the current roster.
        samples, best = {}, {}
        for uid, peer in self.members.items():
            for row in peer.rows:
                key = row["pilot"].casefold()
                sample = uid, key, row["at"]
                changed = samples[sample] = self.samples.get(sample, peer.updated)
                rank = source_rank(row, now - changed), self.owners.get(key) != uid
                if key not in best or rank < best[key][0]:
                    best[key] = (rank, uid)
        self.samples = samples
        self.owners = {key: uid for key, (_, uid) in best.items()}

    def _eligible(self, uid, peer):
        now = monotonic()
        allowed = peer.pilots & _real(peer.rows)
        return {
            row["pilot"]
            for row in peer.rows
            if row["pilot"] in allowed
            and self.owners.get(row["pilot"].casefold()) == uid
            and now - self.samples[uid, row["pilot"].casefold(), row["at"]] < SNAPSHOT_TTL
        }

    def _sharers(self):
        return sorted(name for uid, peer in self.members.items() for name in self._eligible(uid, peer))

    def _relay(self, uid, peer, upload):
        peer.delivery.confirm(upload["ack"])
        peer.pilots, audience, entries, gaps = peer.cursor.receive(upload, upload=True)
        if not entries and not gaps:
            return
        allowed = self._eligible(uid, peer)
        accepted = [(uid, pilot, line) for pilot, line in entries if pilot in allowed]
        gaps += len(entries) - len(accepted)
        self.client._receive(accepted, gaps)
        for key, recipient in self.members.items():
            if not recipient.raw or not recipient.connection:
                continue
            recipient.delivery.gaps += gaps
            if key in audience or key == uid:
                for entry in accepted:
                    if not recipient.zh_cap and chinese_cap_warning(entry[-1]):
                        recipient.delivery.gaps += 1
                    else:
                        recipient.delivery.append(entry)

    def _board(self):
        local = self.members[self.me]
        local.rows, local.updated, upload = self.client._upload(0)
        now = monotonic()
        if not local.rows:
            local.updated = now
        table = []
        self._select_sources(now)
        self._relay(self.me, local, upload)
        self.client._confirm(local.cursor.last, upload["gaps"])
        self.conflicts.clear()
        for uid, peer in list(self.members.items()):
            age = now - peer.updated
            if uid != self.me and age > REJOIN_TTL and peer.connection is None:
                del self.members[uid]
                continue
            rows = []
            latest = None
            for row in peer.rows:
                key = row["pilot"].casefold()
                if self.owners[key] != uid:
                    self.conflicts.add(uid)
                else:
                    rows.append(row)
                    changed = self.samples[uid, key, row["at"]]
                    latest = changed if latest is None else max(latest, changed)
            if latest is not None:
                age = min(now - latest, 86400)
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
                    log_supported=True,
                    log_pilots=self._sharers(),
                    log_down_pending=sum(
                        len(peer.delivery.items) for peer in self.members.values() if peer.raw
                    ),
                    invite=self.invite.encode() if self.invite else "",
                    locked=self.locked,
                    conflict=CONFLICT if self.conflicts else "",
                )
                await asyncio.sleep(0.1)
        finally:
            accept.cancel()
            self._begin_close()
            for _, decision in self.pending.values():
                if not decision.done():
                    decision.set_result(False)
            await asyncio.gather(accept, return_exceptions=True)
            if self.tasks:
                _, pending = await asyncio.wait(self.tasks, timeout=0.9)
                self._report_incomplete()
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
            peer.raw = type(hello.get("log_v")) is int and hello["log_v"] == LOG_VERSION
            peer.zh_cap = peer.raw and hello.get("zh_cap") is True
            reply = {"accepted": True}
            if peer.raw:
                reply["log_v"] = LOG_VERSION
                if peer.zh_cap:
                    reply["zh_cap"] = True
            await channel.send(reply)
            await self._exchange(uid, peer, conn, channel)
        except (iroh.IrohError, TimeoutError, OSError, ValueError, TypeError, KeyError, RecursionError):
            # A failed or malformed stream can only affect this remote endpoint.
            pass
        finally:
            if conn:
                uid = str(conn.remote_id())
                peer = self.members.get(uid)
                if peer and peer.connection is conn:
                    if peer.pilots and not self.client._stop.is_set():
                        self.client._receive([], 1)
                        for other in self.members.values():
                            if other.raw and other.connection and other is not peer:
                                other.delivery.gaps += 1
                    peer.connection = None
                    peer.path = "离线"
                    peer.rows = []
                    peer.pilots.clear()
                conn.close(0, ROOM_CLOSED.encode() if self.client._stop.is_set() else b"done")

    def _pending_view(self):
        return [dict(id=uid, name=p[0]) for uid, p in self.pending.items()]

    async def _admit(self, uid, name, token, conn):
        if self.client._stop.is_set():
            return "close"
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
        self.client._update(invite="", pending=self._pending_view())
        disconnected = asyncio.create_task(conn.closed())
        try:
            done, _ = await asyncio.wait(
                [decision, disconnected], timeout=90, return_when=asyncio.FIRST_COMPLETED
            )
            if self.client._stop.is_set():
                return "close"
            if disconnected in done or decision not in done or not decision.result() or self.locked:
                return "deny"
        finally:
            del self.pending[uid]
            self.client._update(pending=self._pending_view())
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)
        if conn.close_reason() or self.locked:
            return "deny"
        self.members[uid] = _Peer(name)
        return None

    async def _exchange(self, uid, peer, conn, channel):
        seq = 0
        while peer.connection is conn:
            data = await channel.read(RAW_UPLOAD if peer.raw else MAX_UPLOAD)
            if peer.connection is not conn:
                return
            if self.members.get(uid) is not peer:
                await channel.end("kick")
                return
            if data == {"end": "leave"}:
                self._finish_upload(uid)
                del self.members[uid]
                return
            seq += 1
            if type(data["seq"]) is not int or data["seq"] != seq:
                raise ValueError
            peer.rows = validate_rows(data["rows"])
            peer.updated = monotonic()
            peer.path = route(conn)
            reply = dict(seq=seq, members=self._board(), locked=self.locked, conflict=uid in self.conflicts)
            if peer.raw:
                self._relay(uid, peer, data["logs"])
            closing = self.client._stop.is_set()
            if closing and peer.raw:
                self._begin_close()
                if not data["logs"]["more"]:
                    await self._wait_uploads(uid)
                if monotonic() >= self.close_by:
                    self._report_incomplete()
            if peer.raw:
                reply["logs"] = peer.delivery.packet(self._sharers(), peer.cursor.last, LOG_DOWN)
            if closing:
                if peer.raw and (data["logs"]["more"] or reply["logs"]["more"]):
                    if monotonic() < self.close_by:
                        await channel.send(reply, RAW_DOWNLOAD)
                        continue
                    reply["logs"]["gaps"] += 1
                await channel.end("close", reply.get("logs"))
                return
            await channel.send(reply, RAW_DOWNLOAD if peer.raw else MAX_DOWNLOAD)
            # Even an over-eager participant cannot solicit unbounded full rosters.
            await asyncio.sleep(0.18)
