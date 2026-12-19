"""English EVE Gamelogs. A complete record is always interpreted from its Listener's perspective."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from html import unescape

TIME_FMT = "%Y.%m.%d %H:%M:%S"
STAMP = r"(\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d)"
LOG_LINE = re.compile(r"^\[\s*" + STAMP + r"\s*\]\s*\(([^)]+)\)\s*(.*)$")
SESSION = re.compile("Session Started: +" + STAMP)
LISTENER = re.compile(r"^[ \t]*Listener:[ \t]*([^\r\n]+)", re.M)
TAGS = re.compile(r"</?(?:b|i|u|font|color|url|br|fontsize)(?:\s[^>]*|=[^>]*)?>", re.I)
RICH_HULL = re.compile(r"<u>(.*?)</u>", re.I)
RICH_PILOT = re.compile(r"<b>([^<>]+)</b>\s*-\s*</color>", re.I)
COLOR = re.compile(r"^<color=0x([0-9a-f]+)>", re.I)
SPACES = re.compile(r"\s+")
NUMBER = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
REPAIR = re.compile(
    r"^" + NUMBER + r" remote (armor repaired|shield boosted|capacitor transmitted) (to|by) (.*)$"
)
NEUT = re.compile(r"^" + NUMBER + r" GJ energy neutralized (.+)$")
DRAIN = re.compile(r"^([+-]?)" + NUMBER + r" GJ energy drained (to|from) (.+)$")
WARP = re.compile(r"^Warp (scramble|disruption) attempt from (.+?) to (.+)$")
HIT = re.compile(r"^" + NUMBER + r" (to|from) (.+) - (Hits|Penetrates|Smashes|Grazes|Glances Off|Wrecks)$")
MISS_OUT = re.compile(r"^Your (?:group of )?(.+?) misses (.+) completely(?: - (.+))?$")
MISS_IN = re.compile(r"^(.+) misses you completely(?: - (.+))?$")
CAP_LOW = re.compile(
    r"^(.+) requires " + NUMBER + r" units? of charge\. The capacitor has only " + NUMBER + r" units?\.?$"
)
TARGET = re.compile(r"^(.+?)\s*\[[^]]+\]\(([^()]+)\)$")
DRONES = re.compile(
    r"\b(?:Warrior|Valkyrie|Berserker|Acolyte|Infiltrator|Praetor|Hobgoblin|Hammerhead|Ogre|Hornet|"
    r"Vespa|Wasp|Garde|Curator|Warden|Bouncer|Gecko|Salvage Drone|"
    r"(?:Tick|Inshore|Huntsman|Skimmer|Arabellata) \w+-\d+)\b",
    re.I,
)
TURRETS = re.compile(
    r"laser|artillery|autocannon|railgun|blaster|repeating cannon|disintegrator|howitzer|"
    r"accelerator cannon|gauss gun|energy beam",
    re.I,
)
MISSILES = re.compile(r"missile|torpedo|rocket", re.I)
ELECTRONIC = {"scram": "短反尝试", "point": "长反尝试", "ecm": "ECM 干扰", "lock": "锁定打断"}
DIRECTIONS = {"in": "受到", "out": "施加", "seen": "旁观"}
REPAIRS_OUT = {"armor_out", "shield_out"}
REPAIRS_IN = {"armor_in", "shield_in"}
CAP_LABELS = {
    "neut_in": "受到中和",
    "drain_in": "被吸电",
    "drain_out": "主动吸回",
    "transfer_in": "收到传电",
    "neut_out": "对外毁电",
    "transfer_out": "对外传电",
    "neut_other": "中和方向未知",
    "drain_other": "吸电方向未知",
}
CAP_WEIGHTS = {"neut_in": -1, "drain_in": -1, "drain_out": 1, "transfer_in": 1}
DAMAGE = {"hit_out", "miss_out", "hit_in", "miss_in"}
EW_KINDS = {k + "_" + d for k in ELECTRONIC for d in DIRECTIONS}
QUALITY = {
    "Hits": "命中",
    "Smashes": "重击",
    "Wrecks": "毁灭",
    "Grazes": "擦伤",
    "Glances Off": "掠过",
    "Penetrates": "穿透",
    "Miss": "未命中",
}


@lru_cache(maxsize=4096)
def timestamp(text: str) -> int:
    return int(
        datetime(
            int(text[:4]),
            int(text[5:7]),
            int(text[8:10]),
            int(text[11:13]),
            int(text[14:16]),
            int(text[17:19]),
            tzinfo=UTC,
        ).timestamp()
    )


def utc(at: int, fmt: str = "%H:%M:%S") -> str:
    return datetime.fromtimestamp(at, UTC).strftime(fmt)


def plain(raw: str) -> str:
    return SPACES.sub(" ", unescape(TAGS.sub("", raw))).strip()


def num(raw: str) -> float:
    return float(raw.replace(",", ""))


@lru_cache(maxsize=1024)
def weapon_class(module: str) -> str:
    if DRONES.search(module):
        return "无人机"
    if TURRETS.search(module):
        return "炮台"
    if MISSILES.search(module):
        return "导弹"
    if "smartbomb" in module.lower():
        return "立体炸弹"
    if "vorton" in module.lower():
        return "电弧投射器"
    if "doomsday" in module.lower():
        return "末日武器"
    return "其他" if module else "未知"


@dataclass(frozen=True, slots=True)
class Header:
    pilot: str
    start: int


@dataclass(frozen=True, slots=True)
class Event:
    at: int
    kind: str
    amount: float = 0.0
    peer: str = ""
    module: str = ""
    hull: str = ""
    quality: str = ""
    target: str = ""  # only for third-party EWAR
    required: float = 0.0

    @property
    def who(self) -> str:
        return self.peer + (" · " + self.hull if self.hull else "")

    @property
    def ewar(self) -> str:
        return ELECTRONIC.get(self.kind.split("_")[0], "")

    @property
    def direction(self) -> str:
        return self.kind.rsplit("_", 1)[-1]


@dataclass(frozen=True, slots=True)
class Record:
    at: int
    channel: str
    event: Event | None = None
    issue: str = ""  # categories only, no raw content in diagnostic reports


@dataclass(frozen=True, slots=True)
class Transit:
    """A confirmed jump, or a station departure (empty origin). Replay only."""

    at: int
    origin: str
    destination: str
    before: int = 0  # number of combat events preceding this line within the same second


JUMP = re.compile(r"Jumping from (.+?) to (.+?)\.?")
DEPARTURE = re.compile(r"Undocking from .+ to (.+?) solar system\.?")


def parse_transit(line: bytes, record: Record, before: int) -> Transit | None:
    if record.channel != "None" or (b"Jumping from " not in line and b"Undocking from " not in line):
        return None
    m = LOG_LINE.match(line.decode("utf-8-sig", "replace").rstrip())
    if m and "\ufffd" not in m[3]:
        body = plain(m[3])
        if jump := JUMP.fullmatch(body):
            return Transit(record.at, jump[1], jump[2], before)
        if undock := DEPARTURE.fullmatch(body):
            return Transit(record.at, "", undock[1], before)
    return None


def parse_header(data: bytes) -> Header | None:
    # Never bind a partial Listener line to a character.
    text = data.rpartition(b"\n")[0].decode("utf-8-sig", "replace")
    listener = LISTENER.search(text)
    session = SESSION.search(text)
    if not listener or not session:
        return None
    pilot = listener[1].strip()
    if not pilot or "\ufffd" in pilot:
        return None
    try:
        return Header(pilot, timestamp(session[1]))
    except ValueError:
        return None


def split_module(part: str) -> tuple[str, str]:
    # EVE rich pilot spans end in a dash, followed by the module separator.
    if part.startswith("- "):
        return "", part[2:].strip()
    who, sep, mod = part.rpartition(" - ")
    if not sep:
        return part.removesuffix(" -").strip(), ""
    return who.removesuffix(" -").strip(), mod.strip()


def identify(who: str) -> tuple[str, str]:
    m = TARGET.fullmatch(who)
    if m:
        return m[1], m[2]
    return who or "未知对象", ""


def rich_peers(raw: str) -> list[tuple[str, str]]:
    """Keep player names distinct from ship, alliance and corporation fields."""
    if "<u>" not in raw.lower():
        return []
    hulls = RICH_HULL.findall(raw)
    names = RICH_PILOT.findall(raw)
    return (
        [(plain(name), plain(hull)) for name, hull in zip(names, hulls, strict=False)]
        if len(names) == len(hulls)
        else []
    )


def peer_event(t: int, kind: str, amount: float, part: str, raw: str) -> Event:
    who, module = split_module(part)
    peers = rich_peers(raw)
    peer, hull = peers[0] if len(peers) == 1 else identify(who)
    return Event(t, kind, amount, peer, module, hull)


def parse_combat(t: int, raw: str) -> Event | None:
    raw = raw.strip()
    s = plain(raw)
    if m := HIT.fullmatch(s):
        peer, module = split_module(m[3])
        who, hull = identify(peer)
        return Event(t, "hit_out" if m[2] == "to" else "hit_in", num(m[1]), who, module, hull, m[4])
    if m := REPAIR.fullmatch(s):
        kind = {"armor repaired": "armor", "shield boosted": "shield", "capacitor transmitted": "transfer"}[
            m[2]
        ]
        kind += "_out" if m[3] == "to" else "_in"
        return peer_event(t, kind, num(m[1]), m[4], raw)
    if m := NEUT.fullmatch(s):
        c = COLOR.match(raw)
        direction = {"ffe57f7f": "in", "ff7fffff": "out"}.get(c[1].lower() if c else "", "other")
        return peer_event(t, "neut_" + direction, num(m[1]), m[2], raw)
    if m := DRAIN.fullmatch(s):
        sign, value, direction, part = m.groups()
        side = "in" if direction == "to" else "out"
        if (side == "in" and sign == "+") or (side == "out" and sign == "-"):
            side = "other"
        return peer_event(t, "drain_" + side, num(value), part, raw)
    if m := WARP.fullmatch(s):
        action = "scram" if m[1] == "scramble" else "point"
        src, dst = m[2], m[3]
        peers = rich_peers(raw)
        # Only literal subject/object pronouns mean "me". Never search for the Listener's name.
        if dst in ("you!", "you") and len(peers) < 2:
            who, hull = peers[0] if peers else identify(src.removesuffix(" -"))
            return Event(t, action + "_in", peer=who, hull=hull)
        if src == "you" and len(peers) < 2:
            who, hull = peers[0] if peers else identify(dst.removesuffix(" -").removesuffix("!"))
            return Event(t, action + "_out", peer=who, hull=hull)
        who, hull = peers[0] if len(peers) == 2 else identify(src.removesuffix(" -"))
        other = peers[1][0] if len(peers) == 2 else dst.removesuffix(" -").removesuffix("!")
        return Event(t, action + "_seen", peer=who, hull=hull, target=other)
    for key, prefix in (("ecm_in", "You're jammed by "), ("lock_in", "Your target locks broken by ")):
        if s.startswith(prefix):
            return peer_event(t, key, 0, s[len(prefix) :], raw)
    if " jammed - " in s:
        who, module = s.rsplit(" jammed - ", 1)
        return peer_event(t, "ecm_out", 0, who + " - " + module, raw)
    if m := MISS_IN.fullmatch(s):
        who, hull = identify(m[1])
        return Event(t, "miss_in", 0, who, m[2] or "", hull, "Miss")
    if m := MISS_OUT.fullmatch(s):
        who, hull = identify(m[2])
        return Event(t, "miss_out", 0, who, m[3] or m[1], hull, "Miss")
    return None


def parse_record(line: bytes | str) -> Record | None:
    if isinstance(line, bytes):
        if not line.startswith((b"[", b"\xef\xbb\xbf[")):
            return None
        line = line.decode("utf-8-sig", "replace")
    m = LOG_LINE.match(line.rstrip("\r\n"))
    if not m:
        return None
    try:
        t = timestamp(m[1])
    except ValueError:
        return None
    k, raw = m[2], m[3]
    if k == "combat":
        if "\ufffd" in raw:
            return Record(t, k, issue="编码异常")
        ev = parse_combat(t, raw)
        if ev is None:
            category = "未识别战斗行"
            for token, name in (
                ("remote", "遥修或传电"),
                (" GJ", "电容战"),
                ("attempt", "反跳"),
                ("miss", "未命中"),
                ("jam", "干扰"),
            ):
                if token in raw:
                    category = "未识别" + name
                    break
            return Record(t, k, issue=category)
        issue = "方向未知" if ev.kind.endswith("_other") else ""
        if ev.peer == "未知对象":
            issue = "对象缺失"
        return Record(t, k, ev, issue)
    if k == "notify" and "capacitor" in raw:
        if cap := CAP_LOW.fullmatch(plain(raw)):
            return Record(t, k, Event(t, "cap_low", num(cap[3]), module=cap[1], required=num(cap[2])))
    return Record(t, k)
