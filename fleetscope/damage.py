"""Directional damage groups shared by the battle review and the per-second inspector."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .events import QUALITY, Event, weapon_class

# Only these fixed names enter the anonymous export, never a log-supplied module name.
CLASS_FIELDS = {
    "炮台": "out_turret_damage",
    "无人机": "out_drone_damage",
    "导弹": "out_missile_damage",
    "立体炸弹": "out_smartbomb_damage",
    "电弧投射器": "out_vorton_damage",
    "末日武器": "out_doomsday_damage",
    "其他": "out_other_damage",
    "未知": "out_unknown_damage",
}
IN_CLASS_FIELDS = {name: field.replace("out_", "in_", 1) for name, field in CLASS_FIELDS.items()}


@dataclass(slots=True)
class DamageGroup:
    name: str
    hits: int = 0
    misses: int = 0
    total: float = 0.0

    def add(self, e: Event):
        if e.kind in ("hit_out", "hit_in"):
            self.hits += 1
            self.total += e.amount
        else:
            self.misses += 1

    def share(self, total: float) -> str:
        return f"{100 * self.total / total:.1f}%" if total else "—"


@dataclass(slots=True)
class PeerDamage(DamageGroup):
    hull: str = ""


def damage_label(e: Event, by: str) -> str:
    if by == "class":
        return weapon_class(e.module)
    if by == "weapon":
        return e.module or "未知武器"
    if by == "quality":
        return QUALITY["Miss"] if e.kind.startswith("miss_") else QUALITY.get(e.quality, e.quality or "未知")
    raise ValueError("未知伤害分组")


def _attempts(events: Iterable[Event], incoming: bool):
    kinds = ("hit_in", "miss_in") if incoming else ("hit_out", "miss_out")
    return (e for e in events if e.kind in kinds)


def group_damage(events: Iterable[Event], by: str = "class", *, incoming=False) -> list[DamageGroup]:
    """Count every attempt in one direction. Only hits contribute to actual damage."""
    groups: dict[str, DamageGroup] = {}
    for e in _attempts(events, incoming):
        name = damage_label(e, by)
        if name not in groups:
            groups[name] = DamageGroup(name)
        groups[name].add(e)
    return sorted(groups.values(), key=lambda row: (-row.total, -row.hits, -row.misses, row.name))


def damage_peers(events: Iterable[Event], by: str, name: str, *, incoming=False) -> list[PeerDamage]:
    """Filter by the exact parent bucket. Never infer the ship of a hull-less shot."""
    groups: dict[tuple[str, str], PeerDamage] = {}
    for e in _attempts(events, incoming):
        if damage_label(e, by) != name:
            continue
        key = e.peer, e.hull
        if key not in groups:
            groups[key] = PeerDamage(e.peer or "未知对象", hull=e.hull)
        groups[key].add(e)
    return sorted(groups.values(), key=lambda row: (-row.total, -row.hits, -row.misses, row.name, row.hull))
