"""Read-only, incremental game log reader. No game state or Qt dependency."""

from __future__ import annotations

import os
import re
import time
import weakref
from contextlib import suppress
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from .events import Header, Record, parse_header, parse_record

RECENT_SECONDS = 3600
BLOCK = 2 * 1024 * 1024
HEADER_SIZE = 4096
MAX_LINE = 128 * 1024
POLL_MS = 50
IDLE_POLL_MS = 150
GENERATIONS = count(1)
GAME_FILE = re.compile(r"^\d{8}_\d{6}_(\d+)\.txt$", re.I)

if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _open = _kernel.CreateFileW
    _open.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _open.restype = wintypes.HANDLE
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]


def open_log(path: Path):
    """Read-only and non-exclusive, even during rename or rotation on Windows."""
    if os.name != "nt":
        return path.open("rb")
    # GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, OPEN_EXISTING.
    handle = _open(str(path), 0x80000000, 7, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _kernel.CloseHandle(handle)
        raise
    return os.fdopen(fd, "rb")


def standard_logs() -> tuple[Path, Path]:
    documents = Path.home() / "Documents"
    if os.name == "nt":
        # Documents can be redirected to OneDrive or another disk.
        import ctypes

        buf = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            documents = Path(buf.value)
    folder = Path("EVE", "logs", "Gamelogs")
    return documents / folder, Path.home() / "Documents" / folder


def default_logs() -> Path:
    candidates = standard_logs()
    return next((p for p in candidates if p.is_dir()), candidates[0])


@dataclass(slots=True)
class Change:
    path: Path
    header: Header
    generation: int
    records: list[Record] = field(default_factory=list)
    error: str = ""
    live: bool = False
    gap: bool = False
    partial: bool = False
    discarded: int = 0
    observed: float | None = None  # original detection time if paired on a later poll


@dataclass(slots=True)
class Batch:
    changes: list[Change] = field(default_factory=list)
    error: str = ""
    files: int = 0
    failures: int = 0
    pending: int = 0
    sampled: float = 0
    elapsed: float = 0
    aligned_pairs: int = 0
    aligned_timeouts: int = 0
    # Original file order, independent of the PairBuffer's coalesced changes.
    # Entries are created only for open subscriptions, never stored in a Session.
    shared_lines: list[tuple[str, object, bytes | None]] = field(default_factory=list, repr=False)


@dataclass(slots=True, weakref_slot=True)
class LineSubscription:
    generation: int
    offset: int
    token: object = field(default_factory=object)


# Generations identify live cursors across watcher restarts and independent windows.
# Neither a dormant cursor nor a cancelled subscription is kept alive here.
_ACTIVE: weakref.WeakValueDictionary[int, Cursor] = weakref.WeakValueDictionary()


def _identity(stat):
    return stat.st_dev, stat.st_ino, getattr(stat, "st_birthtime_ns", 0)


def subscribe_lines(path: Path, header: Header, generation: int) -> LineSubscription | None:
    """Authorize only *future* bytes, including when the worker is behind the writer."""
    cursor = _ACTIVE.get(generation)
    if not cursor or cursor.path != path or cursor.header != header or cursor.stalled:
        return None
    try:
        with open_log(path) as f:
            st = os.fstat(f.fileno())
            offset, prefix, tail = cursor.offset, cursor.prefix, cursor.tail
            if _identity(st) != cursor.identity or st.st_size < offset:
                return None
            head = f.read(HEADER_SIZE)
            if not head.startswith(prefix) or parse_header(head) != header:
                return None
            f.seek(offset - len(tail))
            if f.read(len(tail)) != tail:
                return None
            # Re-check EOF after validation. A pending half-line started before consent.
            start = os.fstat(f.fileno()).st_size
            if start < st.st_size or generation != cursor.generation or cursor.stalled:
                return None
    except (OSError, ValueError):
        return None
    subscription = LineSubscription(generation, start)
    cursor.subscription = weakref.ref(subscription)
    return subscription


class Cursor:
    """One physical file. Position includes unfinished bytes held in 'pending'."""

    def __init__(self, path: Path):
        self.path = path
        self.header = None
        self.generation = 0
        self.identity = None
        self.updated = -1
        self.offset = 0
        self.pending = b""
        self.tail = b""
        self.prefix = b""
        self.skip = False
        self.error = ""
        self.stalled = False
        self.finished_header = False
        self.initial = False
        self.subscription = None

    def failed(self, message: str) -> Change | None:
        if self.error == message:
            return None
        self.error = message
        self.stalled = True
        if self.header:
            return Change(self.path, self.header, self.generation, error=message)
        return None

    def read(self, live: bool, batch: Batch | None = None) -> list[Change]:
        try:
            with open_log(self.path) as f:
                return self._read(f, live, batch)
        except (OSError, ValueError) as err:
            issue = self.failed("日志已移除" if isinstance(err, FileNotFoundError) else "日志读取失败")
            return [issue] if issue else []

    def _read(self, f, live: bool, batch: Batch | None = None) -> list[Change]:
        st = os.fstat(f.fileno())
        ident = _identity(st)
        size = st.st_size
        replaced = self.identity != ident or size < self.offset
        if not replaced and size == self.offset and self.updated == st.st_mtime_ns and not self.stalled:
            return []
        # Some clients truncate and refill a path between polls. Check both ends.
        if not replaced and self.offset:
            if self.prefix and f.read(len(self.prefix)) != self.prefix:
                replaced = True
            f.seek(self.offset - len(self.tail))
            if f.read(len(self.tail)) != self.tail:
                replaced = True
        changes = []
        if replaced:
            if self.header:
                changes.append(Change(self.path, self.header, self.generation, error="日志已轮换"))
                _ACTIVE.pop(self.generation, None)
            self.subscription = None
            self.generation = next(GENERATIONS)
            self.identity = ident
            self.header = None
            self.offset = 0
            self.pending = self.prefix = self.tail = b""
            self.finished_header = False
            self.skip = False
        opening = self.header is None
        if opening:
            f.seek(0)
            head = f.read(min(size, HEADER_SIZE))
            self.header = parse_header(head)
            self.prefix = head[:256]
            self.finished_header = bool(self.header or len(head) >= HEADER_SIZE or head.count(b"----") >= 20)
            if not self.header:
                # Pre-login logs intentionally have no Listener. Recheck if they grow.
                self.offset = size
                self.updated = st.st_mtime_ns
                f.seek(max(0, size - 96))
                self.tail = f.read(min(96, size))
                self.error = ""
                return changes
            self.offset = max(0, size - BLOCK)
            self.tail = b""  # Re-reading from the beginning after an incomplete header.
            self.skip = self.offset > 0
            _ACTIVE[self.generation] = self
        partial = opening and self.offset > 0
        f.seek(self.offset)
        data = f.read(min(size - self.offset, BLOCK))
        if len(data) != min(size - self.offset, BLOCK):
            raise OSError("file changed during read")
        self.offset += len(data)
        self.updated = st.st_mtime_ns
        self.tail = (self.tail + data)[-96:]
        visible = live and not self.stalled and not partial and not (opening and self.initial)
        change = Change(
            self.path, self.header, self.generation, live=visible, gap=self.stalled, partial=partial
        )
        grant = self.subscription() if self.subscription and visible and not opening and batch else None
        if grant and grant.generation != self.generation:
            grant = None
        position = self.offset - len(data) - len(self.pending)
        parts = (self.pending + data).split(b"\n")
        self.pending = parts.pop()
        if self.skip and parts:
            position += len(parts.pop(0)) + 1
            self.skip = False
        if len(self.pending) > MAX_LINE:
            if grant and self.offset - len(self.pending) >= grant.offset:
                batch.shared_lines.append((self.header.pilot, grant.token, None))
            self.pending = b""
            self.skip = True
            change.discarded += 1
        for line in parts:
            share = grant and position >= grant.offset
            position += len(line) + 1
            if len(line) > MAX_LINE:
                if share:
                    batch.shared_lines.append((self.header.pilot, grant.token, None))
                change.discarded += 1
                continue
            try:
                record = parse_record(line)
            except (ValueError, OverflowError):
                # A malformed rich-text entity must not lose the rest of this read.
                record = None
            if record is not None:
                change.records.append(record)
                if share and (record.channel == "combat" or record.event and record.event.kind == "cap_low"):
                    batch.shared_lines.append((self.header.pilot, grant.token, line.removesuffix(b"\r")))
            elif line.startswith(b"[ ") and b"(combat)" in line:
                change.discarded += 1
                if share:
                    batch.shared_lines.append((self.header.pilot, grant.token, None))
        if opening or change.records or change.discarded or self.stalled:
            changes.append(change)
        self.error = ""
        self.stalled = False
        return changes


class LiveReader:
    """Directory discovery plus fast independent polling of recent files."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.index: dict[str, tuple[int, int]] = {}
        self.active: dict[str, Cursor] = {}
        self.dormant: dict[str, str] = {}
        self.started = False
        self.next_scan = 0.0
        self.outage = False
        self.error = ""

    def file_stats(self, batch: Batch):
        """The diagnostic reader can limit the sample without changing the live polling rules."""
        with os.scandir(self.directory) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(".txt") or not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    yield entry.name, entry.stat(follow_symlinks=False)
                except OSError:
                    batch.failures += 1

    def poll(self, now: float | None = None, *, force_scan: bool = False) -> Batch:
        start = time.perf_counter()
        now = time.time() if now is None else now
        batch = Batch(sampled=now)
        scan = force_scan or start >= self.next_scan or not self.started
        if scan:
            self.next_scan = start + 0.4
            try:
                current = {}
                for p, st in self.file_stats(batch):
                    current[p] = (st.st_size, st.st_mtime_ns)
                    if not self.started:
                        if st.st_mtime < now - RECENT_SECONDS:
                            # Windows can cache directory metadata while EVE keeps an open
                            # handle. Probe the newest long-running file of each client.
                            if st.st_mtime >= now - 2 * 86400 and (match := GAME_FILE.fullmatch(p)):
                                self.dormant[match[1]] = max(p, self.dormant.get(match[1], ""))
                            continue
                    elif self.index.get(p) == current[p]:
                        continue
                    if p not in self.active:
                        cursor = Cursor(self.directory / p)
                        cursor.initial = not self.started or self.outage
                        self.active[p] = cursor
                for pilot_id, name in list(self.dormant.items()):
                    if name not in current or name in self.active:
                        del self.dormant[pilot_id]
                        continue
                    path = self.directory / name
                    with suppress(OSError), open_log(path) as f:
                        stat = os.fstat(f.fileno())
                        if stat.st_size != current[name][0] or stat.st_mtime >= now - RECENT_SECONDS:
                            cursor = Cursor(path)
                            cursor.initial = not self.started or self.outage
                            self.active[name] = cursor
                            del self.dormant[pilot_id]
                for path in self.active.keys() - current.keys():
                    cur = self.active[path]
                    if issue := cur.failed("日志已移除"):
                        batch.changes.append(issue)
                    del self.active[path]
                self.index = current
                self.error = ""
            except OSError as e:
                self.error = "找不到日志目录" if isinstance(e, FileNotFoundError) else "无法读取日志目录"
                if not self.outage:
                    for cur in self.active.values():
                        if issue := cur.failed(self.error):
                            batch.changes.append(issue)
                self.outage = True
        batch.error = self.error
        batch.files = len(self.index)
        if not batch.error:
            for p, cur in list(self.active.items()):
                changes = cur.read(live=self.started and not self.outage, batch=batch)
                batch.changes.extend(changes)
                if cur.error:
                    batch.failures += 1
                if cur.header is None and not cur.finished_header:
                    batch.pending += 1
                if cur.header is None and cur.finished_header and not cur.error:
                    # No listener. Rediscover on the next metadata change.
                    del self.active[p]
            self.started = True
            self.outage = False
        batch.elapsed = time.perf_counter() - start
        return batch
