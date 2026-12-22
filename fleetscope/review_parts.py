"""Battle picker, metric keys, precise time inputs and per-interval detail tables."""

from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QValidator
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from .battles import Battle, interval_text
from .damage import damage_peers, group_damage
from .damage_types import damage_profile, profile_label
from .dialogs import standard
from .efficiency import ModuleUse
from .events import CAP_WEIGHTS, DIRECTIONS, EW_KINDS, REPAIRS_IN, REPAIRS_OUT, utc
from .inspector import Combo
from .modules import CAP_MODULES, EFFECTS, EW_MODULES, ModuleGroup
from .neutralizers import IN_NEUT_HINT, NEUT_HINT
from .rounds import ROUND_KINDS, mean_rate
from .style import (
    AA,
    AMBER,
    AQUA,
    BASE,
    BLUE,
    CENTER,
    DIM,
    EDGE,
    LIFT,
    LILAC,
    MUTED,
    NONE,
    NUM,
    RIGHT,
    WHITE,
    button,
    drawtext,
    fmt,
    font,
    label,
    line,
    pen,
    rate,
    tone,
    total_text,
)
from .trend_chart import PALETTE, WEAPON_COLORS, DamageChart, clock
from .trends import CAP_LANES, IN_NEUT, NAMES, NET, NEUT, ROUND_LANES, UNITS, Interval, Series
from .type_chart import TYPE_ACTIONS, TYPE_COLORS, TYPE_HINT, TypeButton, TypeChart, profile_color

ROUND_HINT = "同轮实际量除以到下一轮开始的秒数。末轮只计总量和次数，未见完整轮时速率留空。"


class BattleRows(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.host = parent

    def sizeHint(self, option, index):
        return QSize(170, 77)

    def paint(self, p, opt, index):
        if index.row() >= len(self.host.shown):
            return
        f: Battle = self.host.shown[index.row()]
        chosen = opt.state & QStyle.StateFlag.State_Selected
        hover = opt.state & QStyle.StateFlag.State_MouseOver
        box = QRectF(opt.rect).adjusted(2, 2, -3, -2)
        p.save()
        try:
            p.setRenderHint(AA)
            p.setPen(pen("#28695f") if chosen else NONE)
            p.setBrush(QColor("#123334" if chosen else LIFT if hover else BASE))
            p.drawRoundedRect(box, 6, 6)
            if chosen:
                p.setPen(NONE)
                p.setBrush(QColor(AQUA))
                p.drawRoundedRect(QRectF(box.x() + 1, box.y() + 10, 3, box.height() - 20), 1.5, 1.5)
            x, y, w = box.x() + 12, box.y() + 5, box.width() - 22
            color = {"交火": BLUE, "后勤": AQUA, "其他": LILAC}[f.kind]
            drawtext(p, QRectF(x, y, w - 48, 22), self.host.alias(f.pilot), WHITE, 14, True)
            badge = QRectF(x + w - 38, y + 2, 38, 19)
            p.setPen(NONE)
            p.setBrush(tone(color, 25))
            p.drawRoundedRect(badge, 4, 4)
            drawtext(p, badge, f.kind, color, 11, True, CENTER)
            drawtext(
                p,
                QRectF(x, y + 22, w - 55, 20),
                utc(f.start, "%m.%d   %H:%M:%S"),
                AQUA if chosen else MUTED,
                13,
                True,
                family=NUM,
            )
            drawtext(p, QRectF(x + w - 63, y + 22, 63, 20), clock(f.duration), WHITE, 13, True, RIGHT, NUM)
            txt = (f.system or "未知星系") + "    ·    " + f.cause
            drawtext(p, QRectF(x, y + 43, w, 19), txt, MUTED if chosen else "#8097ab", 12)
        finally:
            p.restore()


class Metric(QAbstractButton):
    def __init__(self, lane):
        super().__init__()
        self.lane = lane
        self.value = None
        self.setCheckable(True)
        self.setChecked(True)
        self.setFixedHeight(92)
        self.setMinimumWidth(92)
        self.setAccessibleName(NAMES[lane] + "曲线")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.efficiency = "—"
        text = ("伤害分类", "伤害分类", "收修模块", "给修模块", "电容模块", "毁电明细", "来袭模块")[lane]
        tip = (
            f"按武器类别、具体武器或命中质量拆分{NAMES[lane]}"
            if lane < 2
            else f"查看{NAMES[lane]}模块，双击模块查看角色、舰型与效率"
        )
        self.more = button(text, tip=tip)
        self.more.setParent(self)
        self.more.setAccessibleName(NAMES[lane] + " · " + text)
        self.more.setFont(font(11, True))
        self.full_label = text
        self.more.setFixedSize(58, 22)
        self.more.setStyleSheet(
            "QPushButton {padding:0; min-height:0; border:1px solid #304254; border-radius:4px;"
            f"background:#162433; color:{PALETTE[lane]};}}"
            "QPushButton:hover, QPushButton:focus {background:#24394b; border-color:#638199;}"
        )
        self.types = TypeButton(self) if lane == 1 else None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        small = self.width() < (121 if len(NAMES[self.lane]) == 3 else 108)
        self.more.setText(("分类" if self.lane < 2 else "模块") if small else self.full_label)
        self.more.setFixedWidth(36 if small else 58)
        self.more.move(self.width() - self.more.width() - (12 if self.width() >= 145 else 7), 7)
        if self.types:
            x = 13 if self.width() >= 145 else 7
            self.types.setGeometry(x, 68, self.width() - 2 * x, 19)

    def sizeHint(self):
        return QSize(130, 92)

    def assign(self, series: Series, view: Interval):
        v = self.value = view.stats[self.lane]
        unit = " GJ" if self.lane in CAP_LANES else " HP"
        tip = f"{NAMES[self.lane]}   {total_text(v.total)}{unit}\n"
        if self.lane in ROUND_LANES:
            tip += f"轮均   {fmt(v.mean, digits=2)} {UNITS[self.lane]}   ·   覆盖 {v.covered} 秒\n"
            tip += ROUND_HINT + "\n"
            peak = "轮均峰值"
        else:
            tip += f"区间平均   {fmt(v.mean)} {UNITS[self.lane]}\n"
            peak = f"{view.window} 秒平滑峰值"
        if v.covered:
            tip += (
                f"{peak}   {fmt(v.peak, digits=2)} {UNITS[self.lane]}   "
                f"{utc(series.fight.start + v.peak_offset)} UTC\n"
            )
        if self.lane in (0, 1) and v.total:
            totals = series.damage_totals(view.start, view.end, incoming=self.lane == 1)
            for name, hp in sorted(totals.items(), key=lambda pair: -pair[1]):
                if hp > 0:
                    tip += f"{name}   {total_text(hp)} HP   ·   {100 * hp / v.total:.1f}%\n"
        if self.types:
            self.types.assign(view.damage_types, view.duration)
            tip += "点击底部直方图查看伤害类型。\n"
        if self.lane == NET:
            tip += "只含传入与主动吸回，扣除被吸与受中和。峰值按绝对值选取。\n"
        if self.lane == NEUT:
            self.efficiency = view.neut_use.efficiency
            tip += view.neut_use.description + "\n" + NEUT_HINT + "\n"
        if self.lane == IN_NEUT:
            self.efficiency = view.in_neut_use.efficiency
            tip += view.in_neut_use.description + "\n" + IN_NEUT_HINT + "\n"
        if self.lane == 2:
            self.efficiency = view.received_use.efficiency
            tip += "从其他角色收到的远程装甲维修与护盾回充。按来源、舰型、甲盾和模块分别估算效率。\n"
        if self.lane == 3:
            self.efficiency = view.repair_use.efficiency
            tip += (
                view.repair_use.description + "\n同一角色和会话按甲盾、模块分别取截至区间末的最高单次修量。\n"
            )
        self.setToolTip(tip + "点击显示或隐藏曲线")
        self.update()

    def paintEvent(self, event):
        if self.value is None:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            active = self.isChecked()
            c = PALETTE[self.lane] if active else DIM
            r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
            p.setPen(pen(c if self.underMouse() or self.hasFocus() else EDGE))
            p.setBrush(QColor(LIFT if self.underMouse() else BASE))
            p.drawRoundedRect(r, 7, 7)
            x = 13 if r.width() >= 143 else 7
            inner = self.width() - 2 * x
            title = NAMES[self.lane] + ("轮均" if self.lane in ROUND_LANES else "均值")
            available = self.more.x() - x - 3
            drawtext(
                p,
                QRectF(x, 7, available, 22),
                title if available >= 12 * len(title) + 2 else NAMES[self.lane],
                MUTED if active else DIM,
                12,
                True,
            )
            number = rate(self.value.mean, 2 if self.lane in ROUND_LANES else 1)
            if self.lane == NET and self.value.mean > 0.05:
                number = "+" + number
            px = 25 if inner >= 145 else 22 if inner >= 122 else 19
            while px > 15:
                p.setFont(font(px, True, NUM))
                if p.fontMetrics().horizontalAdvance(number) <= inner - 36:
                    break
                px -= 1
            compact = self.efficiency != "—" or self.types is not None
            y = 49 if compact else 60
            drawtext(
                p,
                QRectF(x, 26, inner - 31, 26 if compact else 34),
                number,
                c,
                min(px, 21) if compact else px,
                True,
                family=NUM,
            )
            drawtext(
                p, QRectF(x, 27 if compact else 32, inner, 28), UNITS[self.lane], MUTED, 11, False, RIGHT, NUM
            )
            drawtext(p, QRectF(x, y, 30, 21), "总量", DIM, 11)
            amount = total_text(self.value.total)
            if len(amount) * 7.4 > inner - 28:
                amount = rate(self.value.total)
            drawtext(
                p, QRectF(x + 28, y, inner - 28, 21), amount, WHITE if active else DIM, 13, True, RIGHT, NUM
            )
            if self.efficiency != "—":
                drawtext(p, QRectF(x, 67, inner, 19), "估算效率" if inner >= 110 else "效率", MUTED, 11)
                drawtext(p, QRectF(x, 67, inner, 19), self.efficiency, c, 12, True, RIGHT)
        finally:
            p.end()


class Seconds(QSpinBox):
    def __init__(self, title, minimum=0, maximum=86400, suffix="", width=86):
        super().__init__()
        self.setRange(minimum, maximum)
        self.setFixedWidth(width)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSuffix(suffix)
        self.setAccessibleName(title)
        self.setToolTip(title)
        self.setFont(font(13, True, NUM if not suffix else "Microsoft YaHei UI"))
        self.setStyleSheet("""
            QSpinBox {padding:3px 4px;min-height:22px;}
            QSpinBox::up-button, QSpinBox::down-button {width:17px; background:#1c2b3a; border:0;}
            QSpinBox::up-button {subcontrol-position:top right;border-top-right-radius:4px;}
            QSpinBox::down-button {subcontrol-position:bottom right;border-bottom-right-radius:4px;}
            QSpinBox::up-button:hover,QSpinBox::down-button:hover {background:#315161;}
            QSpinBox::up-arrow,QSpinBox::down-arrow {image:none;}
        """)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            x = self.width() - 9.5
            for sign in (-1, 1):
                y = self.height() * (0.28 if sign == -1 else 0.72)
                enabled = self.value() < self.maximum() if sign < 0 else self.value() > self.minimum()
                p.setPen(pen(MUTED if enabled else DIM, 1.3))
                for direction in (-1, 1):
                    p.drawLine(QPointF(x + direction * 3, y - sign * 1.3), QPointF(x, y + sign * 1.3))
        finally:
            p.end()

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class Offset(Seconds):
    def textFromValue(self, value):
        return clock(value)

    def valueFromText(self, text):
        total = 0
        for number in text.split(":"):
            total = total * 60 + int(number or 0)
        return total

    def validate(self, text, pos):
        parts = text.split(":")
        if len(parts) > 3 or any(
            not part.isascii() or not part.isdecimal() or len(part) > 7 for part in parts if part
        ):
            state = QValidator.State.Invalid
        elif any(not part for part in parts) or any(int(p) >= 60 for p in parts[1:]):
            state = QValidator.State.Intermediate
        elif self.minimum() <= self.valueFromText(text) <= self.maximum():
            state = QValidator.State.Acceptable
        else:
            state = QValidator.State.Intermediate
        return state, text, pos


class InfoHeading(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(175, 52)
        self.title, self.subtitle = "", ""
        self.entire = True

    def assign(self, name, fight: Battle, combined):
        self.title = (fight.system or "未知星系") + "   /   " + name
        if combined:
            self.title += f"   ·   同时段 {combined} 人合计"
        self.whole = interval_text(fight.start, fight.end, True) + " UTC"
        self.show_range(self.whole, True)

    def show_range(self, text, entire):
        self.entire = entire
        self.subtitle = text
        self.setToolTip(self.title + "\n整场   " + self.whole + ("" if entire else "\n选区   " + text))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            drawtext(p, QRectF(0, 0, self.width(), 28), self.title, WHITE, 19, True)
            color = MUTED if self.entire else AQUA
            drawtext(p, QRectF(0, 28, 32, 23), "整场" if self.entire else "选区", color, 12, True)
            drawtext(p, QRectF(34, 28, self.width() - 34, 23), self.subtitle, color, 13, False, family=NUM)
        finally:
            p.end()


class ShareDelegate(QStyledItemDelegate):
    """Show the share alongside the number without adding a widget to every row."""

    def paint(self, painter, option, index):
        fraction = index.data(Qt.ItemDataRole.UserRole)
        if fraction is None:
            return super().paint(painter, option, index)
        painter.save()
        try:
            r = QRectF(option.rect).adjusted(9, 0, -9, 0)
            if option.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(option.rect, QColor("#1c3a3e"))
            painter.setRenderHint(AA)
            bar = QRectF(r.left(), r.center().y() - 3, r.width() - 57, 6)
            painter.setPen(NONE)
            painter.setBrush(QColor(EDGE))
            painter.drawRoundedRect(bar, 3, 3)
            color = index.data(Qt.ItemDataRole.ForegroundRole).color()
            if fraction:
                bar.setWidth(max(1, bar.width() * fraction))
                painter.setBrush(color)
                painter.drawRoundedRect(bar, 3, 3)
            drawtext(painter, r, index.data(), color, 13, True, RIGHT, NUM)
        finally:
            painter.restore()


def detail_grid():
    grid = QTableWidget()
    grid.setItemDelegate(ShareDelegate(grid))
    grid.setMinimumHeight(104)
    grid.setAlternatingRowColors(True)
    grid.setShowGrid(False)
    grid.setWordWrap(False)
    grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(36)
    return grid


class PeerDialog(QDialog):
    """Fixed UTC interval, optional listener selector and a read-only table."""

    def setup(self, title, name, first, last, members, alias, pilot_label, hint, back_text, *, accent=None):
        self.duration = last - first + 1
        self.setMinimumSize(720, 320)
        root, top = standard(self, title, 916, 420)
        top.addWidget(label(interval_text(first, last, True) + f" UTC    ·    {self.duration} 秒", MUTED))
        heading = QHBoxLayout()
        category = label(name, accent or self.color, 16, True)
        category.setWordWrap(True)
        heading.addWidget(category, 1)
        self.pilot = None
        if len(members) > 1:
            self.pilot = Combo(width=195)
            self.pilot.setAccessibleName(pilot_label)
            self.pilot.addItem("全部角色", None)
            for pilot in members:
                self.pilot.addItem(alias(pilot), pilot)
            self.pilot.currentIndexChanged.connect(self.update_rows)
            heading.addWidget(label(self.pilot.accessibleName(), MUTED))
            heading.addWidget(self.pilot)
        else:
            current = alias(next(iter(members)))
            heading.addWidget(label("当前角色", MUTED))
            pilot_name = label("", WHITE, 13, True)
            pilot_name.setText(pilot_name.fontMetrics().elidedText(current, Qt.TextElideMode.ElideRight, 240))
            pilot_name.setToolTip(current)
            heading.addWidget(pilot_name)
        root.addLayout(heading)
        self.info = label("", WHITE, 13, True)
        root.addWidget(self.info)
        self.grid = detail_grid()
        self.grid.setAccessibleName(title)
        root.addWidget(self.grid, 1)
        root.addWidget(line())
        bottom = QHBoxLayout()
        note = label(hint, MUTED, 12)
        note.setWordWrap(True)
        bottom.addWidget(note, 1)
        back = button(back_text, kind="primary")
        back.clicked.connect(self.accept)
        bottom.addWidget(back)
        root.addLayout(bottom)

    def current_pilot(self):
        if self.pilot:
            self.pilot.setToolTip(self.pilot.currentText())
            return self.pilot.currentData()
        return None


class DamagePeers(PeerDialog):
    """A fixed selection and damage bucket, with an optional per-listener filter."""

    def __init__(self, members, first, last, by, name, incoming, parent, alias=str):
        super().__init__(parent)
        self.by, self.name, self.incoming = by, name, incoming
        self.members = {
            pilot: [e for e in events if first <= e.at <= last] for pilot, events in members.items()
        }
        title = "承伤来源" if incoming else "输出目标"
        part = by == "element"
        self.color = TYPE_COLORS[name] if part else PALETTE[int(incoming)]
        hint = "按角色与舰型分别汇总，占比以当前分类伤害为准。日志未提供舰型的记录单列。"
        if part:
            hint = "只计入该柱的 HP，合计已含估算部分。一次混合命中可能关联多个属性，命中数不能跨柱相加。"
        self.setup(
            title + "明细",
            name,
            first,
            last,
            members,
            alias,
            "承伤角色" if incoming else "输出角色",
            hint,
            "返回直方图" if part else "返回分类",
            accent=profile_color(name) if by == "type" else WEAPON_COLORS.get(name),
        )
        self.grid.setColumnCount(7)
        who = ["攻击者", "攻击者舰型"] if incoming else ["目标角色", "目标舰型"]
        fields = ["关联命中", "其中估算 HP", "合计 HP"] if part else ["命中", "未命中", "伤害 HP"]
        self.grid.setHorizontalHeaderLabels([*who, *fields, "均值 DPS", "柱内占比" if part else "分类占比"])
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate((78, 104, 105, 90, 130) if part else (62, 72, 105, 90, 146), 2):
            self.grid.setColumnWidth(i, width)
        self.update_rows()

    def update_rows(self):
        pilot = self.current_pilot()
        events = (e for key, batch in self.members.items() if pilot is None or key == pilot for e in batch)
        rows = damage_peers(events, self.by, self.name, incoming=self.incoming)
        total = sum(g.total for g in rows)
        hits = sum(g.hits for g in rows)
        misses = sum(g.misses for g in rows)
        estimated = sum(g.estimated for g in rows)
        detail = (
            f"含估算 {total_text(estimated)} HP   ·   关联命中 {hits:,}"
            if self.by == "element"
            else f"命中 {hits:,}   未命中 {misses:,}"
        )
        self.info.setText(
            f"{total_text(total)} HP   ·   {fmt(total / self.duration)} DPS   ·   {detail}"
            if rows
            else "此角色在选区内没有该分类的记录"
        )
        self.grid.setRowCount(len(rows))
        for i, g in enumerate(rows):
            values = (
                g.name,
                g.hull or "未记录",
                f"{g.hits:,}",
                total_text(g.estimated) if self.by == "element" else f"{g.misses:,}",
                total_text(g.total),
                fmt(g.total / self.duration),
                g.share(total),
            )
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if j >= 2:
                    cell.setTextAlignment(CENTER)
                if j >= 4:
                    cell.setForeground(QColor(self.color))
                elif j == 1 and not g.hull:
                    cell.setForeground(QColor(DIM))
                if j == 6 and total:
                    cell.setData(Qt.ItemDataRole.UserRole, g.total / total)
                self.grid.setItem(i, j, cell)
        self.grid.scrollToTop()


def efficiency_hint(kind):
    if kind == "neut_in":
        return IN_NEUT_HINT
    if kind.endswith("_in"):
        return "按同会话的来源、舰型和模块分别估算。基准取截至区间末的单次峰值乘以次数，含零量。"
    return NEUT_HINT


def reference_text(use):
    return total_text(use.possible) if use.percent is not None else "—"


class ModulePeers(PeerDialog):
    """Swap a module row to its ships, or a counterpart row to its modules."""

    def __init__(self, group: ModuleGroup, first, last, parent, alias=str, *, net=False, live=False):
        super().__init__(parent)
        self.group = group
        self.net = net
        kind = group.first.kind
        self.incoming = kind.endswith("_in")
        self.ewar = kind in EW_MODULES
        self.by_round = kind in ROUND_KINDS and not net
        self.unit = "HP" if kind in REPAIRS_IN | REPAIRS_OUT else "GJ"
        self.name = group.name
        if self.ewar:
            self.color = AMBER
            hint = "只统计本角色参与的事件。反跳记录只代表尝试，日志没有提供持续时间或效率。"
        else:
            lane = {"neut_in": IN_NEUT, "neut_out": NEUT}.get(kind, NET)
            if self.unit == "HP":
                lane = 2 if self.incoming else 3
            self.color = PALETTE[NET if net else lane]
            hint = (
                "按模块显示实际量。收到传电和主动吸回计正，被吸和被毁电计负。"
                if net
                else efficiency_hint(kind)
            )
            if self.by_round:
                hint = ("轮均取最近完成的一轮。次数、实际量与效率按窗口统计。" if live else ROUND_HINT) + hint
        if group.by_module:
            who = "来源" if self.incoming else "目标"
            headers = [who + "角色", who + "舰型"]
            title = EFFECTS[kind] + " · " + who + "明细"
        else:
            headers = ["模块", "效果"]
            title = (
                "外部净电容"
                if net
                else "收修"
                if kind in REPAIRS_IN
                else "给修"
                if kind in REPAIRS_OUT
                else EFFECTS[kind]
            )
            title += " · 模块明细"
        members = dict.fromkeys(p.owner for p in group.parts)
        self.setup(title, self.name, first, last, members, alias, "本机角色", hint, "返回明细")
        self.resize(954, 404)
        self.setMinimumWidth(795)
        if self.ewar:
            headers += ["次数", "次数占比"]
            widths = (94, 166)
        else:
            headers += [
                "次数",
                "零量",
                "实际 " + self.unit,
                ("轮均 " if self.by_round else "均值 ") + self.unit + "/s",
                "基准 " + self.unit,
                "估算效率",
            ]
            widths = (56, 56, 96, 96, 94, 145)
        self.grid.setColumnCount(len(headers))
        self.grid.setHorizontalHeaderLabels(headers)
        header = self.grid.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        if group.by_module:
            header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        else:
            self.grid.setColumnWidth(1, 96)
        for j, width in enumerate(widths, 2):
            self.grid.setColumnWidth(j, width)
        self.update_rows()

    def update_rows(self):
        rows = self.group.details(self.current_pilot())
        use = ModuleUse.combine(row.use for row in rows)
        if self.ewar:
            summary = f"共 {use.attempts:,} 次   ·   {len(rows)} 组角色与舰型"
        elif self.net:
            summary = f"净变化 {total_text(sum(row.net for row in rows))} GJ   ·   {use.attempts:,} 次"
        else:
            speed = (
                mean_rate(s for row in rows for p in row.parts for s in p.spans)
                if self.by_round
                else use.actual / self.duration
            )
            summary = (
                f"{total_text(use.actual)} {self.unit}   ·   {fmt(speed, digits=2)} {self.unit}/s"
                f"   ·   {use.attempts:,} 次，含 {use.zeros:,} 次零量   ·   估算效率 {use.efficiency}"
            )
        self.info.setText(summary)
        self.grid.setRowCount(len(rows))
        for i, row in enumerate(rows):
            part = row.first
            u = row.use
            if self.group.by_module:
                values = [part.peer or "未知对象", part.hull or "未记录"]
            else:
                values = [row.name, EFFECTS[part.kind]]
            if self.ewar:
                ratio = u.attempts / use.attempts
                values.extend([f"{u.attempts:,}", f"{100 * ratio:.1f}%"])
            else:
                ratio = u.percent / 100 if u.percent is not None else None
                values.extend(
                    [
                        f"{u.attempts:,}",
                        f"{u.zeros:,}",
                        total_text(u.actual),
                        fmt(row.rate(self.duration), digits=2)
                        if self.by_round
                        else fmt(u.actual / self.duration),
                        reference_text(u),
                        u.efficiency,
                    ]
                )
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if j >= 2:
                    cell.setTextAlignment(CENTER)
                if j >= (2 if self.ewar else 4):
                    cell.setForeground(QColor(self.color))
                elif j == 1 and not part.hull and self.group.by_module:
                    cell.setForeground(QColor(DIM))
                if j == len(values) - 1 and ratio is not None:
                    cell.setData(Qt.ItemDataRole.UserRole, ratio)
                self.grid.setItem(i, j, cell)
        self.grid.scrollToTop()


class Breakdown(QDialog):
    # Detail selectors and plotted lanes have separate identities. Several views
    # refer to the same curve, and the event list has no curve of its own.
    MODES = (
        ("输出目标", 0),
        ("承伤来源", 1),
        ("收修来源", 2),
        ("给修目标", 3),
        ("外部净电容", NET),
        ("电子战与电容不足", "events"),
        ("伤害分类", "class"),
        ("输出武器", "weapon"),
        ("命中质量", "quality"),
        ("承伤分类", "in_class"),
        ("承伤类型", "in_type"),
        ("承伤武器", "in_weapon"),
        ("承伤命中质量", "in_quality"),
        ("毁电目标", NEUT),
        ("毁电模块", "module"),
        ("被毁电来源", IN_NEUT),
        ("被毁电模块", "in_module"),
        ("收修模块", "rep_in_module"),
        ("给修模块", "rep_out_module"),
        ("电容模块", "cap_module"),
        ("电子战模块", "ew_module"),
    )
    GROUPS = {"class": "武器类别", "weapon": "武器或弹药", "quality": "命中质量", "type": "命中属性与比例"}
    MODULE_MODES = {
        NEUT: "module",
        IN_NEUT: "in_module",
        2: "rep_in_module",
        3: "rep_out_module",
        NET: "cap_module",
        "events": "ew_module",
    }
    MODULE_KINDS = {
        NEUT: {"neut_out"},
        IN_NEUT: {"neut_in"},
        2: REPAIRS_IN,
        3: REPAIRS_OUT,
        NET: CAP_MODULES,
        "events": EW_MODULES,
    }

    def __init__(self, series: Series, view: Interval, parent, mode=None):
        super().__init__(parent)
        self.series, self.view = series, view
        self.locate = None
        self.setMinimumSize(650, 370)
        root, top = standard(self, "区间明细", 932, 510)
        start, end = series.fight.start + view.start, series.fight.start + view.end
        top.addWidget(label(interval_text(start, end, True) + f" UTC    ·    {view.duration} 秒", MUTED))
        row = QHBoxLayout()
        self.combo = Combo(width=175)
        self.combo.setAccessibleName("区间明细类别")
        self.combo.setMaxVisibleItems(13)
        for text, key in self.MODES:
            self.combo.addItem(text, key)
        row.addWidget(self.combo)
        self.cap_filter = Combo(width=126)
        self.cap_filter.setAccessibleName("电容效果与方向")
        self.cap_filter.addItem("全部电容效果", None)
        for kind in ("neut_out", "neut_in", "transfer_out", "transfer_in", "drain_out", "drain_in"):
            self.cap_filter.addItem(EFFECTS[kind], kind)
        self.cap_filter.currentIndexChanged.connect(self.filter_effect)
        self.cap_peers = False
        row.addWidget(self.cap_filter)
        self.flip = button("按模块", kind="accent")
        self.flip.clicked.connect(self.flip_group)
        row.addWidget(self.flip)
        self.switch_type = button("伤害类型", kind="accent")
        self.switch_type.clicked.connect(self.toggle_type)
        row.addWidget(self.switch_type)
        self.info = label("", MUTED, 13)
        self.info.setWordWrap(True)
        row.addWidget(self.info, 1)
        self.peak = button(" 定位峰值", "signal", kind="accent")
        self.peak.clicked.connect(self.go)
        row.addWidget(self.peak)
        root.addLayout(row)
        self.grid = detail_grid()
        self.grid.cellDoubleClicked.connect(self.event_selected)
        root.addWidget(self.grid, 1)
        self.type_chart = TypeChart()
        self.type_chart.element_clicked.connect(self.show_element)
        self.type_chart.setFixedHeight(166)
        self.type_chart.assign(view.damage_types, view.duration)
        root.addWidget(self.type_chart)
        self.mix = None
        root.addWidget(line())
        bottom = QHBoxLayout()
        self.note = label("", MUTED, 12)
        self.note.setWordWrap(True)
        bottom.addWidget(self.note, 1)
        back = button("返回趋势", kind="primary")
        back.clicked.connect(self.reject)
        bottom.addWidget(back)
        root.addLayout(bottom)
        if mode is None:
            mode = 1 if view.stats[1].total else max(range(4), key=lambda j: view.stats[j].total)
            if not view.stats[mode].total:
                if view.neut_use.attempts:
                    mode = NEUT
                elif view.in_neut_use.attempts:
                    mode = IN_NEUT
                elif view.stats[NET].peak:
                    mode = NET
                elif series.module_groups(view, CAP_MODULES):
                    mode = "cap_module"
                elif series.marks:
                    mode = "events"
        self.combo.setCurrentIndex(self.combo.findData(mode))
        self.combo.currentIndexChanged.connect(self.update_rows)
        self.update_rows()

    def headers(self, titles, widths):
        self.grid.setColumnCount(len(titles))
        self.grid.setHorizontalHeaderLabels(titles)
        self.grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i, width in enumerate(widths, 1):
            self.grid.setColumnWidth(i, width)

    def update_rows(self):
        mode = self.combo.currentData()
        self.switch_type.setVisible(mode in (1, "in_class", "in_weapon", "in_quality", "in_type"))
        self.switch_type.setText("武器分类" if mode == "in_type" else "伤害类型")
        self.type_chart.setVisible(mode in (1, "in_type", "in_weapon"))
        self.grid.clearContents()
        self.peak.setVisible(mode not in ("events", "ew_module", "cap_module"))
        self.peak.setText(" 定位峰值")
        self.lane = next((k for k, value in self.MODULE_MODES.items() if value == mode), mode)
        self.peak.setToolTip(
            "定位选区内的轮均峰值"
            if self.lane in ROUND_LANES
            else f"定位选区内的 {self.view.window} 秒平滑峰值"
        )
        self.net_only = mode == NET
        self.cap_filter.setVisible(mode == "cap_module")
        if mode != "cap_module":
            with QSignalBlocker(self.cap_filter):
                self.cap_filter.setCurrentIndex(0)
            self.cap_peers = False
        self.cap_kind = self.cap_filter.currentData()
        self.by_module = self.lane != mode and not self.cap_peers
        self.module_groups = []
        self.flip.setVisible(self.lane in self.MODULE_MODES)
        if not self.by_module:
            flip = "按模块"
        elif self.lane == "events":
            flip = "时间明细"
        elif self.lane == NET and not self.cap_kind:
            flip = "外部净电"
        else:
            flip = (
                "按来源"
                if self.lane in (2, IN_NEUT) or self.cap_kind and self.cap_kind.endswith("_in")
                else "按目标"
            )
        self.flip.setText(flip)
        self.group_by = mode.removeprefix("in_") if isinstance(mode, str) else None
        grouped = self.group_by in self.GROUPS
        self.grid.setAccessibleName(self.combo.currentText())
        if self.mix:
            self.mix.hide()
        if mode == "events":
            rows = self.event_rows()
        elif grouped:
            self.lane = int(mode.startswith("in_"))
            rows = self.damage_rows(self.group_by)
        elif self.lane in self.MODULE_MODES:
            rows = self.module_rows()
        else:
            rows = self.metric_rows(self.lane)
        self.grid.setRowCount(len(rows))
        for i, row in enumerate(rows):
            for j, txt in enumerate(row):
                cell = QTableWidgetItem(txt)
                if not j:
                    cell.setToolTip(txt)
                else:
                    cell.setTextAlignment(CENTER)
                if j >= 2 and (not grouped or j >= 3):
                    cell.setForeground(QColor(AMBER if self.lane == "events" else PALETTE[self.lane]))
                if self.group_by == "class" and j in (0, 5):
                    cell.setForeground(QColor(WEAPON_COLORS[row[0]]))
                if self.group_by == "type" and j in (0, 5):
                    cell.setForeground(QColor(profile_color(row[0])))
                if mode == "in_weapon" and not j:
                    cell.setToolTip(
                        f"{txt}\n命中属性与比例    {profile_label(damage_profile(txt))}\n{TYPE_HINT}"
                    )
                if grouped and j == 5 and self.view.stats[self.lane].total:
                    cell.setData(Qt.ItemDataRole.UserRole, self.shares[i])
                if self.module_groups and self.lane != "events" and not self.net_only:
                    use = self.module_groups[i].use
                    cell.setToolTip(
                        f"{row[0]}\n{use.attempts:,} 次，含 {use.zeros:,} 次零量。估算效率 {use.efficiency}"
                    )
                    if j == len(row) - 1 and use.percent is not None:
                        cell.setData(Qt.ItemDataRole.UserRole, use.percent / 100)
                self.grid.setItem(i, j, cell)
        self.grid.scrollToTop()
        # The table must still fit above either chart when the user shrinks
        # the dialog. Leave room for a wrapped note at the narrowest width.
        minimum = self.layout().minimumHeightForWidth(self.minimumWidth())
        self.setMinimumHeight(max(370, minimum + 8))
        if not self.type_chart.isHidden() or (self.mix and not self.mix.isHidden()):
            header = self.grid.horizontalHeader().height()
            row_height = self.grid.verticalHeader().defaultSectionSize()
            height = minimum - self.grid.minimumHeight() + header + row_height * min(8, len(rows)) + 12
            height = min(height, self.screen().availableGeometry().height() - 60)
            if height > self.height():
                self.resize(self.width(), height)

    def toggle_type(self):
        mode = "in_class" if self.combo.currentData() == "in_type" else "in_type"
        self.combo.setCurrentIndex(self.combo.findData(mode))

    def flip_group(self):
        if self.cap_kind:
            self.cap_peers = not self.cap_peers
            self.update_rows()
            return
        mode = self.lane if self.by_module else self.MODULE_MODES[self.lane]
        self.combo.setCurrentIndex(self.combo.findData(mode))

    def filter_effect(self):
        self.cap_peers = False
        self.update_rows()

    def damage_rows(self, mode):
        v = self.view.stats[self.lane]
        incoming = self.lane == 1
        title = NAMES[self.lane]
        groups = group_damage(self.series.between(self.view), mode, incoming=incoming)
        quality = mode == "quality"
        counts = ["记录数", "次数占比"] if quality else ["命中", "未命中"]
        widths = (58, 71, 94, 82, 135) if mode == "type" else (70, 80, 100, 90, 162)
        self.headers([self.GROUPS[mode], *counts, "伤害 HP", "均值 DPS", "伤害占比"], widths)
        hits = sum(g.hits for g in groups)
        misses = sum(g.misses for g in groups)
        self.info.setText(
            f"{total_text(v.total)} HP   ·   {fmt(v.mean)} DPS   ·   命中 {hits:,}   未命中 {misses:,}"
            if groups
            else f"此区间没有{title}记录"
        )
        self.peak.setText(f" {title}峰值")
        self.peak.setEnabled(bool(v.peak))
        hint = "双击表格行查看攻击者、舰型和伤害。" if incoming else "双击表格行查看目标、舰型和伤害。"
        self.note.setText(hint + "均值包含空白秒，未命中只计次数。")
        if mode == "type":
            self.note.setText(TYPE_ACTIONS + TYPE_HINT)
        if mode == "class" and v.total:
            if self.mix and self.mix.incoming != incoming:
                self.layout().removeWidget(self.mix)
                self.mix.deleteLater()
                self.mix = None
            if self.mix is None:
                self.mix = DamageChart(self.series, self.view, incoming=incoming)
                self.mix.located.connect(self.jump_to)
                self.layout().insertWidget(self.layout().indexOf(self.grid) + 1, self.mix)
            self.mix.show()
            self.note.setText(hint + "曲线沿用主图平滑窗口，双击曲线可定位时间。")
        self.shares = [g.total / v.total for g in groups] if v.total else []
        rows = []
        for g in groups:
            attempts = g.hits + g.misses
            count = (
                (f"{attempts:,}", f"{100 * attempts / (hits + misses):.1f}%")
                if quality
                else (f"{g.hits:,}", f"{g.misses:,}")
            )
            rows.append(
                (g.name, *count, total_text(g.total), fmt(g.total / self.view.duration), g.share(v.total))
            )
        return rows

    def module_rows(self):
        lane = self.lane
        kinds = self.MODULE_KINDS[lane]
        if self.cap_kind:
            kinds = {self.cap_kind}
        elif self.net_only:
            kinds = CAP_WEIGHTS.keys()
        groups = self.module_groups = self.series.module_groups(
            self.view, kinds, by_module=self.by_module, include_covered=not self.net_only
        )
        if lane == "events":
            self.headers(["模块", "事件", "次数"], (180, 100))
            self.info.setText(f"个人电子战事件 {sum(row.use.attempts for row in groups):,} 次")
            self.note.setText("双击一行查看对象和舰型。未记录名称的模块按事件与方向分开，反跳只记录尝试。")
            return [(g.name, EFFECTS[g.first.kind], f"{g.use.attempts:,}") for g in groups]
        v = self.view.stats[lane]
        self.peak.setEnabled(bool(groups) and bool(v.peak))
        if self.net_only:
            groups.sort(key=lambda g: -abs(g.net))
            self.headers(["对象与舰型", "记录数", "净变化 GJ", "均值 GJ/s"], (100, 130, 130))
            self.info.setText(f"外部净电容 {total_text(v.total)} GJ   ·   {fmt(v.mean)} GJ/s")
            self.note.setText("双击对象查看各模块。只统计外部净变化，按绝对值定位峰值。")
            return [
                (g.name, str(g.use.attempts), total_text(g.net), fmt(g.net / self.view.duration))
                for g in groups
            ]
        unit = "GJ" if lane in CAP_LANES else "HP"
        by_round = set(kinds) <= ROUND_KINDS
        neut = lane in (NEUT, IN_NEUT) or self.cap_kind in ("neut_in", "neut_out")
        show_kind = self.by_module and not neut and not self.cap_kind
        incoming = lane in (IN_NEUT, 2) or self.cap_kind and self.cap_kind.endswith("_in")
        first = (
            ("中和模块" if neut else "模块")
            if self.by_module
            else ("来源与舰型" if incoming else "目标与舰型")
        )
        heads = [
            first,
            *(["效果"] if show_kind else []),
            "记录数",
            f"实际 {unit}",
            ("轮均 " if by_round else "均值 ") + unit + "/s",
            f"基准 {unit}",
            "毁电效率" if neut else "估算效率",
        ]
        self.headers(heads, (*([82] if show_kind else []), 64, 85, 92, 85, 145))
        if lane == NET and not self.cap_kind:
            self.info.setText("选择一种效果可查看该方向的合计和效率。")
            hint = "毁电和被毁电按轮计算，其他效果按选区秒数计算。"
        else:
            use = ModuleUse.combine(g.use for g in groups)
            title = EFFECTS[self.cap_kind] if self.cap_kind else NAMES[lane]
            self.info.setText(
                f"{title} {use.attempts:,} 次，含 {use.zeros:,} 次零量   ·   {total_text(use.actual)} {unit}   ·   估算效率 {use.efficiency}"
            )
            hint = (
                "同一来源、舰型、模块分别取峰值，零量计次。"
                if incoming
                else "同一角色、会话、模块分别取峰值，零量计次。"
            )
        if not groups:
            self.info.setText("此区间没有对应记录")
        action = (
            "双击模块查看角色、舰型、实际量和效率。"
            if self.by_module
            else "双击对象查看各模块的实际量和效率。"
        )
        self.note.setText(action + (ROUND_HINT if by_round else hint))
        return [
            (
                g.name,
                *([EFFECTS[g.first.kind]] if show_kind else []),
                f"{g.use.attempts:,}",
                total_text(g.use.actual),
                fmt(g.rate(self.view.duration), digits=2 if g.first.kind in ROUND_KINDS else 1),
                reference_text(g.use),
                g.use.efficiency,
            )
            for g in groups
        ]

    def metric_rows(self, lane):
        v = self.view.stats[lane]
        unit = "GJ" if lane in CAP_LANES else "HP"
        self.headers(
            ["对象与舰型", "记录数", f"总量  {unit}", f"均值  {UNITS[lane]}"],
            (110, 130, 130),
        )
        detail = self.series.breakdown(self.view, lane)
        rows = [
            (who, str(count), total_text(total), fmt(total / self.view.duration))
            for who, count, total in detail
        ]
        self.info.setText(
            f"{self.view.window} 秒平滑峰值    {fmt(v.peak)} {UNITS[lane]}    ·    "
            + utc(self.series.fight.start + v.peak_offset)
            + " UTC"
            if rows
            else "此区间没有对应记录"
        )
        self.peak.setEnabled(bool(rows) and v.peak != 0)
        self.note.setText("按总量降序。均值以整个选区时长为分母，包含空白秒。")
        return rows

    def event_rows(self):
        self.headers(["对象或模块", "时间 UTC", "事件", "次数"], (110, 130, 130))
        events = Counter(
            (e.at, e.who or e.module, "电容不足" if e.kind == "cap_low" else DIRECTIONS[e.direction] + e.ewar)
            for e in self.series.between(self.view)
            if e.kind in EW_KINDS or e.kind == "cap_low"
        )
        self.times = [t - self.series.fight.start for t, _, _ in events]
        self.info.setText(f"共 {sum(events.values())} 条个人事件")
        self.note.setText("双击一行在趋势图中定位。反跳记录表示尝试，无法确定效果持续时间。")
        return [(who, utc(t), kind, str(n)) for (t, who, kind), n in events.items()]

    def event_selected(self, row, column):
        if self.combo.currentData() == "events":
            self.jump_to(self.times[row])
        elif self.group_by in self.GROUPS or self.module_groups:
            dialog = self.peer_dialog(row)
            dialog.exec()
            dialog.deleteLater()

    def peer_dialog(self, row):
        base = self.series.fight.start
        if self.module_groups:
            return ModulePeers(
                self.module_groups[row],
                base + self.view.start,
                base + self.view.end,
                self,
                getattr(self.parent(), "alias", str),
                net=self.net_only,
            )
        return self.damage_dialog(self.group_by, self.grid.item(row, 0).text())

    def show_element(self, name):
        dialog = self.damage_dialog("element", name)
        dialog.exec()
        dialog.deleteLater()

    def damage_dialog(self, by, name):
        base = self.series.fight.start
        return DamagePeers(
            self.series.members,
            base + self.view.start,
            base + self.view.end,
            by,
            name,
            self.lane == 1,
            self,
            getattr(self.parent(), "alias", str),
        )

    def go(self):
        self.jump_to(self.view.stats[self.lane].peak_offset)

    def jump_to(self, offset):
        self.locate = offset
        self.accept()
