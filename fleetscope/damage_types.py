"""Allocate one recorded hit across damage types without inventing extra hits."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

from .zh_weapons import weapon_key

EM, THERMAL, KINETIC, EXPLOSIVE = "电磁", "热能", "动能", "爆炸"
MIXED, UNASSIGNED = "混合", "未分类"
TYPE_BARS = (EM, THERMAL, KINETIC, EXPLOSIVE, MIXED, UNASSIGNED)
UNKNOWN = "未知"
BREACHER = "突破者 · 无视抗性"
LASER = "激光 · 电磁或电热"
PROJECTILE = "射弹 · 弹种不详"
EM_KI = "电磁 + 动能"
OMNI = "四属性混合"


@dataclass(frozen=True, slots=True)
class Split:
    """A ratio is a grouping key. Never pool different charges before applying it."""

    parts: tuple[tuple[str, int], ...]
    family: str = ""  # Only set for an assumed ammunition profile.

    @property
    def label(self) -> str:
        if self.family:
            total = sum(w for _, w in self.parts)
            return self.family + " · " + " ".join(f"{n}{w / total:.0%}" for n, w in self.parts)
        names = "/".join(n if len(self.parts) == 2 else n[0] for n, _ in self.parts)
        return names + " " + "∶".join(str(w) for _, w in self.parts)

    def allocate(self, hp: float):
        # Apply the ratio to observed HP, without rounding small hits away.
        # Give the final component the residual to conserve the logged amount.
        total = sum(w for _, w in self.parts)
        remaining = hp
        for element, weight in self.parts[:-1]:
            value = hp * weight / total
            yield element, value
            remaining -= value
        yield self.parts[-1][0], remaining


Profile = str | Split


def _split(em=0, thermal=0, kinetic=0, explosive=0, *, family="") -> Split:
    values = em, thermal, kinetic, explosive
    return Split(tuple((n, v) for n, v in zip(TYPE_BARS[:4], values, strict=True) if v), family)


# Weapon-family approximations only when the log omits the charge. These are
# the rounded profiles in EVE University's damage table, not ammunition stats.
LASER_DEFAULT = _split(3, 2, family="激光炮")
HYBRID_DEFAULT = _split(0, 2, 3, family="混合炮")
ENTROPIC_DEFAULT = _split(0, 3, 0, 2, family="分解炮")
ALL_FOUR = _split(1, 1, 1, 1)

# Match the weapon field only. In particular a generic launcher, hull, NPC or
# pilot name cannot tell us what ammunition hit the listener.
_MISSILE = re.compile(
    r"\b(mjolnir|inferno|scourge|nova) (?:rage |javelin |precision |fury |auto-targeting )?"
    r"(?:xl )?(?:(?:(?:heavy assault|heavy|light|cruise) )?missile|rocket|torpedo)(?: i)?$"
)
_SMARTBOMB = re.compile(r"\b(emp|plasma|graviton|proton) smartbomb(?: ii?)?$")
_BOMB = re.compile(r"(?:micro )?(electron|scorch|concussion|shrapnel) bomb")
_SUPER = re.compile(
    r"\b(electromagnetic|thermal|kinetic|explosive) (?:doomsday|reaper|(?:disruptive )?lance)$"
)
_ELEMENTS = {
    word: element
    for element, words in (
        (EM, "mjolnir emp electron electromagnetic"),
        (THERMAL, "inferno plasma scorch thermal"),
        (KINETIC, "scourge graviton concussion kinetic"),
        (EXPLOSIVE, "nova proton shrapnel explosive"),
    )
    for word in words.split()
}
_CRAFT = {
    word: element
    for element, words in (
        (EM, "acolyte infiltrator praetor curator templar equite ametat malleus"),
        (THERMAL, "hobgoblin hammerhead ogre garde firbolg satyr antaeus cyclops"),
        (KINETIC, "hornet vespa wasp warden dragonfly locust mantis termite"),
        (EXPLOSIVE, "warrior valkyrie berserker bouncer einherji gram gungnir tyrfing"),
    )
    for word in words.split()
}
_DRONE = re.compile(
    r"(?:(imperial navy|federation navy|caldari navy|republic fleet|civilian|augmented|integrated) )?"
    r"([a-z]+)(?: ii?)?"
)
_HYBRID_DRONE = re.compile(
    r"(?:arabellata|atlas|darter|humboldt|huntsman|immaculate|inshore|luna|meganeura|mosquito|"
    r"nertic|orbweaver|skimmer|stellate|stigmella|tabanida|tick|torafugu) (?:sw|sd|tp|ec|td|ev)-[369]00-i"
)
_HYBRID = re.compile(
    r"\b(?:railgun|blaster|gauss gun|accelerator cannon|gatling rail|coil gun|particle accelerator|"
    r"phase cannon|particle cannon)\b"
)
_PROJECTILE = re.compile(
    r"\b(?:autocannon|artillery|repeating cannon|howitzer|gallium (?:machine gun|cannon)|"
    r"prototype (?:automatic|siege) cannon)\b"
)
_LASER = re.compile(r"\b(?:laser|energy beam|particle stream|lux (?:kontos|xiphos|ballistra|kopis))\b")
# A named charge can narrow down the profile of an otherwise variable turret.
_CHARGE = re.compile(
    r"(?:(?:arch angel|domination|republic fleet|shadow|guardian|(?:dread )?guristas|federation navy|"
    r"caldari navy|(?:true )?sanshas|(?:dark )?blood|imperial navy) )?(.+?) (s|m|l|xl)"
)
_LOADED = re.compile(r"(.+?)(?:,\s*| - | \(| \[)(.+?)[)\]]?")
# Reduced Dogma damage weights in EM, thermal, kinetic, explosive order
# (attributes 114, 118, 117, 116). Sizes and faction variants share a ratio
# unless explicitly keyed by size below. No external database at runtime.
_CHARGES: dict[str, Profile] = {
    "radio": EM,
    "microwave": _split(2, 1),
    "infrared": _split(5, 2),
    "standard": _split(5, 3),
    "ultraviolet": _split(2, 1),
    "xray": _split(3, 2),
    "gamma": _split(7, 4),
    "multifrequency": _split(7, 5),
    "gleam": _split(1, 1),
    "aurora": _split(5, 3),
    "scorch": _split(9, 2),
    "conflagration": _split(1, 1),
    "iron charge": _split(0, 2, 3),
    "tungsten charge": _split(0, 1, 2),
    "iridium charge": _split(0, 3, 4),
    "lead charge": _split(0, 3, 5),
    "thorium charge": _split(0, 4, 5),
    "uranium charge": _split(0, 2, 3),
    "plutonium charge": _split(0, 5, 6),
    "antimatter charge": _split(0, 5, 7),
    "void": _split(0, 1, 1),
    "null": _split(0, 6, 5),
    "spike": _split(0, 1, 1),
    "javelin": _split(0, 4, 3),
    "phased plasma": _split(0, 5, 1),
    "carbonized lead": _split(0, 0, 4, 1),
    "nuclear": _split(0, 0, 1, 4),
    "titanium sabot": _split(0, 0, 3, 1),
    "fusion": _split(0, 0, 1, 5),
    "quake": _split(0, 0, 5, 9),
    "tremor": _split(0, 0, 3, 5),
    "barrage": _split(0, 0, 5, 6),
    "proton": _split(3, 0, 2),
    "emp": _split(9, 0, 1, 2),
    "depleted uranium": _split(0, 3, 2, 3),
}
for charge, ratios in {
    "hail": [(38, 139), (38, 139), (152, 557), (304, 1113)],
    "tetryon exotic plasma": [(24, 11), (23, 10), (43, 19), (43, 19)],
    "baryon exotic plasma": [(19, 14), (19, 12), (35, 23), (35, 23)],
    "meson exotic plasma": [(15, 11), (5, 3), (27, 17), (27, 17)],
    "occult": [(8, 7), (24, 19), (45, 32), (45, 32)],
    "mystic": [(21, 11), (2, 1), (2, 1), (2, 1)],
}.items():
    for size, (a, b) in zip(("s", "m", "l", "xl"), ratios, strict=True):
        _CHARGES[f"{charge} {size}"] = _split(0, 0, a, b) if charge == "hail" else _split(0, a, 0, b)

for charge, ratios in {
    "strikesnipe ultra": [(49, 41), (109, 106), (325, 321)],
    "electropunch ultra": [(1, 1), (402, 379), (595, 591)],
    "galvasurge condenser pack": [(116, 17), (500, 151), (36, 11)],
    "mesmerflux condenser pack": [(53, 13), (250, 77), (359, 135)],
    "blastshot condenser pack": [(17, 116), (151, 500), (58, 189)],
    "slambolt condenser pack": [(13, 53), (77, 250), (132, 359)],
}.items():
    for size, (a, b) in zip(("s", "m", "l"), ratios, strict=True):
        _CHARGES[f"{charge} {size}"] = _split(a, 0, b)

_DUAL_DRONES = {
    "acolyte": _split(13, 7),
    "infiltrator": _split(19, 13),
    "praetor": _split(35, 29),
    "hobgoblin": _split(0, 13, 7),
    "hammerhead": _split(0, 19, 13),
    "ogre": _split(0, 35, 29),
    "hornet": _split(0, 7, 13),
    "vespa": _split(0, 13, 19),
    "wasp": _split(0, 29, 35),
    "warrior": _split(0, 0, 7, 13),
    "valkyrie": _split(0, 0, 13, 19),
    "berserker": _split(0, 0, 29, 35),
}
_FIXED: dict[str, Profile] = {
    "gecko": ALL_FOUR,
    "subverted jvn-uc49": ALL_FOUR,
    "bosonic field generator": ALL_FOUR,
    "standup arcing vorton projector i": ALL_FOUR,
    "standup point defense battery i": ALL_FOUR,
    "standup point defense battery ii": ALL_FOUR,
    "standup flak round i": ALL_FOUR,
    "allectos modified medium multispectrum smartbomb": ALL_FOUR,
    "lockbreaker bomb": ALL_FOUR,
    "void bomb": ALL_FOUR,
    "focused void bomb": ALL_FOUR,
    "defender missile i": ALL_FOUR,
    "micro rudimentary concussion bomb i": KINETIC,
    "micro vehemence shockwave charge": EM,
    "micro notos explosive charge i": EXPLOSIVE,
    "micro degenerative concussion bomb i": EXPLOSIVE,
    "micro yf-12a smartbomb": THERMAL,
    "civilian gatling autocannon": _split(0, 0, 2, 3),
    "civilian autocannon ammo": _split(0, 0, 2, 3),
    "civilian gatling pulse laser": _split(3, 2),
    "civilian pulse crystal": _split(3, 2),
    "civilian gatling railgun": _split(0, 2, 3),
    "civilian railgun charge": _split(0, 2, 3),
    "civilian light electron blaster": _split(0, 3, 2),
    "civilian blaster charge": _split(0, 3, 2),
    "aralez": _split(0, 19, 29),
    "praedormitan missile": _split(0, 0, 1, 1),
    "phantasmata missile": _split(0, 0, 1, 1),
    "oneiric missile": _split(0, 0, 1, 1),
    "ghost heavy missile": _split(0, 0, 1, 1),
    "medium breacher pod launcher": BREACHER,
    "small breacher pod launcher": BREACHER,
}


def _named_charge(name: str) -> Profile | None:
    if m := _CHARGE.fullmatch(name):
        return _CHARGES.get(m[1]) or _CHARGES.get(f"{m[1]} {m[2]}")
    return None


def _turret(name: str) -> Profile | None:
    if "entropic disintegrator" in name:
        return ENTROPIC_DEFAULT
    if "vorton projector" in name:
        return EM_KI
    if _HYBRID.search(name):
        return HYBRID_DEFAULT
    if _PROJECTILE.search(name):
        return PROJECTILE
    if _LASER.search(name):
        return LASER_DEFAULT
    return None


@lru_cache(maxsize=2048)
def damage_profile(module: str) -> Profile:
    """Only the parsed weapon field may supply a damage profile."""
    if not module.isascii() and len(module) <= 160:
        if m := _LOADED.fullmatch(module):
            module = f"{weapon_key(m[1])}, {weapon_key(m[2])}"
        else:
            module = weapon_key(module)
    name = " ".join(module.casefold().replace("'", "").replace("‘", "").replace("’", "").split())
    if not name or len(name) > 160:
        return UNKNOWN
    if name in _FIXED:
        return _FIXED[name]
    if m := _MISSILE.search(name) or _SMARTBOMB.search(name) or _BOMB.fullmatch(name) or _SUPER.search(name):
        return _ELEMENTS[m[1]]
    if (m := _DRONE.fullmatch(name)) and m[2] in _CRAFT:
        if m[1] in ("augmented", "integrated"):
            return _DUAL_DRONES.get(m[2], UNKNOWN)
        return _CRAFT[m[2]]
    if _HYBRID_DRONE.fullmatch(name):
        return _split(2, 1)
    if charge := _named_charge(name):
        return charge
    # If the field also names the loaded charge, prefer it over the generic
    # gun. Do not treat a parenthesized pilot or hull as a turret.
    if m := _LOADED.fullmatch(name):
        gun, ammo = m.groups()
        if fallback := _turret(gun):
            return _named_charge(ammo) or fallback
    if name.startswith("standup ") and name.endswith((" missile", " torpedo", " guided bomb")):
        return ALL_FOUR
    return _turret(name) or UNKNOWN


def damage_type(module: str) -> str:
    """Unweighted identification, kept independent of the estimated bar allocation."""
    profile = damage_profile(module)
    if isinstance(profile, str):
        return profile
    if profile is LASER_DEFAULT:
        return LASER
    if profile == ALL_FOUR:
        return OMNI
    return " + ".join(name for name, _ in profile.parts)


@lru_cache(maxsize=256)
def profile_label(profile: Profile) -> str:
    return profile.label if isinstance(profile, Split) else profile


def type_bar(profile: str) -> str:
    """Single-column display for unallocated profiles and colors for raw rows."""
    if profile in TYPE_BARS:
        return profile
    if profile in (UNKNOWN, BREACHER, LASER):
        return UNASSIGNED
    return MIXED


def type_breakdown(profiles: Mapping[Profile, float]) -> tuple[Counter, Counter]:
    """The second counter is the estimated portion already inside the first."""
    amounts, estimated = Counter(), Counter()
    for profile, hp in profiles.items():
        if isinstance(profile, Split):
            for name, part in profile.allocate(hp):
                amounts[name] += part
                estimated[name] += part
        else:
            amounts[type_bar(profile)] += hp
    return amounts, estimated


def type_totals(profiles: Mapping[Profile, float]) -> Counter:
    return type_breakdown(profiles)[0]
