"""Read models for the pilot inspector. Tables are derived from a single snapshot."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from .damage import group_damage
from .diagnostics import percentile
from .efficiency import normalized_module
from .engine import HISTORY, Snapshot
from .events import (
    CAP_LABELS,
    CAP_WEIGHTS,
    DAMAGE,
    DIRECTIONS,
    EW_KINDS,
    QUALITY,
    REPAIRS_IN,
    REPAIRS_OUT,
    Event,
    utc,
    weapon_class,
)
from .modules import CAP_MODULES, EW_MODULES
from .profiles import MODES, Pilot
from .style import AMBER, AQUA, BLUE, LILAC, MUTED, PINK, RED, WHITE, age, fmt, rate, total_text
from .type_chart import TYPE_ACTIONS, TYPE_HINT, profile_color

TYPE_VIEW = 7


@dataclass(slots=True)
class Detail:
    headers: list[tuple[str, int]]
    rows: list[list] = field(default_factory=list)
    title: str = ""
    note: str = ""
    empty: str = "此窗口未见相关记录"
    series: list[tuple[str, str, list]] = field(default_factory=list)
    series_label: str = ""
    facts: list[tuple[str, str, str]] = field(default_factory=list)
    numeric: tuple[int, ...] = ()
    module_rows: dict[int, tuple[str, str]] = field(default_factory=dict)


def round_text(value: float | None, unit: str = "") -> str:
    return "待下轮" if value is None else rate(value, 2) + unit


def capacitor(s: Snapshot, a: Pilot):
    d = Detail(
        [("事件", 15), ("来源 / 目标", 22), ("模块", 29), ("最近 GJ", 13), ("GJ/s", 10), ("距今", 11)],
        title="外部净电  ·  GJ/s",
        numeric=(3, 4, 5),
    )
    d.series = [
        ("净电", AQUA, s.series(CAP_WEIGHTS, 60, s.width)),
        ("流出", RED, s.series({"neut_in": -1, "drain_in": -1}, 60, s.width)),
    ]
    source = s.module_events()
    has_modules = any(e.kind in CAP_MODULES for e in source)
    if has_modules:
        d.headers.append(("估算效率", 15))
        d.numeric += (6,)
    groups = defaultdict(list)
    for e in source:
        if e.kind in CAP_LABELS:
            groups[e.kind, e.who, normalized_module(e.module)].append(e)
    for (kind, peer, _), events in sorted(
        groups.items(), key=lambda item: (list(CAP_LABELS).index(item[0][0]), -item[1][-1].at)
    ):
        mod = events[0].module.strip()
        last = events[-1]
        color = {1: AQUA, -1: RED, 0: BLUE}[CAP_WEIGHTS.get(kind, 0)]
        if kind == "neut_out":
            color = PINK
        elif kind.endswith("_other"):
            color = AMBER
        speed = (
            round_text(s.round_rate(last))
            if kind in ("neut_in", "neut_out")
            else rate(sum(e.amount for e in events) / s.width)
        )
        d.rows.append(
            [
                ("被毁电" if kind == "neut_in" else CAP_LABELS[kind], color),
                peer,
                mod or "—",
                rate(last.amount),
                (speed, color),
                f"{s.now - last.at}s",
            ]
        )
        if has_modules:
            efficiency = "—"
            if kind in CAP_MODULES:
                d.module_rows[len(d.rows) - 1] = (kind, mod)
                if s.now - last.at < s.width:
                    efficiency = s.session.peaks_for(kind).measure(events, s.now).efficiency
            d.rows[-1].append((efficiency, color))
    warning = next((e for e in reversed(s.history()) if e.kind == "cap_low"), None)
    if warning:
        d.rows.append(
            [
                ("电容不足", RED),
                "当时剩余",
                warning.module,
                fmt(warning.amount),
                "—",
                f"{s.now - warning.at}s",
            ]
        )
        if has_modules:
            d.rows[-1].append("—")
    fit = a.fit
    if fit and fit.peak_rate is not None and fit.expense(a.mode) is not None:
        d.note = f"峰值回电 {fmt(fit.peak_rate)}   −   {MODES[a.mode]}耗电 {fmt(fit.expense(a.mode))}   +   外部净电 ({fmt(s.net, True)})   =   余量 {fmt(s.margin, True)} GJ/s"
    else:
        d.note = "余量估算需填写峰值回电与当前模式耗电。对外中和、对外传电不计入净电。"
    if warning:
        d.note += f"     {age(s.now - warning.at)}剩余 {fmt(warning.amount)}，所需 {fmt(warning.required)} GJ"
    summary = [
        f"{name}轮均 {round_text(speed, ' GJ/s')}（近 {s.width} 秒 {use.actual:,g} GJ，效率 {use.efficiency}）"
        for name, speed, use in (("毁电", s.neut_out, s.neut_use), ("被毁电", s.neut_in, s.in_neut_use))
        if use.attempts or speed != 0
    ]
    if summary:
        summary.append("毁电按上一轮总量除以两轮开始的间隔，其余速率按窗口计算。")
    if has_modules:
        summary.append("双击模块查看各对象和舰型")
    d.note = "    ·    ".join([*summary, d.note])
    return d


def electronic(s: Snapshot, seen: bool):
    d = Detail(
        [("时间 UTC", 15), ("方向", 10), ("事件", 16), ("来源", 25), ("目标", 23), ("距今", 11)],
        title="电子战记录  ·  近 5 分钟",
        empty="近 5 分钟未见所选方向的事件",
        numeric=(0, 5),
    )
    events = [e for e in s.history(HISTORY) if e.kind in EW_KINDS]
    counts = Counter(e.direction for e in events)
    d.facts = [
        ("我受到", str(counts["in"]), AMBER),
        ("我施加", str(counts["out"]), BLUE),
        ("旁观", str(counts["seen"]), MUTED),
    ]
    for e in reversed(events):
        if e.direction == "seen" and not seen:
            continue
        c = {"in": AMBER, "out": BLUE, "seen": MUTED}[e.direction]
        src = "我" if e.direction == "out" else e.who
        dst = "我" if e.direction == "in" else e.target if e.direction == "seen" else e.who
        if e.kind in EW_MODULES:
            d.module_rows[len(d.rows)] = (e.kind, e.module)
        d.rows.append([utc(e.at), (DIRECTIONS[e.direction], c), e.ewar, src, dst, f"{s.now - e.at}s"])
    d.note = (
        "双击个人事件按模块查看对象和次数。长反、短反只记录尝试。网子、标记、感应抑阻和武器扰断暂未支持。"
    )
    return d


def repairs(s: Snapshot, a: Pilot, *, incoming=False):
    side = "in" if incoming else "out"
    kinds = REPAIRS_IN if incoming else REPAIRS_OUT
    title = "收到遥修" if incoming else "对外遥修"
    d = Detail(
        [
            ("来源" if incoming else "目标", 22),
            ("类型", 8),
            ("模块", 26),
            ("次数 / 零修", 13),
            ("HP/s", 9),
            ("同类最高 HP", 12),
            ("有效率", 10),
        ],
        title=title + "  ·  轮均 HP/s",
        series_label="最近完整一轮",
        numeric=(3, 4, 5, 6),
    )
    d.series = [
        ("甲修", AQUA, s.series({"armor_" + side: 1}, 60, s.width)),
        ("盾修", BLUE, s.series({"shield_" + side: 1}, 60, s.width)),
    ]
    by_module = defaultdict(list)
    for e in s.module_events():
        if e.kind in kinds:
            by_module[e.who, e.kind, normalized_module(e.module)].append(e)
    for (peer, kind, _), records in sorted(
        by_module.items(), key=lambda pair: -sum(e.amount for e in pair[1])
    ):
        mod = records[0].module.strip()
        window = records if s.now - records[-1].at < s.width else ()
        use = s.session.peaks_for(kind).measure(window, s.now)
        d.module_rows[len(d.rows)] = (kind, mod)
        d.rows.append(
            [
                peer,
                ("甲修", AQUA) if kind.startswith("armor_") else ("盾修", BLUE),
                mod or "未知模块",
                f"{use.attempts} / {use.zeros}",
                round_text(s.round_rate(records[-1])),
                rate(use.possible / use.attempts if use.possible else None),
                (use.efficiency, AQUA if use.percent is not None else MUTED),
            ]
        )
    speed = s.rep_in if incoming else s.rep_out
    d.note = (
        f"{'收修' if incoming else '给修'}轮均 {round_text(speed, ' HP/s')}    ·    "
        f"上一轮总量除以两轮开始的间隔。次数和效率取近 {s.width} 秒。"
    )
    if incoming:
        d.note += "双击模块查看来源、舰型、修量和效率。按来源、舰型、模块分别取单次峰值。"
        return d
    d.note += f"双击模块查看目标、舰型和修量。{s.repair_use.description}"
    if a.fit and (a.fit.repairs or a.fit.repair_rate is not None):
        groups = a.fit.repairs
        hp = a.fit.repair_rate
        cost = sum(g.cost for g in groups) if groups and all(g.cost is not None for g in groups) else None
        d.note += f"      配装理论合计 {fmt(hp)} HP/s，耗电 {fmt(cost)} GJ/s"
    else:
        d.note += "      同角色、同会话、同类模块分别取峰值。"
    return d


def accuracy(events: list[Event]):
    eligible = [e for e in events if weapon_class(e.module) in ("炮台", "无人机")]
    if not eligible:
        return "—"
    return f"{100 * sum(e.quality != 'Miss' for e in eligible) / len(eligible):.1f}%"


def damage(s: Snapshot, a: Pilot, view: int):
    d = Detail(
        [
            ("目标" if view == 0 else "武器" if view == 1 else "来源", 33),
            ("伤害", 15),
            ("DPS", 13),
            ("命中", 11),
            ("未命中", 12),
            ("可比命中率", 16),
        ],
        title="火力  ·  DPS",
        numeric=(1, 2, 3, 4, 5),
    )
    if view != TYPE_VIEW:
        d.series = [
            ("输出", BLUE, s.series({"hit_out": 1}, 60, s.width)),
            ("承伤", RED, s.series({"hit_in": 1}, 60, s.width)),
        ]
    if view in (5, 6, TYPE_VIEW):
        incoming = view != 5
        types = view == TYPE_VIEW
        d.headers[0] = ("命中属性与比例" if types else "武器类别", 33)
        if types:
            d.headers[1] = ("伤害 HP", 15)
        d.headers[-1] = ("伤害占比", 16)
        for g in group_damage(s.events, "type" if types else "class", incoming=incoming):
            d.rows.append(
                [
                    (g.name, profile_color(g.name)) if types else g.name,
                    total_text(g.total) if types else fmt(g.total, digits=0),
                    (rate(g.total / s.width), RED if incoming else BLUE),
                    str(g.hits),
                    str(g.misses),
                    g.share(s.sums["hit_in" if incoming else "hit_out"]),
                ]
            )
        if types:
            d.title = "承伤类型"
            d.note = f"近 {s.width} 秒承伤 {fmt(s.incoming)} DPS    ·    {TYPE_ACTIONS}{TYPE_HINT}"
            return d
        if incoming:
            d.note = (
                f"承伤 {fmt(s.incoming)} DPS    ·    被毁电轮均 {round_text(s.neut_in, ' GJ/s')}"
                f"（近 {s.width} 秒 {s.in_neut_use.actual:g} GJ）    ·    对方毁电效率 {s.in_neut_use.efficiency}"
                "    ·    双击分类查看攻击者、舰型和伤害。"
            )
            return d
        d.note = (
            f"输出 {fmt(s.dps)} DPS    ·    对外毁电轮均 {round_text(s.neut_out, ' GJ/s')}"
            f"（近 {s.width} 秒 {s.neut_use.actual:g} GJ）"
            f"    ·    估计毁电效率 {s.neut_use.efficiency}    ·    双击分类查看目标、舰型和伤害。"
        )
        return d
    groups = defaultdict(list)
    for e in s.events:
        if e.kind not in DAMAGE or (view == 4) != (e.direction == "in"):
            continue
        if view == 0 or view == 4:
            key = e.peer
        elif view == 1:
            key = e.module or "未知武器"
        elif view == 2:
            key = {"无人机": "无人机", "炮台": "主武器", "导弹": "主武器", "电弧投射器": "主武器"}.get(
                weapon_class(e.module), "其他"
            )
        else:
            key = QUALITY.get(e.quality, e.quality)
        groups[key].append(e)
    if view == 2:
        d.headers = [
            ("分组", 21),
            ("伤害", 16),
            ("DPS", 13),
            ("纸面 DPS", 16),
            ("兑现率", 16),
            ("可比命中率", 18),
        ]
    if view == 3:
        d.headers = [("命中质量", 26), ("次数", 18), ("占比", 18), ("伤害", 19), ("DPS", 19)]
    count = sum(map(len, groups.values()))
    fit = a.fit
    for key, events in sorted(groups.items(), key=lambda v: -sum(e.amount for e in v[1])):
        total = sum(e.amount for e in events)
        hits = sum(e.quality != "Miss" for e in events)
        if view == 3:
            d.rows.append(
                [
                    key,
                    str(len(events)),
                    f"{len(events) / count * 100:.1f}%",
                    fmt(total, digits=0),
                    rate(total / s.width),
                ]
            )
        elif view == 2:
            paper = ({"无人机": fit.drone_dps, "主武器": fit.guns}.get(key)) if fit else None
            pct = f"{100 * total / s.width / paper:.1f}%" if paper and s.coverage >= s.width else "—"
            d.rows.append(
                [
                    key,
                    fmt(total, digits=0),
                    rate(total / s.width),
                    rate(paper),
                    (pct, LILAC),
                    accuracy(events),
                ]
            )
        else:
            if view in (0, 4):
                hulls = list(dict.fromkeys(e.hull for e in events if e.hull))
                if hulls:
                    key += " · " + "/".join(hulls)
            d.rows.append(
                [
                    key,
                    fmt(total, digits=0),
                    (rate(total / s.width), RED if view == 4 else BLUE),
                    str(hits),
                    str(len(events) - hits),
                    accuracy(events),
                ]
            )
    d.note = "可比命中率仅计可识别的炮台与无人机记录。兑现率包含抗性、停火、换弹和飞行时间的影响。"
    if view in (1, 3):
        d.note = "双击一行查看目标、舰型和伤害。    " + d.note
    return d


def diagnostics(s: Snapshot, live: bool):
    d = Detail([("监控项", 26), ("状态", 74)], title="日志健康")
    session = s.session
    if not session:
        d.empty = "等待含有“收听者”或 Listener 的角色日志"
        return d
    d.facts = [
        ("已读行", str(session.lines), WHITE),
        ("战斗行", str(session.combat), BLUE),
        ("异常记录", str(sum(session.issues.values())), AMBER if session.issues else AQUA),
    ]
    delay = session.last_file_delay
    d.rows = [
        ["角色", session.pilot],
        ["当前文件", session.path.name],
        ["会话开始 UTC", utc(session.header.start, "%Y.%m.%d %H:%M:%S")],
        ["最近记录 UTC", utc(s.last, "%Y.%m.%d %H:%M:%S") if s.last else "等待写入"],
        ["读取状态", session.error or s.reason or ("实时增量" if live else "历史回放，统计为整份文件")],
        ["两窗口覆盖", f"{min(2 * s.width, s.coverage)} / {s.width * 2} 秒" if s.enabled else "—"],
    ]
    if live:
        d.rows.insert(
            2,
            [
                "日志时间至读到",
                f"{delay:.2f} 秒（含客户端写盘与整秒时间戳误差）" if delay is not None else "等待新写入",
            ],
        )
        if session.read_delays:
            samples = session.read_delays
            d.rows.insert(
                3,
                [
                    "近次读取延迟",
                    f"中位 {percentile(samples, 0.50):.2f} 秒    P95 {percentile(samples, 0.95):.2f} 秒    共 {len(samples)} 批",
                ],
            )
    if session.partial:
        d.rows.append(["启动处理", "从文件尾部载入最近记录，计数不含较早行"])
    d.rows += [[key, (str(n), AMBER)] for key, n in session.issues.items() if n]
    d.note = (
        "只读简体中文和英文 Gamelogs。超过 2 分钟无写入时标记静默，不据此判断是否在线。"
        if live
        else "回放使用日志 UTC 时间。实战提示关闭。文件总数值与时间窗口统计相互独立。"
    )
    return d
