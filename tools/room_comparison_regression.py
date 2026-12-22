"""Build and check an entirely synthetic four-pilot, three-minute room recording."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import replace
from itertools import combinations, pairwise
from math import isclose
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fleetscope import VERSION
from fleetscope.battles import battles_for
from fleetscope.engine import LiveFleet, Session, matched_repairs
from fleetscope.events import TIME_FMT, Header, timestamp, utc
from fleetscope.profiles import WINDOWS
from fleetscope.room_comparison import Comparison
from fleetscope.room_lines import validate_line
from fleetscope.room_metrics import build_rows
from fleetscope.room_recording import RoomRecorder, RoomRecording
from fleetscope.trends import ALL_LANES, IN_NEUT, NAMES, NET, NEUT, ROUND_LANES, Series

START = timestamp("2026.12.22 12:00:00")
SECONDS = 180
PILOTS = ("北辰", "青柠汽水", "南风", "纸鸢")
WEAPONS = ("Heavy Pulse Laser II", "Scourge Heavy Missile", "Neutron Blaster Cannon II", "Warrior II")
ITEMS_ZH = {
    "Drake": "幼龙级",
    "Oracle": "预言级",
    "Nestor": "涅斯托级",
    "Bhaalgorn": "巴戈龙级",
    "Heavy Pulse Laser II": "重型脉冲激光器 II",
    "Scourge Heavy Missile": "鞭挞重型导弹",
    "Neutron Blaster Cannon II": "中子疾速加农炮 II",
    "Warrior II": "武士 II",
    "Hammerhead II": "战锤 II",
    "Large Remote Armor Repairer II": "大型远程装甲维修器 II",
    "Heavy Energy Neutralizer II": "重型能量中和器 II",
    "Large Remote Capacitor Transmitter II": "大型远程电容传输装置 II",
    "Heavy Energy Nosferatu II": "重型掠能器 II",
}
ROUTES = ("本机", "直连 89 ms", "直连 172 ms", "中继 219 ms")
# Start second, outgoing strength, incoming pressure. The focused target
# changes independently of the pilots' firing opportunities.
PHASES = (
    (0, (620, 410, 290, 475), (560, 160, 300, 230)),
    (19, (850, 530, 390, 280), (740, 310, 150, 200)),
    (36, (335, 785, 550, 710), (190, 670, 360, 220)),
    (59, (475, 995, 565, 290), (160, 380, 820, 350)),
    (76, (630, 330, 720, 410), (410, 205, 270, 665)),
    (93, (915, 520, 380, 745), (835, 290, 185, 480)),
    (112, (340, 645, 905, 480), (260, 620, 470, 170)),
    (133, (740, 575, 415, 955), (330, 850, 220, 430)),
    (150, (1040, 370, 565, 680), (170, 240, 590, 775)),
    (166, (525, 720, 810, 255), (360, 160, 685, 240)),
)


def chinese_message(text, chinese_items):
    """Render only the synthetic scenario's fixed templates, independently of the parser."""
    for en, zh in (
        (" remote armor repaired to ", "远程装甲维修量至"),
        (" remote armor repaired by ", "远程装甲维修量由"),
        (" remote capacitor transmitted to ", "远程电容传输至"),
        (" remote capacitor transmitted by ", "远程电容传输量由"),
        (" GJ energy neutralized ", " GJ能量中和"),
        (" GJ energy drained to ", " GJ被吸取到"),
        (" GJ energy drained from ", " GJ被从"),
        (" to ", " 对 "),
        (" from ", " 来自 "),
    ):
        if en in text:
            text = text.replace(en, zh).replace(" - Hits", " - 命中")
            if zh == " GJ被从":
                text = text.replace(" - ", "吸取 - ", 1)
            break
    else:
        raise ValueError(text)
    for en, zh in ITEMS_ZH.items():
        visible, hint = (zh, en) if chinese_items else (en, zh)
        text = text.replace(en, f'<localized hint="{hint}">{visible}*')
    return text


def scenario(mixed=False):
    """Return ordered lines and independent numerical expectations, before parsing."""
    rng = Random(271828)
    logs = [[] for _ in range(SECONDS)]
    rolling = {name: {0: [], 1: [], NET: [0] * SECONDS} for name in PILOTS}
    rounds = {name: {lane: [] for lane in ROUND_LANES} for name in PILOTS}

    def add(second, index, text):
        if mixed and index in (1, 2):
            text = chinese_message(text, chinese_items=index == 2)
        line = f"[ {utc(START + second, TIME_FMT)} ] (combat) {text}"
        logs[second].append((str(index), PILOTS[index], line))

    for second in range(SECONDS):
        _, outgoing, pressure = next(phase for phase in reversed(PHASES) if second >= phase[0])
        for i, name in enumerate(PILOTS):
            # Alternating volleys and drone hits, with short, staggered reloads.
            volley = (second + i) % 2 == 0
            strength = (1.65 if volley else 0.35) * rng.uniform(0.82, 1.18)
            attack = round(outgoing[i] * strength) if not 40 + 27 * i <= second < 45 + 27 * i else 0
            incoming = round(pressure[i] * rng.uniform(0.64, 1.36))
            rolling[name][0].append(attack)
            rolling[name][1].append(incoming)
            if attack:
                weapon = WEAPONS[i] if volley else "Hammerhead II"
                add(second, i, f"{attack} to 红隼[SIM](Drake) - {weapon} - Hits")
            weapon = WEAPONS[rng.randrange(len(WEAPONS))]
            add(second, i, f"{incoming} from 灰羽[SIM](Oracle) - {weapon} - Hits")

    # Each directed link has its own cycle. Mirror the very same amount to the
    # recipient. A final activation has no following timestamp to close its round.
    for i, (first, period, limit) in enumerate(((4, 6, 1080), (7, 5, 1010), (5, 4, 930), (8, 5, 1150))):
        j = (i + 1) % len(PILOTS)
        target = PILOTS[j]
        for second in range(first, SECONDS, period):
            pressure = sum(rolling[target][1][max(0, second - period) : second])
            hp = min(limit, round(pressure * rng.uniform(0.23, 0.38)))
            rounds[PILOTS[i]][3].append((second, hp))
            rounds[target][2].append((second, hp))
            module = "Large Remote Armor Repairer II"
            add(second, i, f"{hp} remote armor repaired to {target}[SIM](Nestor) - {module}")
            add(second, j, f"{hp} remote armor repaired by {PILOTS[i]}[SIM](Nestor) - {module}")
    # Stagger neutralizer activations. The first color in a Gamelog
    # determines direction. Only incoming neutralization subtracts from NET.
    for i, name in enumerate(PILOTS):
        net = rolling[name][NET]
        for lane, source, color, peer, start, period in (
            (NEUT, 0, "ff7fffff", "红隼[SIM](Drake)", (2, 4, 1, 5)[i], (10, 12, 11, 10)[i]),
            (IN_NEUT, 1, "ffe57f7f", "夜幕[SIM](Bhaalgorn)", (1, 5, 7, 3)[i], (12, 10, 11, 12)[i]),
        ):
            for second in range(start, SECONDS, period):
                recent = rolling[name][source][max(0, second - 7) : second]
                pressure = sum(recent) / len(recent)
                gj = min(850, round(pressure * rng.uniform(0.68, 1.12)))
                rounds[name][lane].append((second, gj))
                if lane == IN_NEUT:
                    net[second] -= gj
                add(
                    second,
                    i,
                    f"<color=0x{color}>{gj} GJ energy neutralized {peer} - Heavy Energy Neutralizer II</color>",
                )

        # Pair every incoming capacitor transfer with its donor's outgoing line.
        # Include both signs of Nosferatu, with no extra subtraction for transfers out.
        donor = (i + 2) % len(PILOTS)
        for second in range(3 + i, SECONDS, 5):
            recent = rolling[name][1][max(0, second - 5) : second]
            gj = max(35, round(410 - 0.47 * sum(recent) / len(recent) + rng.uniform(-30, 30)))
            module = "Large Remote Capacitor Transmitter II"
            add(second, donor, f"{gj} remote capacitor transmitted to {name}[SIM](Nestor) - {module}")
            add(second, i, f"{gj} remote capacitor transmitted by {PILOTS[donor]}[SIM](Nestor) - {module}")
            net[second] += gj
        for second in range(4 + i, SECONDS, 9):
            amount = rng.randint(33, 94)
            incoming = rolling[name][1][second] > 375
            sign, side = ("-", "to") if incoming else ("+", "from")
            add(
                second,
                i,
                f"{sign}{amount} GJ energy drained {side} 夜幕[SIM](Bhaalgorn) - Heavy Energy Nosferatu II",
            )
            net[second] += -amount if incoming else amount
    return logs, rolling, rounds


def record(directory, logs):
    fleet = LiveFleet()
    for name in PILOTS:
        fleet.sessions[name] = Session(Header(name, START), Path())
    with patch("fleetscope.room_recording.time", wraps=time) as clock:
        clock.time.return_value = START
        clock.monotonic.return_value = 0
        with RoomRecorder(directory) as writer:
            for second in range(SECONDS + 1):
                clock.monotonic.return_value = second
                entries = logs[second] if second < SECONDS else []
                for _, name, line in entries:
                    record = validate_line(line)
                    assert record.event is not None and not record.issue
                    fleet.sessions[name].append(record)
                rows = build_rows(fleet, set(PILOTS), START + second, {})
                members = [
                    dict(id=str(i), name=row["pilot"], route=ROUTES[i], age=i / 10, rows=[row])
                    for i, row in enumerate(rows)
                ]
                writer.append(members, {(m["id"], m["name"]): m["age"] for m in members})
                writer.append_logs(entries)
    return writer.path


def expected_rates(points, lane):
    rates = [None] * SECONDS
    for (start, amount), (stop, _) in pairwise(points):
        assert stop - start in (range(4, 7) if lane in (2, 3) else range(10, 13))
        rates[start:stop] = [amount / (stop - start)] * (stop - start)
    return rates


def check_curves(replay, rolling, rounds):
    fights = battles_for(replay)
    assert len(fights) == len(PILOTS) and {f.pilot for f in fights} == set(PILOTS)
    assert all(f.kind == "交火" and f.start == START and f.duration == SECONDS for f in fights)
    # The audit matches literal module names. Normalize just this scenario's
    # repairer on copies, leaving the localized replay and its curves untouched.
    repairer = "Large Remote Armor Repairer II"
    sessions = []
    for (session,) in replay.tracks.values():
        events = [
            replace(e, module=repairer) if e.module == ITEMS_ZH[repairer] else e for e in session.events
        ]
        sessions.append(replace(session, events=events))
    assert matched_repairs(sessions) == {0: sum(len(links[3]) for links in rounds.values())}
    series = {f.pilot: Series(replay, f) for f in fights}
    team = Series(replay, fights[0], combined=True)
    assert set(team.members) == set(PILOTS)
    result = {}
    for width in WINDOWS:
        comparison = Comparison(replay, fights, width)
        views = {name: series[name].select(window=width) for name in PILOTS}
        combined = team.select(window=width)
        for t in range(SECONDS):
            at = START + t
            personal = {name: s.select(t, t, width).stats for name, s in series.items()}
            group = team.select(t, t, width).stats
            for lane in ALL_LANES:
                amounts = {name: comparison.total(name, lane, at, at) for name in PILOTS}
                assert all(amounts[name] == personal[name][lane].total for name in PILOTS)
                assert sum(amounts.values()) == group[lane].total
        for name, view in views.items():
            for lane in ALL_LANES:
                assert comparison.total(name, lane, START, START + SECONDS - 1) == view.stats[lane].total
                for t in range(SECONDS):
                    assert comparison.value(name, lane, START + t) == view.rate_at(lane, t)
            for lane, raw in rolling[name].items():
                assert view.stats[lane].total == sum(raw)
                for t in range(SECONDS):
                    assert view.rate_at(lane, t) == sum(raw[max(0, t - width + 1) : t + 1]) / width
            assert min(view.curves[NET]) < 0 < max(view.curves[NET])
            for lane, points in rounds[name].items():
                rates = expected_rates(points, lane)
                assert view.stats[lane].total == sum(amount for _, amount in points)
                assert view.stats[lane].covered == len(rates) - rates.count(None)
                assert [view.rate_at(lane, t) for t in range(SECONDS)] == rates
            if width == 10:
                result[name] = dict(
                    totals={NAMES[k]: view.stats[k].total for k in ALL_LANES},
                    completed_rounds={NAMES[k]: len(points) - 1 for k, points in rounds[name].items()},
                    net_range_gj_s=[min(view.curves[NET]), max(view.curves[NET])],
                    peak_seconds={NAMES[k]: view.stats[k].peak_offset for k in ALL_LANES},
                )
        for lane in ALL_LANES:
            assert combined.stats[lane].total == sum(v.stats[lane].total for v in views.values())
            for t in range(SECONDS):
                at = START + t
                values = [v for name in PILOTS if (v := comparison.value(name, lane, at)) is not None]
                if values:
                    # Signed capacitor rates can cancel to zero after division.
                    assert isclose(combined.rate_at(lane, t), sum(values), abs_tol=1e-10)
                else:
                    assert combined.rate_at(lane, t) is None
            # Both pilots must lead at different times on every pair of lines.
            for a, b in combinations(views.values(), 2):
                differences = [
                    a.rate_at(lane, t) - b.rate_at(lane, t)
                    for t in range(SECONDS)
                    if a.rate_at(lane, t) is not None and b.rate_at(lane, t) is not None
                ]
                margin = 5 if lane in (NET, NEUT, IN_NEUT) else 30
                assert min(differences) < -margin and max(differences) > margin
    return result


def verify(output: Path, mixed=False):
    logs, rolling, rounds = scenario(mixed)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output) as tmp:
        path = record(Path(tmp), logs)
        with RoomRecording(path) as recording:
            assert recording.duration_ms == SECONDS * 1000 and not recording.recovered
            combat = recording.load_combat()
            assert combat.replay and not recording.log_gaps
            assert combat.lines == [
                (START + second, name, line)
                for second, entries in enumerate(logs)
                for _, name, line in entries
            ]
            pilots = check_curves(combat.replay, rolling, rounds)
            for t in range(SECONDS + 1):
                frame = recording.frame_at(t * 1000)
                assert [m["name"] for m in frame] == list(PILOTS)
                for m in frame:
                    (row,) = m["rows"]
                    assert row["pilot"] == m["name"] and row["at"] == START + t
                    for width in WINDOWS:
                        data = row["windows"][str(width)]
                        for lane, metric in ((0, "dps"), (1, "incoming"), (NET, "net")):
                            raw = rolling[m["name"]][lane]
                            assert data[metric] == sum(raw[max(0, t - width + 1) : t + 1]) / width
        body = path.read_bytes()
    target = output / (f"FleetScope-{VERSION}-Demo.fsroom" if mixed else "FleetScope-四人七项演示.fsroom")
    if target.exists():
        if target.read_bytes() != body:
            raise FileExistsError(f"请选择其他输出目录，已有不同内容的 {target.name}")
    else:
        target.write_bytes(body)
    report = dict(
        version=VERSION,
        synthetic=True,
        mixed_languages=mixed,
        file=target.name,
        sha256=hashlib.sha256(body).hexdigest(),
        duration_seconds=SECONDS,
        frames=SECONDS + 1,
        windows=WINDOWS,
        lines=len(combat.lines),
        pilots=pilots,
        completed_rounds={NAMES[k]: sum(len(r[k]) - 1 for r in rounds.values()) for k in ROUND_LANES},
        checked_comparison_samples=SECONDS * len(WINDOWS) * len(PILOTS) * len(ALL_LANES),
        checked_individual_and_combined_samples=SECONDS * len(WINDOWS) * (len(PILOTS) + 1) * len(ALL_LANES),
    )
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "room-comparison-regression.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mixed-language", action="store_true", help="生成中英文混合的四人演示录像")
    args = parser.parse_args()
    verify(args.output, args.mixed_language)
