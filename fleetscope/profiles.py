"""Portable fitting schema, user preferences and local atomic storage."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

MODES = ("常规", "开推进", "全开遥修")
WINDOWS = (5, 10, 30)
FIT_FORMAT = "fleetscope-fit-v1"


def default_config() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    return base / "FleetScope"


def mapping(data):
    if not isinstance(data, dict):
        raise ValueError("应为 JSON 对象")
    return data


def name(value, default="", limit=80):
    if not isinstance(value, str):
        raise ValueError("名称应为文本")
    return " ".join(value.split())[:limit] or default


def value(raw):
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError("数值不能是布尔值")
    if isinstance(raw, str) and re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
        raw = raw.replace(",", "")
    try:
        n = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("请填写数字或留空") from exc
    if not math.isfinite(n) or n < 0 or n > 1e10:
        raise ValueError("参数必须在 0 到 100 亿之间")
    return n


def bounded(raw, low, high, default):
    return int(raw) if type(raw) is int and low <= raw <= high else default


@dataclass(slots=True)
class RepGroup:
    kind: str = "甲修"
    qty: int = 1
    hp: float | None = None
    cycle: float | None = None
    gj: float | None = None

    @property
    def rate(self) -> float | None:
        return self.qty * self.hp / self.cycle if self.cycle and self.hp is not None else None

    @property
    def cost(self) -> float | None:
        return self.qty * self.gj / self.cycle if self.cycle and self.gj is not None else None

    @classmethod
    def load(cls, data):
        data = mapping(data)
        kind = data.get("kind", "甲修")
        if kind not in ("盾修", "甲修"):
            raise ValueError("遥修类型应为盾修或甲修")
        qty = bounded(data.get("qty", 1), 1, 99, None)
        if qty is None:
            raise ValueError("模块数量应为 1 至 99 的整数")
        group = cls(kind, qty, *(value(data.get(k)) for k in ("hp", "cycle", "gj")))
        if group.cycle is not None and group.cycle < 0.001:
            raise ValueError("遥修周期应至少为 0.001 秒")
        return group


@dataclass(slots=True)
class RufaLink:
    """Local-only link, never taken from a portable fit or included in its export."""

    path: str = ""
    digest: str = ""
    exe: str = ""
    db: str = ""
    level: int = 5
    reload: bool = False
    synced: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict):
            return None
        if not all(
            isinstance(data.get(k), str) and len(data[k]) <= 4096 for k in ("path", "digest", "exe", "db")
        ):
            return None
        if not data["path"] or not re.fullmatch("[0-9a-f]{64}", data["digest"]):
            return None
        synced = data.get("synced")
        return cls(
            data["path"],
            data["digest"],
            data["exe"],
            data["db"],
            0 if type(data.get("level")) is int and data["level"] == 0 else 5,
            data.get("reload") is True,
            [k for k in synced if isinstance(k, str)] if isinstance(synced, list) else [],
        )


@dataclass(slots=True)
class Fit:
    name: str = "新配装"
    hull: str = ""
    ammo: str = ""
    ship_dps: float | None = None
    weapon_dps: float | None = None
    drone_dps: float | None = None
    volley: float | None = None
    cycle: float | None = None
    capacity: float | None = None
    recharge: float | None = None
    peak: float | None = None
    regular: float | None = None
    prop: float | None = None
    full: float | None = None
    burst: float | None = None
    repairs: list[RepGroup] = field(default_factory=list)
    armor_hp_s: float | None = None
    shield_hp_s: float | None = None
    rufa: RufaLink | None = None

    @property
    def repair_rate(self):
        rates = []
        for layer, override in (("甲修", self.armor_hp_s), ("盾修", self.shield_hp_s)):
            if override is not None:
                rates.append(override)
            else:
                rates.extend(g.rate for g in self.repairs if g.kind == layer)
        return sum(rates) if rates and None not in rates else None

    @property
    def guns(self):
        if self.weapon_dps is not None:
            return self.weapon_dps
        if self.volley and self.cycle:
            return self.volley / self.cycle
        return None

    @property
    def paper(self):
        if self.ship_dps is not None:
            return self.ship_dps or None
        return ((self.guns or 0) + (self.drone_dps or 0)) or None

    @property
    def peak_rate(self):
        if self.peak is not None:
            return self.peak
        if self.capacity and self.recharge:
            return 2.5 * self.capacity / self.recharge
        return None

    def expense(self, mode: int):
        return (self.regular, self.prop, self.full)[mode]

    def reserve(self, mode: int, net: float):
        spend = self.expense(mode)
        if self.peak_rate is None or spend is None:
            return None
        return self.peak_rate - spend + net

    @property
    def title(self):
        return " · ".join(dict.fromkeys(x for x in (self.hull, self.name) if x))

    @classmethod
    def load(cls, data, *, local=False):
        data = mapping(data)
        fit = cls(
            name=name(data.get("name", ""), "新配装", 42),
            hull=name(data.get("hull", "")),
            ammo=name(data.get("ammo", "")),
        )
        for f in fields(cls):
            if f.name not in ("name", "hull", "ammo", "repairs", "rufa"):
                setattr(fit, f.name, value(data.get(f.name)))
        if local:
            fit.rufa = RufaLink.load(data.get("rufa"))
        for n in (fit.cycle, fit.recharge):
            if n is not None and n < 0.001:
                raise ValueError("周期和回充时间应至少为 0.001 秒")
        repairs = data.get("repairs", [])
        if not isinstance(repairs, list) or len(repairs) > 20:
            raise ValueError("每套配装最多可填 20 组遥修")
        fit.repairs = [RepGroup.load(x) for x in repairs]
        return fit

    def export(self, path: Path):
        data = asdict(self)
        data.pop("rufa")
        save_json(path, {"format": FIT_FORMAT, "fit": data})

    @classmethod
    def read(cls, path: Path):
        data = load_json(path)
        if data.get("format") != FIT_FORMAT:
            raise ValueError("请使用 FleetScope 导出的配装文件")
        return cls.load(data.get("fit"))


@dataclass(slots=True)
class Pilot:
    alias: str = ""
    group: str = ""
    hidden: bool = False
    pinned: bool = False
    fits: list[Fit] = field(default_factory=list)
    selected: int = -1
    mode: int = 0

    @property
    def fit(self) -> Fit | None:
        return self.fits[self.selected] if 0 <= self.selected < len(self.fits) else None

    @classmethod
    def load(cls, data):
        data = mapping(data)
        items = data.get("fits", [])
        if not isinstance(items, list):
            raise ValueError("配装列表无效")
        fits = [Fit.load(x, local=True) for x in items]
        return cls(
            name(data.get("alias", ""), limit=36),
            name(data.get("group", ""), limit=16),
            data.get("hidden") is True,
            data.get("pinned") is True,
            fits,
            bounded(data.get("selected"), -1, len(fits) - 1, -1),
            bounded(data.get("mode"), 0, 2, 0),
        )


# Stable field names keep saved layouts independent of translated headings.
LOCAL_FIELDS = (
    "pilot",
    "net",
    "margin",
    "ew",
    "rep_out",
    "efficiency",
    "rep_in",
    "dps",
    "incoming",
    "types",
    "apply",
)
ROOM_FIELDS = (
    "player",
    "pilot",
    "status",
    "dps",
    "incoming",
    "types",
    "rep_out",
    "efficiency",
    "rep_in",
    "neut_out",
    "neut_in",
    "net",
)


@dataclass(slots=True)
class MonitorLayout:
    order: list[str]
    hidden: list[str] = field(default_factory=list)
    metric: str = "incoming"

    @classmethod
    def load(cls, data, keys):
        if not isinstance(data, dict):
            return cls(list(keys))

        def valid(name):
            items = data.get(name)
            if not isinstance(items, list):
                return []
            return list(dict.fromkeys(k for k in items if isinstance(k, str) and k in keys))

        order = valid("order")
        order.extend(k for k in keys if k not in order)
        if keys[0] == "pilot":
            order.remove("pilot")
            order.insert(0, "pilot")
        hidden = [k for k in valid("hidden") if k != "pilot"]
        if all(k in hidden for k in keys if k not in ("pilot", "player", "status")):
            hidden.remove("incoming")
        metric = data.get("metric")
        if metric not in keys or metric in ("pilot", "player"):
            metric = "incoming"
        return cls(order, hidden, metric)


@dataclass(slots=True)
class Settings:
    directory: str = ""
    window: int = 10
    top: bool = False
    compact: bool = False
    alerts: bool = True
    opacity: int = 100
    compact_opacity: int = 100
    geometry: list[int] = field(default_factory=list)
    compact_geometry: list[int] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    pilots: dict[str, Pilot] = field(default_factory=dict)
    details: bool = True
    panel: int = 0
    battle_gap: int = 90
    repair_extends: bool = False
    smooth: int = 10
    local_layout: MonitorLayout = field(default_factory=lambda: MonitorLayout(list(LOCAL_FIELDS)))
    room_layout: MonitorLayout = field(default_factory=lambda: MonitorLayout(list(ROOM_FIELDS)))

    @property
    def active_opacity(self) -> int:
        return self.compact_opacity if self.compact else self.opacity

    def pilot(self, key: str) -> Pilot:
        return self.pilots.setdefault(key, Pilot())

    def remember(self, key: str) -> Pilot:
        if key not in self.order:
            self.order.append(key)
        return self.pilot(key)

    def save(self, path: Path):
        save_json(path, {"version": 1, **asdict(self)})

    @classmethod
    def read(cls, path: Path):
        if not path.exists():
            return cls()
        data = load_json(path)
        if data.get("version") != 1:
            raise ValueError("配置文件版本不受支持")
        cfg = cls()
        if isinstance(data.get("directory"), str):
            cfg.directory = data["directory"]
        if data.get("window") in WINDOWS:
            cfg.window = int(data["window"])
        for k in ("top", "compact", "alerts", "details", "repair_extends"):
            if isinstance(data.get(k), bool):
                setattr(cfg, k, data[k])
        cfg.opacity = bounded(data.get("opacity"), 50, 100, 100)
        cfg.compact_opacity = bounded(data.get("compact_opacity"), 50, 100, cfg.opacity)
        cfg.battle_gap = bounded(data.get("battle_gap"), 15, 600, 90)
        cfg.smooth = bounded(data.get("smooth"), 1, 120, 10)
        cfg.panel = bounded(data.get("panel"), 0, 4, 0)
        cfg.local_layout = MonitorLayout.load(data.get("local_layout"), LOCAL_FIELDS)
        cfg.room_layout = MonitorLayout.load(data.get("room_layout"), ROOM_FIELDS)
        for k in ("geometry", "compact_geometry"):
            rect = data.get(k)
            if (
                isinstance(rect, list)
                and len(rect) == 4
                and all(type(i) is int and abs(i) < 100000 for i in rect)
            ):
                setattr(cfg, k, rect)
        for key, item in mapping(data.get("pilots", {})).items():
            cfg.pilots[name(key, limit=128)] = Pilot.load(item)
        if isinstance(data.get("order"), list):
            cfg.order = list(
                dict.fromkeys(k for k in data["order"] if isinstance(k, str) and k in cfg.pilots)
            )
        cfg.order.extend(k for k in cfg.pilots if k not in cfg.order)
        return cfg


def load_json(path: Path):
    if path.stat().st_size > 4_194_304:
        raise ValueError("配置文件过大")
    try:
        return mapping(json.loads(path.read_text(encoding="utf-8-sig")))
    except (RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("无法解析 JSON 文件") from exc


def save_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
    ) as f:
        tmp = Path(f.name)
        try:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
