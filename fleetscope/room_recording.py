"""Seekable local log of the shared room board. No transport identities or invitations.

Independent zlib blocks hold either a board frame or newly shared combat lines.
The high bits of the v2 length field distinguish logs and gap markers. A zero
ends a clean recording. Scan offsets without inflating long fights on open.
"""

from __future__ import annotations

import json
import struct
import time
import zlib
from bisect import bisect_right
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .engine import Session
from .events import Header
from .replay import Replay
from .room_lines import validate_line
from .room_metrics import validate_pilot, validate_rows
from .room_wire import MAX_MEMBERS, check_link, nickname

_LEGACY = b"FSROOM\x01\n"
_MAGIC = b"FSROOM\x02\n"
_HEADER = struct.Struct(">8sQ")
_FRAME = struct.Struct(">II")
_MAX_MS = 86_400_000
_MAX_FRAMES = 200_000
_MAX_BODY = 1024 * 1024
_LOG = 1 << 31
_GAP = 1 << 30
_MAX_LOG_LINES = 500_000
_MAX_LOG_BYTES = 192 * 1024 * 1024


@dataclass
class CombatReview:
    replay: Replay | None
    lines: list[tuple[int, str, str]]


def _require(condition):
    if not condition:
        raise ValueError("房间日志格式不正确或数据已损坏")


def _valid_id(uid):
    return type(uid) is str and 1 <= len(uid) <= 8 and uid.isascii() and uid.isdecimal()


def _inflate(file, offset, length):
    file.seek(offset)
    packed = file.read(length)
    try:
        stream = zlib.decompressobj()
        body = stream.decompress(packed, _MAX_BODY + 1)
        _require(len(body) <= _MAX_BODY and stream.eof and not stream.unused_data)
        return json.loads(body.decode("utf-8")), len(body)
    except (zlib.error, ValueError, RecursionError, TypeError, OverflowError) as error:
        raise ValueError("无法读取房间日志，数据损坏或版本不兼容") from error


def _validate(members):
    _require(type(members) is list and len(members) <= MAX_MEMBERS)
    seen = set()
    for m in members:
        _require(type(m) is dict and m.keys() == {"id", "name", "route", "age", "rows", "ages"})
        uid = m["id"]
        _require(_valid_id(uid) and uid not in seen)
        seen.add(uid)
        _require(nickname(m["name"]) == m["name"])
        check_link(m["age"], m["route"])
        rows = validate_rows(m["rows"])
        ages = m["ages"]
        _require(type(ages) is list and len(ages) == len(rows))
        _require(all(type(n) in (float, int) and m["age"] <= n <= 86400 for n in ages))


class RoomRecorder(AbstractContextManager):
    """Called once per UI refresh, including while minimized or reconnecting."""

    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.started = int(time.time())
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(self.started))
        self.path = directory / f"FleetScope-{stamp}-{uuid4().hex[:8]}.fsroom"
        self._ids = {}
        self._origin = time.monotonic()
        self._count = 0
        self.log_count = self.log_gaps = self._log_bytes = 0
        self.log_full = False
        self._file = self.path.open("xb")
        try:
            self._file.write(_HEADER.pack(_MAGIC, self.started))
        except OSError:
            self._file.close()
            raise

    @property
    def elapsed_ms(self):
        return int((time.monotonic() - self._origin) * 1000)

    def append(self, members, row_ages):
        ms = self.elapsed_ms if self._count else 0
        if ms > _MAX_MS or self._count >= _MAX_FRAMES:
            raise ValueError("单份录制已达上限，请重新开始录制")
        # Do not serialize the client state, the approval queue or the endpoint IDs.
        frame = []
        for m in members:
            uid = m["id"]
            frame.append(
                {
                    "id": self._ids.setdefault(uid, str(len(self._ids) + 1)),
                    "name": m["name"],
                    "route": m["route"],
                    "age": m["age"],
                    "rows": m["rows"],
                    "ages": [row_ages[uid, row["pilot"]] for row in m["rows"]],
                }
            )
        _validate(frame)
        body = json.dumps(frame, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        _require(len(body) <= _MAX_BODY)
        data = zlib.compress(body, 1)
        _require(len(data) <= _MAX_BODY)
        self._file.write(_FRAME.pack(ms, len(data)) + data)
        self._file.flush()
        self._count += 1

    def append_logs(self, entries: list[tuple[str, str, str]], gaps: int = 0):
        """Log consumable events once, independently of UI frame rate or later withdrawals."""
        if self.log_full or not (entries or gaps):
            return
        ms = min(_MAX_MS, self.elapsed_ms)
        _require(self._count and type(gaps) is int and 0 <= gaps)
        if gaps:
            # A cumulative gap report must never overflow the block's flag bits.
            gaps = min(gaps, _GAP - 1)
            self._file.write(_FRAME.pack(ms, _GAP | gaps))
            self.log_gaps += gaps
        # Limit block size, including escaped UTF-8 and names. Never serialize endpoint keys.
        chunk = []
        size = 2
        for uid, pilot, line in entries:
            validate_pilot(pilot)
            validate_line(line)
            local = self._ids.setdefault(uid, str(len(self._ids) + 1))
            encoded = json.dumps([local, pilot, line], ensure_ascii=False, separators=(",", ":")).encode()
            if size + len(encoded) + 1 > _MAX_BODY or len(chunk) >= 1024:
                self._write_logs(ms, chunk)
                chunk, size = [], 2
            if (
                self.log_count + len(chunk) >= _MAX_LOG_LINES
                or self._log_bytes + size + len(encoded) + 1 > _MAX_LOG_BYTES
            ):
                self.log_full = True
                self.log_gaps += 1
                self._file.write(_FRAME.pack(ms, _GAP | 1))
                break
            chunk.append(encoded)
            size += len(encoded) + 1
        if chunk:
            self._write_logs(ms, chunk)
        self._file.flush()

    def _write_logs(self, ms, chunk):
        body = b"[" + b",".join(chunk) + b"]"
        data = zlib.compress(body, 1)
        _require(len(data) <= _MAX_BODY)
        self._file.write(_FRAME.pack(ms, _LOG | len(data)) + data)
        self.log_count += len(chunk)
        self._log_bytes += len(body)

    def close(self, *, complete=True):
        if not self._file.closed:
            with self._file:
                if complete:
                    self._file.write(_FRAME.pack(min(_MAX_MS, self.elapsed_ms), 0))

    def __exit__(self, typ, exc, tb):
        self.close(complete=typ is None)


class RoomRecording(AbstractContextManager):
    def __init__(self, path: Path):
        self.path = path
        self._times = []
        self._offsets = []
        self._log_offsets = []
        self.log_gaps = 0
        self._cached = None
        self.recovered = True
        self._file = path.open("rb")
        try:
            self._index()
            self.frame_at(0)
        except Exception:
            self.close()
            raise

    def _index(self):
        size = self._file.seek(0, 2)
        self._file.seek(0)
        header = self._file.read(_HEADER.size)
        _require(len(header) == _HEADER.size)
        magic, self.started = _HEADER.unpack(header)
        _require(magic in (_LEGACY, _MAGIC) and 0 <= self.started < 2**32)
        last = 0
        blocks = 0
        while len(block := self._file.read(_FRAME.size)) == _FRAME.size:
            ms, length = _FRAME.unpack(block)
            blocks += 1
            _require(last <= ms <= _MAX_MS and blocks <= 4 * _MAX_FRAMES)
            is_log = bool(length & _LOG)
            if length & (_GAP | _LOG):
                _require(magic == _MAGIC and self._times)
                if length & _GAP:
                    _require(not is_log and length > _GAP)
                    self.log_gaps += length - _GAP
                    last = ms
                    continue
                length -= _LOG
                _require(length > 0)
            _require(length <= _MAX_BODY)
            offset = self._file.tell()
            if not length:
                _require(offset == size)
                self.recovered = False
                last = ms
                break
            if offset + length > size:
                break
            if is_log:
                _require(len(self._log_offsets) < _MAX_LOG_LINES)
                self._log_offsets.append((offset, length))
            else:
                _require(len(self._times) < _MAX_FRAMES)
                self._times.append(ms)
                self._offsets.append((offset, length))
            last = ms
            self._file.seek(length, 1)
        _require(self._times and self._times[0] == 0)
        self.duration_ms = last

    @property
    def has_logs(self):
        return bool(self._log_offsets)

    def load_combat(self, cancel=lambda: False) -> CombatReview:
        """Reparse the original lines just like local files. Never write remote names to settings."""
        events = []
        sources = {}
        size = 0
        with self.path.open("rb") as file:
            for offset, length in self._log_offsets:
                if cancel():
                    raise ValueError("已取消")
                batch, nbytes = _inflate(file, offset, length)
                size += nbytes
                _require(type(batch) is list and 1 <= len(batch) <= 1024)
                _require(len(events) + len(batch) <= _MAX_LOG_LINES and size <= _MAX_LOG_BYTES)
                for entry in batch:
                    _require(type(entry) is list and len(entry) == 3)
                    uid, pilot, line = entry
                    _require(_valid_id(uid))
                    validate_pilot(pilot)
                    record = validate_line(line)
                    sources.setdefault(pilot.casefold(), set()).add(uid)
                    events.append((record, uid, pilot, line))
        # Stable time sort preserves distinct, even identical, hits in the same game second.
        events.sort(key=lambda item: item[0].at)
        if events and events[-1][0].at - events[0][0].at > 48 * 3600:
            raise ValueError("战斗日志跨度异常，请核对各端游戏日志的 UTC 日期。")
        sessions = {}
        reserved = set(sources)
        lines = []
        for i, (record, uid, pilot, line) in enumerate(events):
            if i % 1024 == 0 and cancel():
                raise ValueError("已取消")
            key = (uid, pilot.casefold())
            if key not in sessions:
                _require(len(sessions) < 4096)
                name = pilot
                if len(sources[key[1]]) > 1:
                    name = f"{pilot} · 成员 {uid}"
                    while name.casefold() in reserved:
                        name += "·"
                    reserved.add(name.casefold())
                sessions[key] = Session(Header(name, record.at), self.path)
            session = sessions[key]
            session.append(record)
            lines.append((record.at, session.pilot, line))
        replay = Replay(list(sessions.values())) if any(s.events for s in sessions.values()) else None
        return CombatReview(replay, lines)

    def frame_at(self, ms: int) -> list[dict]:
        """Return a read-only frame. Pausing and seeking never consult the PC clock."""
        ms = min(self.duration_ms, max(0, ms))
        index = bisect_right(self._times, ms) - 1
        if ms - self._times[index] > 2000:
            # The recording PC may have slept or stalled. Never invent updates.
            return []
        if index == self._cached:
            return self._members
        members, _ = _inflate(self._file, *self._offsets[index])
        try:
            _validate(members)
        except (ValueError, TypeError, OverflowError) as error:
            raise ValueError("无法读取房间日志，数据损坏或版本不兼容") from error
        for m in members:
            for row, age in zip(m["rows"], m.pop("ages"), strict=True):
                row["age"] = age
        self._cached, self._members = index, members
        return members

    def close(self):
        self._file.close()

    def __exit__(self, typ, exc, tb):
        self.close()
