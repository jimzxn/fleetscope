"""Synthetic examples of the two Chinese client name-display modes."""

from dataclasses import replace

import pytest

from fleetscope.alignment import PairBuffer
from fleetscope.battles import battles_for
from fleetscope.damage_types import damage_profile
from fleetscope.engine import LiveFleet, snapshot
from fleetscope.events import (
    Event,
    Header,
    parse_combat,
    parse_header,
    parse_record,
    plain,
    timestamp,
    weapon_class,
)
from fleetscope.profiles import Pilot
from fleetscope.reader import LiveReader
from fleetscope.replay import index_folder, load_files
from fleetscope.room_lines import RoomLineSource, validate_line
from fleetscope.room_recording import RoomRecorder, RoomRecording
from fleetscope.trends import Series
from tools.room_comparison_regression import ITEMS_ZH, scenario

STAMP = "2026.01.01 00:00:00"
T = timestamp(STAMP)
HEAD = f"  游戏记录\r\n  收听者: 测试甲\r\n  进程开始: {STAMP}\r\n"
TARGET = '<localized hint="训练目标">Practice Target*'
GUN = '<localized hint="220mm火神自动加农炮 II">220mm Vulcan AutoCannon II*'
MISSILE = '<localized hint="Scourge Light Missile">鞭挞轻型导弹*'
HIT = (
    "<color=0xffcc0000><b>50</b> <color=0x77ffffff><font size=10>来自</font> "
    '<b><color=0xffffffff>Test Pilot[ABC](<localized hint="Rifter">裂谷级*)</b>'
    f"<font size=10><color=0x77ffffff> - {MISSILE}</localized> - 轻轻擦过"
)
CAP = '<localized hint="Heavy Pulse Laser II">重型脉冲激光器 II*需要14.5单位电荷。电容器只有3.2单位。'
JUMP = '从<localized hint="起点">Start*跳到<localized hint="End">终点*'


def line(body, channel="combat"):
    return f"[ {STAMP} ] ({channel}) {body}"


def actor(pilot, hull='<localized hint="Augoror">奥格诺级*'):
    return (
        f"<font size=8><color=0xFF40FFCF><color=0xFFFF8C00><b><i>{pilot}</i></b></color></color></font>"
        f"<font size=10><color=0xFFFFB300><b>{hull}</b></color></font>"
    )


def test_chinese_header_requires_complete_fields():
    for head in (HEAD, HEAD.replace(": ", "：").replace("\r\n", "\n")):
        data = head.encode("utf-8-sig")
        assert parse_header(data) == Header("测试甲", T)
        assert parse_header(data.rstrip()) is None
        assert parse_header(data.replace("测试甲".encode(), b"")) is None
        assert parse_header(data.replace("测试甲".encode(), b"\xff")) is None
        assert parse_header(data.replace(b"01.01", b"02.31")) is None
    assert not parse_header(f"进程开始: {STAMP}\n{line('收听者: 无效')}\n".encode())


def test_localized_names_only_strip_client_markers():
    assert plain(HIT) == "50 来自 Test Pilot[ABC](裂谷级) - 鞭挞轻型导弹 - 轻轻擦过"
    assert (
        plain(f"Star* &amp; {TARGET} {GUN}</localized>")
        == "Star* & Practice Target 220mm Vulcan AutoCannon II"
    )
    assert plain('<localized hint="tooltip">无星号</localized>') == "无星号"
    assert parse_combat(T, HIT) == Event(T, "hit_in", 50, "Test Pilot", "鞭挞轻型导弹", "裂谷级", "Grazes")
    shot = parse_combat(T, f"1,250 对 {TARGET}[TEST]({TARGET}) - {GUN}</localized> - 擦过")
    assert shot == Event(
        T, "hit_out", 1250, "Practice Target", "220mm Vulcan AutoCannon II", "Practice Target", "Glances Off"
    )
    assert parse_combat(T, f"0 来自 {TARGET} - 命中") == Event(
        T, "hit_in", 0, "Practice Target", quality="Hits"
    )


@pytest.mark.parametrize(
    ("zh", "en"),
    [
        ("轻轻擦过", "Grazes"),
        ("擦过", "Glances Off"),
        ("命中", "Hits"),
        ("穿透", "Penetrates"),
        ("强力一击", "Smashes"),
        ("致命一击", "Wrecks"),
    ],
)
def test_quality_groups_match_english(zh, en):
    for direction, english in (("对", "to"), ("来自", "from")):
        assert parse_combat(T, f"39 {direction} Hunter - {zh}") == parse_combat(
            T, f"39 {english} Hunter - {en}"
        )


def test_incoming_and_outgoing_misses():
    assert parse_combat(T, f"你的一组{GUN}完全没有打中{TARGET} - {GUN}</localized>") == Event(
        T, "miss_out", 0, "Practice Target", "220mm Vulcan AutoCannon II", quality="Miss"
    )
    assert parse_combat(T, "你的战锤 II完全没有打中目标。") == Event(
        T, "miss_out", 0, "目标", "战锤 II", quality="Miss"
    )
    assert parse_combat(T, f"{TARGET}完全没有打中你") == Event(
        T, "miss_in", 0, "Practice Target", quality="Miss"
    )
    drone = '<localized hint="Acolyte II">侍僧 II*'
    assert parse_combat(T, f"测试的乙的{drone}完全没有击中你 - {drone}</localized>") == Event(
        T, "miss_in", 0, "测试的乙", "侍僧 II", quality="Miss"
    )
    assert parse_combat(T, "Alpha完全没有打中你 - 激光炮").module == "激光炮"


def test_compact_peers_do_not_merge_pilot_and_ship_or_tooltip():
    ship = actor("Test A")
    repair = (
        f"<color=0xffccff66><b>81</b><color=0x77ffffff><font size=10>远程装甲维修量由</font>"
        f"<b><color=0xffffffff>{ship}</b><color=0x77ffffff><font size=10> - "
        '<localized hint="Small Remote Armor Repairer I">小型远程装甲维修器 I*</font>'
    )
    assert parse_combat(T, repair) == Event(T, "armor_in", 81, "Test A", "小型远程装甲维修器 I", "奥格诺级")
    assert "Test A · 奥格诺级" in plain(repair)
    bot = '<localized hint="Light Armor Maintenance Bot II">轻型装甲维护机器人 II*'
    assert parse_combat(T, f"0远程装甲维修量由{actor(bot, bot)} - {bot}") == Event(
        T, "armor_in", 0, "轻型装甲维护机器人 II", "轻型装甲维护机器人 II", "轻型装甲维护机器人 II"
    )
    assert parse_combat(T, f"来自 {ship} 试图跃迁扰频 {actor('你')}") == Event(
        T, "scram_seen", peer="Test A", hull="奥格诺级", target="你"
    )
    assert parse_combat(T, f"{ship} 试图跃迁扰断 你！") == Event(
        T, "point_in", peer="Test A", hull="奥格诺级"
    )
    assert parse_combat(T, f"<b>你</b><b>试图跃迁扰断</b> {ship}") == Event(
        T, "point_out", peer="Test A", hull="奥格诺级"
    )


@pytest.mark.parametrize(
    ("body", "kind", "amount"),
    [
        ("0远程装甲维修量至乙 - M", "armor_out", 0),
        ("200远程装甲维修量由乙 - M", "armor_in", 200),
        ("9远程护盾回充增量至乙 - M", "shield_out", 9),
        ("8远程护盾回充增量由乙 - M", "shield_in", 8),
        ("7远程电容传输至乙 - M", "transfer_out", 7),
        ("6远程电容传输量由乙 - M", "transfer_in", 6),
        ("<color=0xffe57f7f><b>1,000 GJ</b>能量中和乙 - M", "neut_in", 1000),
        ("<color=0xff7fffff>50 GJ能量中和乙 - M", "neut_out", 50),
        ("9 GJ能量中和乙 - M", "neut_other", 9),
        ("-12 GJ被吸取到乙 - M", "drain_in", 12),
        ("+14 GJ被从乙吸取 - M", "drain_out", 14),
        ("-16 GJ被从乙吸取 - M", "drain_other", 16),
        ("乙的M正在干扰你", "ecm_in", 0),
        ("M对乙干扰", "ecm_out", 0),
        ("乙的M令你的目标锁定丢失", "lock_in", 0),
        ("M对乙目标锁定丢失", "lock_out", 0),
    ],
)
def test_support_directions_and_unknowns(body, kind, amount):
    record = parse_record(line(body))
    assert record.event == Event(T, kind, amount, "乙", "M")
    assert bool(record.issue) == kind.endswith("_other")


def test_missing_or_noncombat_messages_do_not_count():
    assert parse_record(line(f"你试图跃迁扰断 {TARGET}", "hint")).event is None
    assert parse_record(line("你试图跃迁扰断")).issue == "未识别反跳"
    assert parse_record(line("12 对 目标 - 未知")).issue == "未识别战斗行"
    assert parse_record(line("6 GJ被从目标")).event is None
    assert parse_record(line("己方 试图跃迁扰断 你们")).event.kind == "point_seen"
    assert parse_record(line("来自 敌人 试图跃迁扰频 你！")).event.kind == "scram_in"
    assert parse_record(line("你试图跃迁扰频 敌人")).event.kind == "scram_out"
    assert parse_record(line("你的 目标锁定丢失 于 敌人")).event.kind == "lock_in"
    assert parse_record(line("电容器当前只有10单位。", "notify")).event is None
    assert parse_record(line(CAP, "notify")).event == Event(
        T, "cap_low", 3.2, module="重型脉冲激光器 II", required=14.5
    )
    assert parse_record(line("跳跃需要1,200单位电荷，而电容器只有12单位。", "notify")).event.required == 1200


@pytest.mark.parametrize(
    ("zh", "en", "category"),
    [
        ("220mm火神自动加农炮 II", "220mm Vulcan AutoCannon II", "炮台"),
        ("小型聚焦集束激光器 II", "Small Focused Beam Laser II", "炮台"),
        ("侍僧 II", "Acolyte II", "无人机"),
        ("加达里海军鞭挞轻型导弹", "Caldari Navy Scourge Light Missile", "导弹"),
        ("鞭挞火箭", "Scourge Rocket", "导弹"),
        ("星爆狂乱鱼雷", "Nova Rage Torpedo", "导弹"),
        ("重型熵能分解者 II", "Heavy Entropic Disintegrator II", "炮台"),
        ("加强型地精灵", "'Augmented' Hobgoblin", "无人机"),
        ("猎人蛛 SW-600-I", "Huntsman SW-600-I", "无人机"),
        ("小型电弧弦投射器 II", "Small Vorton Projector II", "电弧投射器"),
        ("大型EMP立体炸弹 II", "Large EMP Smartbomb II", "立体炸弹"),
        (
            "重型脉冲激光器 II (帝国海军多频晶体 M)",
            "Heavy Pulse Laser II (Imperial Navy Multifrequency M)",
            "炮台",
        ),
        ("鞭挞重型导弹发射器 II", "Scourge Heavy Missile Launcher II", "导弹"),
        ("未知模块", "unknown", "其他"),
    ],
)
def test_chinese_weapon_class_and_damage(zh, en, category):
    assert weapon_class(zh) == category
    assert damage_profile(zh) == damage_profile(en)


def test_index_mixed_language_replay_and_same_second_navigation(tmp_path):
    path = tmp_path / "中文.txt"
    departure = '正在从 <localized hint="基地">Home* 离站进入 <localized hint="起点">Start* 恒星系。'
    rows = [
        line(departure, "None"),
        line(HIT),
        line("从起点跳到错误星系", "notify"),
        line(JUMP, "None"),
        line(f"300 对 {TARGET} - {GUN} - 命中"),
        line("9远程装甲维修量至Beta - M"),
        line("1远程护盾回充增量由Beta - M"),
        line("4远程电容传输量由Beta - M"),
        line("你试图跃迁扰断 Beta"),
        line("11 to Beta - Hits"),
    ]
    path.write_bytes((HEAD + "\r\n".join(rows) + "\r\n" + line("12 来自 测试 - 命中")).encode())
    other = tmp_path / "english.txt"
    other.write_text(
        f"Listener: Beta\nSession Started: {STAMP}\n{line('11 from 测试甲 - Hits')}\n", encoding="utf-8"
    )
    logs, skipped = index_folder(tmp_path)
    entry = next(log for log in logs if log.path == path)
    assert not skipped and len(logs) == 2 and entry.count == 7
    assert entry.categories == {"火力", "给修", "收修", "电容", "电子战"}
    replay = load_files([path, other])
    assert set(replay.tracks) == {"测试甲", "Beta"}
    s = replay.tracks["测试甲"][0]
    assert not s.issues and len(s.events) == s.combat == 7
    assert [(n.origin, n.destination, n.before) for n in s.navigation] == [
        ("", "Start", 0),
        ("Start", "终点", 1),
    ]
    fights = {b.system: b for b in battles_for(replay) if b.pilot == s.pilot}
    assert fights["Start"].label == "跳门至 终点"
    assert Series(replay, fights["Start"]).select().stats[1].total == 50
    assert Series(replay, fights["终点"]).select().stats[0].total == 311


def test_incremental_chinese_utf8_pairing_and_opt_in_room_replay(tmp_path):
    reader, fleet, source, pairs = LiveReader(tmp_path), LiveFleet(), RoomLineSource(), PairBuffer()

    def poll(dt):
        batch = pairs.process(reader.poll(now=T + dt, force_scan=True), dt)
        fleet.apply(batch)
        shared, dropped = source.collect(batch, fleet.sessions)
        assert dropped == 0
        return shared

    path = tmp_path / "zh.txt"
    other = tmp_path / "en.txt"
    path.write_bytes(HEAD.encode()[:-1])
    other.write_bytes(f"Listener: Beta\r\nSession Started: {STAMP}\r\n".encode())
    assert not poll(0) and "测试甲" not in fleet.sessions
    path.write_bytes((HEAD + line(HIT) + "\r\n").encode())
    assert not poll(0.01)
    session = fleet.sessions["测试甲"]
    assert session.combat == 1
    source.select(fleet.sessions, {"测试甲"})
    assert source.selected == {"测试甲"}

    repair = line(f"81远程装甲维修量由{actor('Beta')} - 小型远程装甲维修器 I")
    data = (repair + "\r\n").encode()
    cut = data.index("维".encode()) + 1
    with path.open("ab") as f:
        f.write(data[:cut])
    assert not poll(0.02) and session.combat == 1
    with path.open("ab") as f:
        f.write(data[cut:])
    assert poll(0.03) == [("测试甲", repair)]
    with other.open("ab") as f:
        f.write(
            (line("81 remote armor repaired to 测试甲 - Small Remote Armor Repairer I") + "\r\n").encode()
        )
    assert not poll(0.04)
    assert pairs.pairs == 1 and pairs.timeouts == 0
    assert session.events[-1].peer == "Beta" and session.events[-1].hull == "奥格诺级"

    cap = line(CAP, "notify")
    with path.open("ab") as f:
        for row in [line(JUMP, "None"), line("普通提示", "notify"), line(HIT), line(HIT), cap]:
            f.write((row + "\r\n").encode())
    shared = poll(0.05)
    assert shared == [("测试甲", row) for row in (line(HIT), line(HIT), cap)]
    assert not poll(0.06) and not session.issues and session.combat == 4
    current = snapshot("测试甲", session, Pilot(), T, 10)
    assert current.incoming == 15 and current.alert == "电容不足"
    with RoomRecorder(tmp_path) as writer:
        writer.append([], {})
        writer.append_logs([("peer", "测试甲", repair), *(("peer", *entry) for entry in shared)])
    with RoomRecording(writer.path) as recording:
        review = recording.load_combat()
    assert [text for _, _, text in review.lines] == [repair, line(HIT), line(HIT), cap]
    track = review.replay.tracks["测试甲"][0]
    assert track.events == session.events[1:] and not track.issues and not track.navigation


@pytest.mark.parametrize(
    "body,channel",
    [
        (JUMP, "None"),
        (JUMP, "combat"),
        ("正在从 空间站 离站进入 星系甲 恒星系。", "combat"),
        ("进程切换已在进行中。", "notify"),
        ("普通通知。电容器只有3单位。", "notify"),
        (CAP, "hint"),
        (HIT, "chat"),
    ],
)
def test_chinese_private_lines_are_not_shareable(body, channel):
    with pytest.raises(ValueError):
        validate_line(line(body, channel))


def test_mixed_room_demo_keeps_all_events_and_visible_names():
    original, *_ = scenario()
    mixed, *_ = scenario(mixed=True)
    for before, after in zip(original, mixed, strict=True):
        for (uid, who, en), (other, pilot, line) in zip(before, after, strict=True):
            assert (uid, who) == (other, pilot)
            if uid not in ("1", "2"):
                assert en == line
                continue
            assert "<localized" in line
            event = validate_line(en).event
            localized = validate_line(line).event
            if uid == "2":
                assert weapon_class(event.module) == weapon_class(localized.module)
                assert damage_profile(event.module) == damage_profile(localized.module)
                event = replace(event, module=ITEMS_ZH[event.module], hull=ITEMS_ZH[event.hull])
            assert localized == event
