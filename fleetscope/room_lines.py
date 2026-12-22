"""Opt-in forwarding of individual combat lines for the current live session."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .events import CAP_LOW_ZH, LOG_LINE, Record, parse_record, parse_transit, plain
from .reader import Batch, LineSubscription, subscribe_lines

if TYPE_CHECKING:
    from .engine import Session

MAX_LINE_BYTES = 8192
_STAMP = re.compile(r"20[0-9]{2}\.[0-9]{2}\.[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")


def validate_line(line: str) -> Record:
    """Validate a single UTF-8 game line both before sharing and before replay."""
    error = ValueError("无效的房间战斗日志行")
    if (
        type(line) is not str
        or len(line) > MAX_LINE_BYTES
        or not line.isprintable()
        or "\ufffd" in line
        or len(line.encode("utf-8")) > MAX_LINE_BYTES
    ):
        raise error
    match = LOG_LINE.fullmatch(line)
    if not match or not _STAMP.fullmatch(match[1]) or match[2] not in ("combat", "notify"):
        raise error
    try:
        body = plain(match[3])
        if (
            not body
            or "\ufffd" in body
            or body.startswith(("Jumping from ", "Undocking from "))
            or parse_transit(0, body)
        ):
            raise error
        record = parse_record(line)
    except (ValueError, OSError, OverflowError) as exc:
        raise ValueError("无效的房间战斗日志行") from exc
    if record is None or record.transit is not None:
        raise error
    event = record.event
    if record.channel == "notify" and not (event and event.kind == "cap_low"):
        raise error
    if event and not (0 <= event.amount <= 1e12 and 0 <= event.required <= 1e12):
        raise error
    return record


def chinese_cap_warning(line: str) -> bool:
    """Older peers accept unrecognized combat lines but reject unfamiliar notifications."""
    if "(notify)" not in line:
        return False
    m = LOG_LINE.fullmatch(line)
    return bool(m and m[2] == "notify" and CAP_LOW_ZH.fullmatch(plain(m[3])))


class RoomLineSource:
    """The room owns grants. Revoking one also invalidates queued worker batches."""

    def __init__(self):
        self._grants: dict[str, tuple[Session, LineSubscription]] = {}

    @property
    def selected(self) -> set[str]:
        return set(self._grants)

    def select(self, sessions: dict[str, Session], pilots: set[str]) -> None:
        for name in self.selected - pilots:
            del self._grants[name]
        for name in pilots:
            session = sessions.get(name)
            if session is None or session.error or session.pilot != name:
                self._grants.pop(name, None)
                continue
            if name in self._grants:
                # Selecting another character cannot approve an intervening relog.
                if self._grants[name][0] is not session:
                    del self._grants[name]
                continue
            grant = subscribe_lines(session.path, session.header, session.generation)
            if grant:
                self._grants[name] = (session, grant)

    def collect(self, batch: Batch, sessions: dict[str, Session]) -> tuple[list[tuple[str, str]], int]:
        for name, (session, _) in list(self._grants.items()):
            if batch.error or session.error or sessions.get(name) is not session:
                del self._grants[name]
        result = []
        skipped = 0
        for pilot, token, raw in batch.shared_lines:
            bound = self._grants.get(pilot)
            if not bound or token is not bound[1].token:
                continue
            if raw is None or len(raw) > MAX_LINE_BYTES:
                skipped += 1
                continue
            try:
                line = raw.decode("utf-8")
                validate_line(line)
            except ValueError:
                skipped += 1
                continue
            result.append((pilot, line))
        batch.shared_lines.clear()
        return result, skipped
