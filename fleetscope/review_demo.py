"""Fictional encounters for learning the replay controls without any game files."""

from __future__ import annotations

from math import exp, sin
from pathlib import Path
from random import Random

from .engine import Session
from .events import Event, Header, Record, Transit, timestamp
from .replay import Replay, demo_replay


def review_demo() -> Replay:
    profiles = demo_replay().demo
    owner, support, striker = profiles
    base = timestamp("2026.12.11 04:52:00")
    logs = {key: Session(Header(key, base - 100), Path("review-demo.txt")) for key in profiles}
    rng = Random(108)

    def emit(key, t, kind, amount=0, peer="", module="", hull="", quality="Hits"):
        at = base + t
        # These are the fictional ships attached to the three demo pilots.
        if peer in profiles and not hull:
            hull = profiles[peer].fit.hull
        if not kind.startswith("hit_"):
            quality = "Miss" if kind.startswith("miss_") else ""
        event = Event(at, kind, round(amount), peer, module, hull, quality)
        logs[key].append(Record(at, "notify" if kind == "cap_low" else "combat", event))

    def gate(key, t, origin, destination):
        logs[key].navigation.append(Transit(base + t, origin, destination))
        logs[key].append(Record(base + t, "None"))

    def wave(t, peak, width):
        return exp(-(((t - peak) / width) ** 2))

    for t in range(-80, -38, 3):
        emit(
            striker,
            t,
            "hit_out",
            rng.randint(355, 1611),
            "Solar Fog",
            "220mm Vulcan AutoCannon II",
            "Stabber",
        )
        if t > -68:
            emit(owner, t, "armor_out", rng.randint(170, 650), striker, "Large Remote Armor Repairer II")
    for k in logs:
        gate(k, -26, "Nera", "Vesper")

    missiles = (
        "Mjolnir Heavy Assault Missile",
        "Scourge Heavy Assault Missile",
        "Inferno Heavy Assault Missile",
        "Heavy Assault Missile",  # A generic name leaves the damage type unknown.
    )
    for t in range(241):
        # Four waves with different response delays and an interruption to remote reps.
        attack = (
            760 * wave(t, 29, 16)
            + 1200 * wave(t, 87, 25)
            + 710 * wave(t, 146, 12)
            + 1480 * wave(t, 190, 20)
            + 470 * wave(t, 220, 10)
        )
        repairs = (
            530 * wave(t, 35, 15)
            + 970 * wave(t, 96, 25)
            + 510 * wave(t, 154, 11)
            + 1230 * wave(t, 199, 19)
            + 390 * wave(t, 227, 13)
        )
        sent = 265 * wave(t, 14, 14) + 520 * wave(t, 58, 21) + 660 * wave(t, 131, 20) + 460 * wave(t, 212, 26)
        damage = 155 + 75 * sin(t / 17) + 38 * sin(t / 6)
        if t % 2 == 0:
            foe, hull = (("Echo Arc", "Muninn"), ("Red Shift", "Hurricane"), ("Ion Lance", "Curse"))[
                t // 8 % 3
            ]
            weapon = {
                "Echo Arc": missiles[t // 24 % len(missiles)],
                "Red Shift": "425mm AutoCannon II",
                "Ion Lance": "Warrior II",
            }[foe]
            # Distinct turret profiles share thermal damage with the missiles.
            if foe == "Red Shift" and t % 8 == 2:
                foe, hull, weapon = "Halo", "Zealot", "Heavy Pulse Laser II"
            elif foe == "Red Shift" and t % 8 == 4:
                foe, hull, weapon = "Silver Wake", "Eagle", "250mm Railgun II"
            emit(
                owner,
                t,
                "hit_in",
                (attack + 29) * rng.uniform(1.46, 2.48),
                foe,
                "Warrior II" if t % 8 == 6 else weapon,
                hull,
            )
            if not 110 <= t < 123:
                emit(
                    owner,
                    t,
                    "hit_out",
                    damage * rng.uniform(1.5, 2.5),
                    "Red Shift",
                    "Warrior II",
                    "Hurricane",
                )
            if sent >= 25:
                amount = sent * rng.uniform(1.48, 2.38)
                emit(owner, t, "armor_out", amount, striker, "Large Remote Armor Repairer II")
                emit(striker, t, "armor_in", amount, owner, "Large Remote Armor Repairer II")
        if t % 2 == 1 and repairs > 20 and not 178 <= t <= 187:
            value = repairs * rng.uniform(1.65, 2.4)
            emit(owner, t, "shield_in", value, support, "Large Remote Shield Booster II")
            emit(support, t, "shield_out", value, owner, "Large Remote Shield Booster II")
        if t % 3 == 2:
            target, target_hull = ("Ion Lance", "Curse") if t < 120 else ("Red Shift", "Hurricane")
            emit(
                striker,
                t,
                "hit_out",
                (720 + 300 * sin(t / 19)) * rng.uniform(1.5, 3.8),
                target,
                "220mm Vulcan AutoCannon II",
                target_hull,
                ("Hits", "Grazes", "Penetrates", "Glances Off")[t // 3 % 4],
            )
            emit(
                striker,
                t,
                "hit_in",
                sent * rng.uniform(1.3, 4.4),
                "Echo Arc",
                "Scourge Heavy Assault Missile",
                "Muninn",
            )
        if t % 2 == 1 and 16 < t < 222:
            if t % 17 == 0:
                emit(striker, t, "miss_out", 0, "Ion Lance", "Warrior II", "Curse")
            else:
                emit(striker, t, "hit_out", 180 + 51 * sin(t / 13), "Ion Lance", "Warrior II", "Curse")
        if t % 12 == 4 and 12 < t < 228:
            foe, hull = ("Ion Lance", "Curse") if t < 120 else ("Red Shift", "Hurricane")
            emit(striker, t, "neut_out", 90 + 5 * (t % 7), foe, "Medium Energy Neutralizer II", hull)
        if t % 4 == 1:
            emit(
                owner,
                t,
                "transfer_in",
                115 + 65 * sin(t / 19),
                "Vera Night",
                "Large Remote Capacitor Transmitter II",
                "Guardian",
            )
        if t % 3 == 0 and attack > 210:
            source, ship = ("Ion Lance", "Curse") if t < 120 else ("Red Shift", "Hurricane")
            emit(owner, t, "neut_in", 0.16 * attack, source, "Medium Energy Neutralizer II", ship)
        if 20 <= t <= 212 and t % 12 == 0:
            emit(
                support,
                t,
                "transfer_out",
                145 + t % 33,
                "Vera Night",
                "Large Remote Capacitor Transmitter II",
                "Guardian",
            )
            emit(striker, t, "drain_in", t % 30, "Ion Lance", "Medium Energy Nosferatu II", "Curse")
            emit(striker, t, "drain_out", t % 35, "Red Shift", "Medium Energy Nosferatu II", "Hurricane")
        if t in (22, 78, 139, 167):
            emit(owner, t, "point_in", peer="Ion Lance", hull="Curse")
        if t in (89, 183):
            emit(owner, t, "scram_in", peer="Red Shift", hull="Hurricane")
        if t == 113:
            emit(owner, t, "ecm_in", peer="Night Static", module="Magnetometric ECM II", hull="Blackbird")
        if t == 191:
            emit(owner, t, "cap_low", 29, module="Large Remote Armor Repairer II")
        if t in (50, 99, 201):
            emit(striker, t, "point_out", peer="Red Shift", hull="Hurricane")
    for k in logs:
        gate(k, 257, "Vesper", "Orielle")
    for t in range(268, 315, 3):
        emit(owner, t, "hit_in", rng.randint(20, 1200), "Solar Fog", "Heavy Assault Missile", "Stabber")
        emit(
            owner,
            t,
            "armor_in",
            rng.randint(0, 720),
            "Vera Beam",
            "Large Remote Armor Repairer II",
            "Oneiros",
        )
    for t in range(454, 502, 4):
        emit(owner, t, "hit_out", rng.randint(120, 520), "Solar Fog", "Warrior II", "Stabber")
        emit(owner, t, "armor_out", rng.randint(220, 760), striker, "Large Remote Armor Repairer II")
    replay = Replay(list(logs.values()), profiles)
    replay.seek(base)
    return replay
