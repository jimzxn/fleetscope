"""White-listed live metrics shared with an approved room. No raw records or fits."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from hashlib import blake2s
from pathlib import Path

from .damage_types import TYPE_BARS, Profile, Split, type_breakdown
from .engine import ALERT_AGE, LiveFleet, Session, Snapshot, snapshot
from .events import ELECTRONIC, Event, Header, Record
from .profiles import WINDOWS, Pilot
from .repairs import RepairUse

MAX_PILOTS = 16
_REASONS = ("", "日志异常", "等待日志", "检查时钟", "等待写入", "日志静默")
_ROUNDS = ("rep_out", "rep_in", "neut_out", "neut_in")
_FIELDS = {"dps", "incoming", "net", *_ROUNDS, "repair", "hp", "estimated", "ew", "cap", "alert"}
_WINDOW_KEYS = {str(width) for width in WINDOWS}


def _encode(s: Snapshot) -> dict:
    amounts, estimated = type_breakdown(s.damage_types)
    use = s.repair_use
    ew = next((e for e in s.ew if e.direction == "in"), None)
    cap = next((e.at for e in reversed(s.events) if e.kind == "cap_low"), None)
    fresh = any(t is not None and s.now - t < ALERT_AGE for t in (ew.at if ew else None, cap))
    return {
        "dps": s.dps,
        "incoming": s.incoming,
        "net": s.net,
        "rep_out": s.rep_out,
        "rep_in": s.rep_in,
        "neut_out": s.neut_out,
        "neut_in": s.neut_in,
        "repair": [use.actual, use.possible, bool(use.uncalibrated)],
        "hp": [amounts[name] for name in TYPE_BARS],
        "estimated": [estimated[name] for name in TYPE_BARS[:4]],
        "ew": [ew.kind.removesuffix("_in"), ew.at] if ew else None,
        "cap": cap,
        "alert": bool(s.alert and fresh),
    }


def build_rows(fleet: LiveFleet, selected: set[str], now: int, cutoffs: dict[str, int]) -> list[dict]:
    """Encode only explicitly selected live sessions, without local profiles or event details."""
    rows = []
    for name, session in fleet.sessions.items():
        if name not in selected:
            continue
        windows = {}
        for width in WINDOWS:
            s = snapshot(
                name,
                session,
                Pilot(),
                now,
                width,
                cutoff=cutoffs.get(name, 0),
                directory_error=fleet.last_batch.error,
            )
            if not s.enabled:
                break
            windows[str(width)] = _encode(s)
        rows.append({"pilot": name, "at": now, "reason": s.reason, "windows": windows})
    return validate_rows(rows)


def sample_rows(peer_id: str, now: int) -> list[dict]:
    """Generate a moving, explicitly labelled test pilot without reading a game directory."""
    suffix = blake2s(peer_id.encode(), digest_size=4).hexdigest()
    offset = int(suffix[:2], 16)
    name = "演示-" + suffix
    fleet = LiveFleet()
    session = Session(Header(name, now - 60), Path())
    fleet.sessions[name] = session

    def add(at, kind, amount, module=""):
        e = Event(at, kind, amount, module=module)
        session.append(Record(at, "combat", e))

    for at in range(now - 35, now + 1):
        add(at, "hit_out", 700 + offset + (at % 17) * 42)
        add(at, "hit_in", 250 + offset + (at % 9) * 35, "Heavy Pulse Laser II" if at % 2 else "Warrior II")
        if at % 6 == 0:
            add(at, "armor_out", 1248 if at % 12 else 936)
            add(at, "shield_in", 600)
        if at % 12 == 0:
            add(at, "neut_out", 327)
            add(at, "neut_in", 240)
    rows = build_rows(fleet, {name}, now, {})
    rows[0]["sample"] = True
    return rows


def _require(condition):
    if not condition:
        raise ValueError("房间角色快照不符合协议")


def _number(value, *, signed=False):
    # Ordered comparisons reject NaN, infinity and huge JSON integers without a float conversion.
    return type(value) in (int, float) and (-1e12 if signed else 0) <= value <= 1e12


def _validate_window(data, at: int, width: int):
    _require(isinstance(data, dict) and data.keys() == _FIELDS)
    _require(_number(data["dps"]) and _number(data["incoming"]) and _number(data["net"], signed=True))
    _require(all(data[name] is None or _number(data[name]) for name in _ROUNDS))
    repair = data["repair"]
    _require(isinstance(repair, list) and len(repair) == 3)
    actual, possible, unknown = repair
    _require(_number(actual) and _number(possible) and type(unknown) is bool)
    _require(actual <= possible or math.isclose(actual, possible))
    for key, length in (("hp", 6), ("estimated", 4)):
        values = data[key]
        _require(isinstance(values, list) and len(values) == length and all(_number(n) for n in values))
    _require(math.isclose(sum(data["hp"]), data["incoming"] * width))
    _require(all(n <= data["hp"][i] for i, n in enumerate(data["estimated"])))
    times = []
    ew = data["ew"]
    if ew is not None:
        _require(isinstance(ew, list) and len(ew) == 2)
        _require(isinstance(ew[0], str) and ew[0] in ELECTRONIC)
        times.append(ew[1])
    if data["cap"] is not None:
        times.append(data["cap"])
    _require(all(type(t) is int and at - width < t <= at for t in times))
    _require(type(data["alert"]) is bool)
    if data["alert"]:
        _require(any(at - t < ALERT_AGE for t in times))


def validate_pilot(name: str):
    _require(isinstance(name, str) and 0 < len(name) <= 64 and name == name.strip())
    _require(name.isprintable() and "<" not in name and ">" not in name)


def validate_rows(raw) -> list[dict]:
    """Validate all nested JSON, including data about local characters before sending."""
    _require(isinstance(raw, list) and len(raw) <= MAX_PILOTS)
    seen = set()
    for row in raw:
        _require(isinstance(row, dict))
        keys = {"pilot", "at", "reason", "windows"}
        if row.get("sample") is True:
            keys.add("sample")
        _require(row.keys() == keys)
        name = row["pilot"]
        validate_pilot(name)
        _require(name.casefold() not in seen)
        seen.add(name.casefold())
        at = row["at"]
        _require(type(at) is int and 0 <= at <= 2**40)
        _require(row["reason"] in _REASONS)
        windows = row["windows"]
        _require(isinstance(windows, dict) and windows.keys() == (set() if row["reason"] else _WINDOW_KEYS))
        for width, data in windows.items():
            _validate_window(data, at, int(width))
    return raw


@dataclass(frozen=True, slots=True)
class Metrics:
    enabled: bool
    status: str
    alert: bool = False
    dps: float | None = None
    incoming: float | None = None
    net: float | None = None
    rep_out: float | None = None
    rep_in: float | None = None
    neut_out: float | None = None
    neut_in: float | None = None
    efficiency: str = "—"
    damage_types: dict[Profile, float] = field(default_factory=dict)


def _combine(values: list[dict], status: str, alert: bool = False) -> Metrics:
    if not values:
        return Metrics(False, status)
    profiles = Counter()
    for data in values:
        # Preserve the hatched portion of each bar without sharing ammunition or gun names.
        for i, name in enumerate(TYPE_BARS):
            estimate = data["estimated"][i] if i < 4 else 0
            if estimate:
                profiles[Split(((name, 1),))] += estimate
            if known := data["hp"][i] - estimate:
                profiles[name] += known
    use = RepairUse.combine(RepairUse(a, b, uncalibrated=int(u)) for a, b, u in (d["repair"] for d in values))
    rates = {}
    for key in _ROUNDS:
        measured = [d[key] for d in values if d[key] is not None]
        rates[key] = sum(measured) if measured else None
    return Metrics(
        True,
        status,
        alert,
        dps=sum(d["dps"] for d in values),
        incoming=sum(d["incoming"] for d in values),
        net=sum(d["net"] for d in values),
        efficiency="待标定" if use.uncalibrated else use.label(),
        damage_types=profiles,
        **rates,
    )


def row_view(row: dict, width: int) -> Metrics:
    if row["reason"]:
        return Metrics(False, row["reason"])
    data = row["windows"][str(width)]
    notes = []
    if data["ew"]:
        kind, at = data["ew"]
        notes.append(f"{ELECTRONIC[kind]} {row['at'] - at}s")
    if data["cap"] is not None:
        notes.append(f"电容不足 {row['at'] - data['cap']}s")
    return _combine([data], " · ".join(notes) or "近期未见", data["alert"])


def total_view(rows: list[dict], width: int) -> Metrics:
    """The room supplies only currently connected, timely, unique publishers."""
    values = [row["windows"][str(width)] for row in rows if not row["reason"]]
    return _combine(values, f"{len(values)} 个有效角色")
