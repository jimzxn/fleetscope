"""English and Simplified Chinese EVE Gamelogs, from the logging pilot's perspective."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from html import unescape

from .zh_weapons import weapon_key

TIME_FMT = "%Y.%m.%d %H:%M:%S"
STAMP = r"(\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d)"
LOG_LINE = re.compile(r"^\[\s*" + STAMP + r"\s*\]\s*\(([^)]+)\)\s*(.*)$")
SESSION = re.compile(r"^[ \t]*(?:Session Started|进程开始)[ \t]*[:：][ \t]*" + STAMP, re.M)
LISTENER = re.compile(r"^[ \t]*(?:Listener|收听者)[ \t]*[:：][ \t]*([^\r\n]+)", re.M)
TAGS = re.compile(r"</?(?:b|i|u|font|color|url|br|fontsize|localized)(?:\s[^>]*|=[^>]*)?>", re.I)
# The client often omits </localized>, even in the middle of a sentence.
LOCALIZED = re.compile(r"<localized(?:\s[^>]*)?>([^<*]*)\*", re.I)
RICH_HULL = re.compile(r"<u>(.*?)</u>", re.I)
RICH_PILOT = re.compile(r"<b>([^<>]+)</b>\s*-\s*</color>", re.I)
# Compact combat labels put an italic pilot immediately before a bold hull.
# There is no text separator, and either field may itself be a localized item.
_NAME = r"((?:<localized(?:\s[^>]*)?>)?[^<>]+(?:</localized>)?)"
COMPACT_PEER = re.compile(
    r"<i>" + _NAME + r"</i>(?:</(?:b|color|font)>)+\s*<font [^>]+>(?:<color=[^>]+>)?<b>" + _NAME + r"</b>",
    re.I,
)
COLOR = re.compile(r"^<color=0x([0-9a-f]+)>", re.I)
SPACES = re.compile(r"\s+")
NUMBER = r"(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
REPAIR = re.compile(
    r"^" + NUMBER + r" remote (armor repaired|shield boosted|capacitor transmitted) (to|by) (.*)$"
)
REPAIR_ZH = re.compile(r"^" + NUMBER + r" ?(远程装甲维修量|远程护盾回充增量|远程电容传输量?) ?(至|由) ?(.+)$")
REPAIR_KINDS = {
    "armor repaired": "armor",
    "远程装甲维修量": "armor",
    "shield boosted": "shield",
    "远程护盾回充增量": "shield",
    "capacitor transmitted": "transfer",
    "远程电容传输": "transfer",
    "远程电容传输量": "transfer",
}
NEUT = re.compile(r"^" + NUMBER + r" ?GJ(?: energy neutralized | ?能量中和 ?)(.+)$")
DRAIN = re.compile(r"^([+-]?)" + NUMBER + r" GJ energy drained (to|from) (.+)$")
DRAIN_ZH = re.compile(r"^([+-]?)" + NUMBER + r" ?GJ ?(被吸取到|被从) ?(.+)$")
SIPHON_ZH = re.compile(r" ?吸取(?= - |$)")
WARP = re.compile(r"^Warp (scramble|disruption) attempt from (.+?) to (.+)$")
WARP_ZH = re.compile(r"^(.+?) ?试图跃迁(扰频|扰断) ?(.+)$")
HIT = re.compile(r"^" + NUMBER + r" (to|from) (.+) - (Hits|Penetrates|Smashes|Grazes|Glances Off|Wrecks)$")
QUALITY_ZH = {
    "轻轻擦过": "Grazes",
    "擦过": "Glances Off",
    "命中": "Hits",
    "穿透": "Penetrates",
    "强力一击": "Smashes",
    "致命一击": "Wrecks",
}
HIT_ZH = re.compile(r"^" + NUMBER + r" ?(对|来自) ?(.+) - (" + "|".join(QUALITY_ZH) + r")$")
MISS_OUT = re.compile(r"^Your (?:group of )?(.+?) misses (.+) completely(?: - (.+))?$")
MISS_IN = re.compile(r"^(.+) misses you completely(?: - (.+))?$")
MISS_OUT_ZH = re.compile(r"^你的(?:一组)?(.+?)完全没有打中(.+?)(?: - (.+))?$")
MISS_IN_ZH = re.compile(r"^(.+)完全没有打中你(?: - (.+))?$")
MISS_OWNED_ZH = re.compile(r"^(.+)完全没有击中你(?: - (.+))?$")
CAP_LOW = re.compile(
    r"^(.+) requires " + NUMBER + r" units? of charge\. The capacitor has only " + NUMBER + r" units?\.?$"
)
CAP_LOW_ZH = re.compile(
    r"^(.+?) ?需要 ?" + NUMBER + r" ?单位电荷(?:。|，而)电容器只有 ?" + NUMBER + r" ?单位。?$"
)
TARGET = re.compile(r"^(.+?)\s*\[[^]]+\]\(([^()]+)\)$")
DRONES = re.compile(
    r"\b(?:Warrior|Valkyrie|Berserker|Acolyte|Infiltrator|Praetor|Hobgoblin|Hammerhead|Ogre|Hornet|"
    r"Vespa|Wasp|Garde|Curator|Warden|Bouncer|Gecko|Salvage Drone|Aralez|JVN-UC49|"
    r"(?:Tick|Inshore|Huntsman|Skimmer|Arabellata|Atlas|Darter|Humboldt|Immaculate|Luna|Meganeura|"
    r"Mosquito|Nertic|Orbweaver|Stellate|Stigmella|Tabanida|Torafugu) \w+-\d+)\b",
    re.I,
)
TURRETS = re.compile(
    r"laser|artillery|autocannon|railgun|blaster|repeating cannon|disintegrator|howitzer|"
    r"accelerator cannon|gauss gun|energy beam|gatling rail|coil gun|particle accelerator|"
    r"phase cannon|particle cannon|particle stream|gallium (?:machine gun|cannon)|"
    r"prototype (?:automatic|siege) cannon",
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
    lower = raw.lower()
    if "<i>" in lower:
        raw = COMPACT_PEER.sub(r"\1 · \2", raw)
    if "<localized" in lower:
        # Keep the visible name, not the tooltip. A star outside a localization span is literal.
        raw = LOCALIZED.sub(r"\1", raw)
    return SPACES.sub(" ", unescape(TAGS.sub("", raw))).strip()


def num(raw: str) -> float:
    return float(raw.replace(",", ""))


@lru_cache(maxsize=1024)
def weapon_class(module: str) -> str:
    module = weapon_key(module)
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
    transit: Transit | None = None


@dataclass(frozen=True, slots=True)
class Transit:
    """A confirmed jump, or a station departure (empty origin)."""

    at: int
    origin: str
    destination: str
    before: int = 0  # number of combat events preceding this line within the same second


JUMP = re.compile(r"Jumping from (.+?) to (.+?)\.?")
DEPARTURE = re.compile(r"Undocking from .+ to (.+?) solar system\.?")
JUMP_ZH = re.compile(r"从 ?(.+?) ?跳到 ?(.+?)[。.]?")
DEPARTURE_ZH = re.compile(r"正在从 ?.+ 离站进入 (.+?) 恒星系[。.]?")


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
    lower = raw.lower()
    if "<i>" in lower and (pairs := COMPACT_PEER.findall(raw)):
        return [(plain(name), plain(hull)) for name, hull in pairs]
    if "<u>" not in lower:
        return []
    hulls = RICH_HULL.findall(raw)
    names = RICH_PILOT.findall(raw)
    return (
        [(plain(name), plain(hull)) for name, hull in zip(names, hulls, strict=False)]
        if len(names) == len(hulls)
        else []
    )


def _peer(who: str, raw: str) -> tuple[str, str]:
    peers = rich_peers(raw)
    return peers[0] if len(peers) == 1 else identify(who)


def peer_event(t: int, kind: str, amount: float, part: str, raw: str) -> Event:
    who, module = split_module(part)
    peer, hull = _peer(who, raw)
    return Event(t, kind, amount, peer, module, hull)


def _warp(t: int, raw: str, action: str, src: str, dst: str, pronoun: str) -> Event:
    peers = rich_peers(raw)
    # A pilot name can contain "you" or "你". Only the complete client pronoun denotes self.
    dst = dst.removesuffix("!").removesuffix("！").removesuffix(" -")
    if dst == pronoun and len(peers) < 2:
        who, hull = peers[0] if peers else identify(src.removesuffix(" -"))
        return Event(t, action + "_in", peer=who, hull=hull)
    if src == pronoun and len(peers) < 2:
        who, hull = peers[0] if peers else identify(dst)
        return Event(t, action + "_out", peer=who, hull=hull)
    who, hull = peers[0] if len(peers) == 2 else identify(src.removesuffix(" -"))
    other = peers[1][0] if len(peers) == 2 else dst
    return Event(t, action + "_seen", peer=who, hull=hull, target=other)


def _chinese_ewar(t: int, raw: str, s: str) -> Event | None:
    # In these messages the module is embedded in the sentence, not a " - " suffix.
    for suffix, kind in (("正在干扰你", "ecm_in"), ("令你的目标锁定丢失", "lock_in")):
        if s.endswith(suffix):
            source, _, module = s.removesuffix(suffix).rpartition("的")
            if source and module:
                peer, hull = _peer(source, raw)
                return Event(t, kind, peer=peer, module=module, hull=hull)
    if s.startswith("你的 目标锁定丢失 于 "):
        return peer_event(t, "lock_in", 0, s.removeprefix("你的 目标锁定丢失 于 "), raw)
    for suffix, kind in (("干扰", "ecm_out"), ("目标锁定丢失", "lock_out")):
        if s.endswith(suffix):
            module, _, target = s.removesuffix(suffix).partition("对")
            if module and target:
                peer, hull = _peer(target.removesuffix(" -"), raw)
                return Event(t, kind, peer=peer, module=module, hull=hull)
    return None


def parse_combat(t: int, raw: str) -> Event | None:
    raw = raw.strip()
    s = plain(raw)
    if m := HIT.fullmatch(s) or HIT_ZH.fullmatch(s):
        peer, module = split_module(m[3])
        who, hull = _peer(peer, raw)
        kind = "hit_out" if m[2] in ("to", "对") else "hit_in"
        return Event(t, kind, num(m[1]), who, module, hull, QUALITY_ZH.get(m[4], m[4]))
    if m := REPAIR.fullmatch(s) or REPAIR_ZH.fullmatch(s):
        kind = REPAIR_KINDS[m[2]] + ("_out" if m[3] in ("to", "至") else "_in")
        return peer_event(t, kind, num(m[1]), m[4], raw)
    if m := NEUT.fullmatch(s):
        c = COLOR.match(raw)
        direction = {"ffe57f7f": "in", "ff7fffff": "out"}.get(c[1].lower() if c else "", "other")
        return peer_event(t, "neut_" + direction, num(m[1]), m[2], raw)
    if m := DRAIN.fullmatch(s) or DRAIN_ZH.fullmatch(s):
        sign, value, direction, part = m.groups()
        if direction == "被从":
            part, found = SIPHON_ZH.subn("", part, count=1)
            if not found:
                return None
        side = "in" if direction in ("to", "被吸取到") else "out"
        if (side == "in" and sign == "+") or (side == "out" and sign == "-"):
            side = "other"
        return peer_event(t, "drain_" + side, num(value), part, raw)
    if m := WARP.fullmatch(s):
        action = "scram" if m[1] == "scramble" else "point"
        return _warp(t, raw, action, m[2], m[3], "you")
    if "试图跃迁" in s and (m := WARP_ZH.fullmatch(s)):
        action = "scram" if m[2] == "扰频" else "point"
        return _warp(t, raw, action, m[1].removeprefix("来自 "), m[3], "你")
    for key, prefix in (("ecm_in", "You're jammed by "), ("lock_in", "Your target locks broken by ")):
        if s.startswith(prefix):
            return peer_event(t, key, 0, s[len(prefix) :], raw)
    if " jammed - " in s:
        who, module = s.rsplit(" jammed - ", 1)
        return peer_event(t, "ecm_out", 0, who + " - " + module, raw)
    if m := MISS_IN.fullmatch(s) or MISS_IN_ZH.fullmatch(s.removesuffix("。")):
        who, hull = _peer(m[1], raw)
        return Event(t, "miss_in", 0, who, m[2] or "", hull, "Miss")
    if m := MISS_OUT.fullmatch(s) or MISS_OUT_ZH.fullmatch(s.removesuffix("。")):
        who, hull = _peer(m[2], raw)
        return Event(t, "miss_out", 0, who, m[3] or m[1], hull, "Miss")
    if m := MISS_OWNED_ZH.fullmatch(s.removesuffix("。")):
        owner, _, module = m[1].rpartition("的")
        if owner and module:
            who, hull = _peer(owner, raw)
            return Event(t, "miss_in", 0, who, m[2] or module, hull, "Miss")
    if "干扰" in s or "目标锁定丢失" in s:
        return _chinese_ewar(t, raw, s)
    return None


def parse_transit(t: int, body: str) -> Transit | None:
    if jump := JUMP.fullmatch(body) or JUMP_ZH.fullmatch(body):
        return Transit(t, jump[1], jump[2])
    if undock := DEPARTURE.fullmatch(body) or DEPARTURE_ZH.fullmatch(body):
        return Transit(t, "", undock[1])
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
    if k == "None" and "\ufffd" not in raw:
        return Record(t, k, transit=parse_transit(t, plain(raw)))
    if k == "combat":
        if "\ufffd" in raw:
            return Record(t, k, issue="编码异常")
        ev = parse_combat(t, raw)
        if ev is None:
            category = "未识别战斗行"
            for token, name in (
                ("remote", "遥修或传电"),
                ("远程", "遥修或传电"),
                (" GJ", "电容战"),
                ("attempt", "反跳"),
                ("试图跃迁", "反跳"),
                ("miss", "未命中"),
                ("完全没有", "未命中"),
                ("jam", "干扰"),
                ("干扰", "干扰"),
            ):
                if token in raw:
                    category = "未识别" + name
                    break
            return Record(t, k, issue=category)
        issue = "方向未知" if ev.kind.endswith("_other") else ""
        if ev.peer == "未知对象":
            issue = "对象缺失"
        return Record(t, k, ev, issue)
    if k == "notify" and ("capacitor" in raw or "电容器" in raw):
        body = plain(raw)
        if cap := CAP_LOW.fullmatch(body) or CAP_LOW_ZH.fullmatch(body):
            return Record(t, k, Event(t, "cap_low", num(cap[3]), module=cap[1], required=num(cap[2])))
    return Record(t, k)
