"""Read-only history catalog and seekable playback. The demo goes through the real parser."""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .engine import Session
from .events import (
    CAP_LABELS,
    EW_KINDS,
    LOG_LINE,
    REPAIRS_IN,
    REPAIRS_OUT,
    TIME_FMT,
    Event,
    parse_header,
    parse_record,
    timestamp,
    utc,
)
from .profiles import Fit, Pilot, RepGroup
from .reader import HEADER_SIZE, MAX_LINE, open_log


@dataclass(frozen=True, slots=True)
class Log:
    path: Path
    pilot: str
    start: int
    end: int
    count: int
    categories: frozenset[str] = frozenset()


# Skip rich-text parsing for ordinary shots while scanning entire log folders.
# Parse possible support lines with the same grammar as playback, including direction.
_SUPPORT = re.compile("remote |GJ|attempt|jammed|locks broken|远程|试图跃迁|干扰|目标锁定丢失".encode())
_CATEGORIES = {
    **dict.fromkeys(REPAIRS_OUT, "给修"),
    **dict.fromkeys(REPAIRS_IN, "收修"),
    **dict.fromkeys(CAP_LABELS, "电容"),
    **dict.fromkeys(EW_KINDS, "电子战"),
}


def _category(line: bytes) -> str:
    if len(line) <= MAX_LINE and _SUPPORT.search(line):
        record = parse_record(line)
        if record and record.event:
            return _CATEGORIES.get(record.event.kind, "火力")
    return "火力"


def index_folder(directory: Path, cancel: Callable[[], bool] = lambda: False) -> tuple[list[Log], int]:
    catalog = []
    skipped = 0
    for path in directory.iterdir():
        if cancel():
            break
        if path.suffix.lower() != ".txt" or path.is_symlink():
            continue
        try:
            with open_log(path) as src:
                h = parse_header(src.read(HEADER_SIZE))
                if not h:
                    continue
                src.seek(0)
                latest = h.start
                count = 0
                categories = set()
                last = b""
                for i, line in enumerate(src):
                    if i % 1024 == 0 and cancel():
                        return [], skipped
                    if line.startswith(b"[ ") and line.endswith(b"\n"):
                        last = line
                        if b"(combat)" in line[:50]:
                            count += 1
                            categories.add(_category(line))
                m = LOG_LINE.match(last.decode("utf-8", "replace").rstrip())
                if m:
                    latest = max(h.start, timestamp(m[1]))
                catalog.append(Log(path, h.pilot, h.start, latest, count, frozenset(categories)))
        except (OSError, ValueError):
            skipped += 1
    return sorted(catalog, key=lambda c: c.start, reverse=True), skipped


def read_session(path: Path, cancel: Callable[[], bool] = lambda: False) -> Session:
    with open_log(path) as src:
        header = parse_header(src.read(HEADER_SIZE))
        if not header:
            raise ValueError(
                "无法识别角色或会话时间，请检查“收听者 / 进程开始”或“Listener / Session Started”。"
            )
        session = Session(header, path)
        src.seek(0)
        for i, line in enumerate(src):
            if i % 1024 == 0 and cancel():
                raise ValueError("已取消")
            if not line.endswith(b"\n"):
                break
            if len(line) > MAX_LINE:
                session.issues["过长行"] += 1
                continue
            if r := parse_record(line):
                session.append(r)
            elif line.startswith(b"[ ") and b"(combat)" in line:
                session.issues["损坏战斗行"] += 1
    return session


class Replay:
    def __init__(self, sessions: list[Session], demo: dict[str, Pilot] | None = None):
        if not sessions:
            raise ValueError("没有可用的角色日志")
        self.demo = demo
        self.tracks = defaultdict(list)
        self._early: dict[int, Session] = {}
        for s in sorted(sessions, key=lambda v: v.header.start):
            self.tracks[s.pilot].append(s)
            # Session.append accepts records up to five seconds before the header.
            # An overlapping previous session must not supply their module peaks.
            for e in s.events:
                if e.at >= s.header.start:
                    break
                self._early[id(e)] = s
        self.ticks = sorted({e.at for s in sessions for e in s.events if not e.kind.endswith("_seen")})
        if not self.ticks:
            self.ticks = sorted({e.at for s in sessions for e in s.events})
        if not self.ticks:
            raise ValueError("没有识别到战斗事件，请选择包含简体中文或英文战斗记录的角色日志。")
        self.start = max(min(s.header.start for s in sessions), self.ticks[0] - 60)
        self.end = max(self.start + 1, self.ticks[-1])
        self.position = float(self.ticks[0])
        self.playing = False
        self.speed = 1.0
        self.skip = True

    @property
    def now(self):
        return int(self.position)

    def at(self, pilot: str, when: int | None = None) -> Session | None:
        track = self.tracks.get(pilot, ())
        when = self.now if when is None else when
        return next((s for s in reversed(track) if s.header.start <= when), None)

    def event_session(self, pilot: str, event: Event) -> Session | None:
        return self._early.get(id(event)) or self.at(pilot, event.at)

    def seek(self, at: float):
        self.position = max(self.start, min(at, self.end))
        if self.position >= self.end:
            self.playing = False

    def goto(self, text: str):
        """Seek to a UTC timestamp. A clock alone means the date currently displayed."""
        text = text.strip().replace("-", ".")
        if len(text) <= 8:
            text = utc(self.now, "%Y.%m.%d") + " " + text
        try:
            t = int(datetime.strptime(text, TIME_FMT).replace(tzinfo=UTC).timestamp())
        except (OverflowError, ValueError) as ex:
            raise ValueError("请填入完整 UTC 日期时间，或当天的时分秒。") from ex
        if not self.start <= t <= self.end:
            raise ValueError("所填时间在本次回放范围外。")
        self.seek(t)

    def step(self, dt: float):
        if not self.playing:
            return
        if self.skip:
            i = bisect_right(self.ticks, self.position)
            if (
                i < len(self.ticks)
                and (not i or self.position - self.ticks[i - 1] >= 12)
                and self.ticks[i] - self.position > 12
            ):
                self.seek(self.ticks[i] - 2)
        self.seek(self.position + dt * self.speed)

    def jump(self, direction: int):
        if direction < 0:
            i = max(0, bisect_left(self.ticks, self.now) - 1)
        else:
            i = min(len(self.ticks) - 1, bisect_right(self.ticks, self.now))
        self.seek(self.ticks[i])


def load_files(paths: list[Path], cancel: Callable[[], bool] = lambda: False) -> Replay:
    sessions = []
    for path in dict.fromkeys(paths):
        if cancel():
            raise ValueError("已取消")
        try:
            sessions.append(read_session(path, cancel))
        except (OSError, ValueError) as err:
            raise ValueError(f"无法回放 {path.name}，{err}") from err
    return Replay(sessions)


def demo_replay() -> Replay:
    base = timestamp("2026.12.11 04:53:20")
    pilots = ["Lyra Vale", "North Kite", "Onyx Six"]
    demo = {
        pilots[0]: Pilot(
            alias="白隼",
            group="后勤",
            fits=[
                Fit(
                    "重甲链",
                    "Guardian",
                    capacity=2250,
                    recharge=170,
                    peak=48,
                    regular=26,
                    prop=43,
                    full=56,
                    repairs=[RepGroup("甲修", 4, 801, 4.5, 87)],
                ),
                Fit(
                    "轻装",
                    "Oneiros",
                    capacity=2400,
                    recharge=165,
                    regular=21,
                    prop=30,
                    full=45,
                    repairs=[RepGroup("甲修", 3, 640, 4, 76)],
                ),
            ],
            selected=0,
        ),
        pilots[1]: Pilot(
            alias="青鸢",
            group="后勤",
            fits=[
                Fit(
                    "双传电",
                    "Basilisk",
                    capacity=2600,
                    recharge=155,
                    peak=58,
                    regular=42,
                    prop=55,
                    full=63,
                    repairs=[RepGroup("盾修", 4, 650, 4, 88)],
                )
            ],
            selected=0,
            mode=2,
        ),
        pilots[2]: Pilot(
            alias="玄石",
            group="火力",
            fits=[
                Fit(
                    "近战",
                    "Vagabond",
                    weapon_dps=780,
                    drone_dps=120,
                    ammo="Barrage M",
                    volley=2028,
                    cycle=2.6,
                    capacity=1800,
                    recharge=135,
                    peak=40,
                    regular=24,
                    prop=48,
                    full=51,
                )
            ],
            selected=0,
        ),
    }
    sessions = []
    for name in pilots:
        head = f"  Gamelog\n  Listener: {name}\n  Session Started: {utc(base - 60, TIME_FMT)}\n".encode()
        sessions.append(Session(parse_header(head), Path("demo.txt")))

    def add(i: int, t: int, text: str, channel="combat"):
        raw = f"[ {utc(base + t, TIME_FMT)} ] ({channel}) {text}"
        record = parse_record(raw)
        if record is None or (channel == "combat" and record.event is None):
            raise ValueError("演示事件格式异常")
        sessions[i].append(record)

    armor = "Large Remote Armor Repairer II"
    shield = "Large Remote Shield Booster II"
    cap = "Large Remote Capacitor Transmitter II"
    attackers = (
        ("Echo Arc[DSK](Zealot)", "Heavy Beam Laser II"),
        ("Ion Lance[DSK](Curse)", "Hammerhead II"),
        ("Silver Wake[DSK](Eagle)", "250mm Railgun II"),
        ("Ember Ray[DSK](Stabber)", "Warrior II"),
        ("Red Shift[DSK](Hurricane)", "425mm AutoCannon II"),
    )

    for i in range(3):
        add(i, -40, "Session ready", "hint")
    for t, n in zip([1, 4, 8, 11, 14, 18], [593, 601, 574, 0, 801, 0], strict=True):
        add(0, t, f"{n} remote armor repaired to {pilots[2]} - {armor}")
        add(2, t, f"{n} remote armor repaired by {pilots[0]} - {armor}")
    add(0, 14, f"734 remote armor repaired by Vera Beam - {armor}")
    for t in range(-35, 181):
        if (t < 0 or t >= 20) and t % 3 == 1:
            amount = (0, 610, 744, 566, 801, 328, 765, 678, 0)[(t // 3) % 9]
            add(0, t, f"{amount} remote armor repaired to {pilots[2]} - {armor}")
            add(2, t, f"{amount} remote armor repaired by {pilots[0]} - {armor}")
        if (t < 0 or t >= 20) and t % 7 == 0:
            add(0, t, f"{550 + t % 9 * 25} remote armor repaired by Vera Beam - {armor}")
        if t % 4 in (0, 2):
            amount = round(410 + ((t * 37) % 240))
            add(1, t, f"{amount} remote shield boosted to Meteor Bloom - {shield}")
        if t % 6 == 0:
            add(1, t, f"{325 + t % 123} remote shield boosted by Aster Skye - {shield}")
        if t % 5 == 1:
            add(
                0,
                t,
                "<color=0xffe57f7f><b>155 GJ</b> energy neutralized <b>Ion Lance</b> - Medium Energy Neutralizer II",
            )
            add(1, t, f"175 remote capacitor transmitted by Vera Night - {cap}")
            add(1, t, f"175 remote capacitor transmitted to Vera Night - {cap}")
        if t % 7 == 4:
            add(0, t, "<color=0xffe57f7f><b>-52 GJ</b> energy drained to Ion Lance - Medium Nosferatu")
        if t % 6 == 1:
            add(
                2,
                t,
                "<color=0xff7fffff><b>90 GJ</b> energy neutralized Red Shift - Medium Energy Neutralizer II",
            )
        if t % 8 == 4:
            add(2, t, "<color=0xff7fffff><b>+36 GJ</b> energy drained from Red Shift - Medium Nosferatu")
        if t % 2 == 1:
            target = "Red Shift[DSK](Hurricane)" if t % 23 < 17 else "Ion Lance[DSK](Curse)"
            weapon = "220mm Vulcan AutoCannon II"
            quality = ("Hits", "Grazes", "Penetrates", "Smashes", "Hits", "Glances Off")[(t // 2) % 6]
            if t % 11 == 2:
                add(2, t, f"Your group of {weapon} misses Red Shift completely - {weapon}")
            else:
                add(2, t, f"{1080 + (t * 67) % 1150} to {target} - {weapon} - {quality}")
            add(2, t, f"{120 + (t * 23) % 99} to Red Shift[DSK](Hurricane) - Warrior II - Hits")
        for i in range(3):
            if (t + i) % (i + 2) == 0:
                attacker, incoming = attackers[(t // (i + 2) + i * 2) % len(attackers)]
                add(
                    i,
                    t,
                    f"{300 + (t * 157 + i * 53) % 910} from {attacker} - {incoming} - Hits",
                )
        if t % 24 == 17:
            add(0, t, "Warp scramble attempt from Ion Lance to you!")
        if t % 29 == 15:
            add(1, t, "You're jammed by Night Static - Magnetometric ECM II")
        if t % 19 == 18:
            add(2, t, "Warp disruption attempt from you to Red Shift")
        if t % 4 == 0:
            add(1, t, "Warp disruption attempt from Moon Dust to Red Shift")
        if t % 27 == 5:
            add(0, t, "Warp disruption attempt from Sapphire Moon to you!")
        if t % 43 == 21:
            add(0, t, "Your target locks broken by Moon Dust - Burst Jammer II")
        if t % 61 == 39:
            add(
                0,
                t,
                "Large Remote Armor Repairer II requires 87.0 units of charge. The capacitor has only 42.6 units.",
                "notify",
            )
    replay = Replay(sessions, demo)
    replay.seek(base + 19)
    return replay
