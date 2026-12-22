"""Fleet board with user-ordered rows and metrics, plus a dense HUD mode."""

from __future__ import annotations

from collections import Counter
from html import escape

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QToolTip, QWidget

from .engine import Snapshot
from .events import CAP_WEIGHTS, REPAIRS_OUT
from .profiles import Pilot
from .repairs import RepairUse
from .style import (
    AA,
    AMBER,
    AQUA,
    BASE,
    BLUE,
    CENTER,
    DIM,
    EDGE,
    EN,
    LEFT,
    LILAC,
    MUTED,
    NONE,
    NUM,
    RED,
    RIGHT,
    WHITE,
    age,
    curve,
    drawtext,
    fmt,
    font,
    rate,
    sign_color,
    tone,
)
from .type_chart import TYPE_HINT, paint_type_bars, type_key, type_tip

REPAIR_HINT = (
    "同一对象、舰型、修理类型和模块的同秒修量合为一轮。\n"
    "上一轮总量除以两轮开始的间隔，结果最多保留一个轮长。\n"
    "首轮等待下一轮，合计只加已算出的速率。"
)
HEADINGS = [
    ("角色 / 配装", "拖动角色行排序", "右键管理别名、分组、固定显示和配装。行序不会随数据变化。"),
    ("外部净电", "GJ/s", "收到传电 + 主动吸回 − 被吸电 − 受到中和。对外传电与中和单列。"),
    ("余量 · 估", "GJ/s", "峰值回电 − 当前模式持续耗电 + 外部净电。负值代表峰值仍不足。"),
    ("近期电子战", "个人事件", "优先显示最新受到的事件。反跳只记录尝试，不推断持续时间。"),
    ("给修", "轮均 HP/s", "对外遥修按目标分别计算。\n" + REPAIR_HINT),
    (
        "给修有效率",
        "同类峰值 · 估",
        "实际给修 ÷ 每笔同类最高修量之和。按当前角色、会话、甲盾和模块分别标定，零修计次。",
    ),
    ("收修", "轮均 HP/s", "收到遥修按来源分别计算。\n" + REPAIR_HINT),
    ("输出", "DPS", "窗口内实际打出的伤害除以窗口秒数。"),
    ("承伤", "DPS", "窗口内收到的伤害除以窗口秒数。"),
    ("承伤类型", "", "电磁、热能、动能、爆炸、混合、未分类。柱高表示各类承伤 HP 占比。\n" + TYPE_HINT),
    ("兑现率 · 估", "实伤 / 纸面", "输出 DPS ÷ 配装纸面 DPS。受抗性、换弹、停火等影响，可超过 100%。"),
]
SHORT = ["角色", "净电", "余量", "电子战", "给修", "有效率", "收修", "输出", "承伤", "承伤类型", "兑现"]
WEIGHTS = [174, 96, 88, 166, 89, 96, 82, 85, 85, 124, 93]
MINI = [123, 67, 62, 115, 60, 64, 60, 59, 59, 91, 63]
TYPE_COL = 9
SERIES = {1: CAP_WEIGHTS, 4: dict.fromkeys(REPAIRS_OUT, 1), 7: {"hit_out": 1}, 8: {"hit_in": 1}}
NUMERIC = {
    1: ("net", None),
    2: ("margin", None),
    4: ("rep_out", AQUA),
    5: ("efficiency", AQUA),
    6: ("rep_in", WHITE),
    7: ("dps", BLUE),
    8: ("incoming", RED),
    10: ("apply", LILAC),
}


def metric_text(s: Snapshot, j: int, mini=False) -> tuple[str, str]:
    """Display an enabled pilot's numeric metric in the table or collapsed view."""
    attr, color = NUMERIC[j]
    n = getattr(s, attr)
    if color is None:
        return fmt(n, True), sign_color(n)
    if n is None:
        return ("待下轮" if j in (4, 6) else "—"), DIM
    if j in (4, 6):
        value = rate(n, 1 if mini else 2)
    elif j in (5, 10):
        value = fmt(n, digits=0 if mini else 1) + "%"
    else:
        value = rate(n, 0 if mini else 1)
    return value, color if n else MUTED


class BoardHeading(QWidget):
    """The table labels stay legible when the roster is taller than the viewport."""

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#152230"))
            spans = self.owner.spans()
            for index, j in enumerate(self.owner.columns):
                x, w = spans[j]
                if index == self.owner.column_from:
                    p.fillRect(x, 0, w, self.height(), tone(AQUA, 35))
                align = LEFT if j in (0, 3) else CENTER
                mini = self.owner.mini
                pad = (9 if mini else 15) if j == 0 else 9 if j == 3 else 1
                if j == TYPE_COL:
                    height = 16 if mini else 23
                    drawtext(
                        p,
                        QRectF(x, 0 if mini else 4, w, height),
                        SHORT[j] if mini else HEADINGS[j][0],
                        MUTED if mini else "#b7c8d7",
                        11 if mini else 13,
                        not mini,
                        CENTER,
                    )
                    type_key(p, QRectF(x + 3, height, w - 6, self.height() - height - 2))
                elif mini:
                    title = SHORT[j]
                    if j in (7, 8) and w >= 62:
                        title += " DPS"
                    drawtext(
                        p, QRectF(x + pad, 0, w - pad - 1, self.height()), title, MUTED, 12, False, align
                    )
                else:
                    title = HEADINGS[j][0]
                    if j == 10 and w < 73:
                        title = "兑现率·估"
                    drawtext(p, QRectF(x + pad, 4, w - pad - 1, 22), title, "#b7c8d7", 13, True, align)
                    drawtext(p, QRectF(x + pad, 24, w - pad - 1, 18), HEADINGS[j][1], MUTED, 11, False, align)
            target = self.owner.column_drop
            if target >= 0 and target != self.owner.column_from:
                x, w = spans[self.owner.columns[target]]
                edge = x + w - 2 if target > self.owner.column_from else x
                p.fillRect(edge, 0, 2, self.height(), QColor(AQUA))
        finally:
            p.end()


class Board(QWidget):
    selected = Signal(str)
    context = Signal(str, QPoint)
    reorder = Signal(str, str)
    columns_changed = Signal(list)
    columns_requested = Signal(QPoint)
    activated = Signal(str)
    types_activated = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("角色战斗状态，方向键选择，回车查看详情，右键设置")
        self.rows: list[Snapshot] = []
        self.total_types = Counter()
        self.profiles: dict[str, Pilot] = {}
        self.chosen = ""
        self.mini = False
        self.hover = -1
        self.drag_from = -1
        self.drop = -1
        self.columns = list(range(len(HEADINGS)))
        self.column_from = self.column_drop = -1
        self.origin = QPoint()
        self._curves = {}
        self.head = 47
        self.row_height = 65
        self.foot = 36
        self.paints = 0
        self.heading = BoardHeading(self)
        self.setFixedHeight(0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.heading.resize(self.width(), self.head)

    def scroll_heading(self, value):
        self.heading.move(0, value)

    def set_columns(self, columns: list[int]):
        """Visible logical column IDs, in display order with the pilot fixed first."""
        if columns == self.columns:
            return
        self.columns = columns.copy()
        self._refresh_curves()
        self._end_column_drag()
        self.update()

    def _end_column_drag(self):
        self.column_from = self.column_drop = -1
        self.unsetCursor()
        self.heading.update()

    def set_rows(self, rows: list[Snapshot], profiles: dict[str, Pilot], chosen: str, mini: bool):
        self.rows = rows
        self.total_types.clear()
        for s in rows:
            if s.enabled:
                self.total_types.update(s.damage_types)
        self.profiles = profiles
        self.chosen = chosen
        self.mini = mini
        self.head = 31 if mini else 47
        self.row_height = 38 if mini else 65
        self.foot = (29 if mini else 36) if len(rows) > 1 else 0
        height = self.head + len(rows) * self.row_height + self.foot if rows else 0
        if self.height() != height:
            self.setFixedHeight(height)
        self.heading.resize(self.width(), self.head)
        self._refresh_curves()
        self.update()

    def _refresh_curves(self):
        self._curves = {}
        if not self.mini:
            for i, s in enumerate(self.rows):
                if not s.enabled:
                    continue
                for col, kinds in SERIES.items():
                    if col in self.columns:
                        self._curves[i, col] = s.series(kinds, 40, s.width)

    def spans(self):
        """Return (left, width) by logical ID. Hidden columns have zero width."""
        weights = MINI if self.mini else WEIGHTS
        w = self.width() / sum(weights[j] for j in self.columns)
        x = 0
        result = [(0, 0)] * len(weights)
        for j in self.columns:
            left = round(x)
            x += weights[j] * w
            result[j] = (left, round(x) - left)
        return result

    def column_at(self, x):
        return next((j for j, (left, w) in enumerate(self.spans()) if left <= x < left + w), 0)

    def index(self, y):
        if y < self.heading.y() + self.head:
            return -1
        i = int((y - self.head) // self.row_height)
        return i if 0 <= i < len(self.rows) else -1

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if self.heading.geometry().contains(pos):
            if event.button() == Qt.MouseButton.RightButton:
                self.columns_requested.emit(event.globalPosition().toPoint())
            elif event.button() == Qt.MouseButton.LeftButton and len(self.columns) > 2:
                col = self.column_at(pos.x())
                if col:
                    self.column_from = self.columns.index(col)
                    self.origin = pos
                    self.setCursor(Qt.CursorShape.ClosedHandCursor)
                    self.heading.update()
            return
        idx = self.index(pos.y())
        if idx < 0:
            return
        key = self.rows[idx].pilot
        if event.button() == Qt.MouseButton.RightButton:
            self.context.emit(key, event.globalPosition().toPoint())
        elif event.button() == Qt.MouseButton.LeftButton:
            if pos.x() < self.spans()[0][1]:
                self.drag_from = idx
                self.origin = pos
            self.selected.emit(key)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self.column_from >= 0:
            if not event.buttons() & Qt.MouseButton.LeftButton:
                self._end_column_drag()
            elif self.column_drop >= 0 or abs(pos.x() - self.origin.x()) >= QApplication.startDragDistance():
                col = self.column_at(max(0, min(pos.x(), self.width() - 1)))
                target = max(1, self.columns.index(col))
                if target != self.column_drop:
                    self.column_drop = target
                    self.heading.update()
            return
        idx = self.index(pos.y())
        if (
            self.drag_from >= 0
            and event.buttons() & Qt.MouseButton.LeftButton
            and (pos - self.origin).manhattanLength() > QApplication.startDragDistance()
        ):
            self.drop = idx
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self.heading.geometry().contains(pos) and len(self.columns) > 2 and self.column_at(pos.x()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.setCursor(Qt.CursorShape.PointingHandCursor if idx >= 0 else Qt.CursorShape.ArrowCursor)
        if self.hover != idx or self.drag_from >= 0:
            self.hover = idx
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.column_from >= 0:
            source, target = self.column_from, self.column_drop
            if target >= 0 and source != target:
                columns = self.columns.copy()
                columns.insert(target, columns.pop(source))
                self.set_columns(columns)
                self.columns_changed.emit(columns)
            else:
                self._end_column_drag()
            return
        if (
            0 <= self.drop < len(self.rows)
            and 0 <= self.drag_from < len(self.rows)
            and self.drop != self.drag_from
        ):
            self.reorder.emit(self.rows[self.drag_from].pilot, self.rows[self.drop].pilot)
        self.drag_from = self.drop = -1
        self.unsetCursor()
        self.update()

    def mouseDoubleClickEvent(self, event):
        idx = self.index(event.position().y())
        if idx >= 0:
            x, w = self.spans()[TYPE_COL]
            if x <= event.position().x() < x + w and event.button() == Qt.MouseButton.LeftButton:
                self.types_activated.emit(self.rows[idx].pilot)
            else:
                self.activated.emit(self.rows[idx].pilot)

    def keyPressEvent(self, event):
        keys = [s.pilot for s in self.rows]
        if not keys:
            return
        idx = keys.index(self.chosen) if self.chosen in keys else 0
        if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            idx = max(0, min(len(keys) - 1, idx + (1 if event.key() == Qt.Key.Key_Down else -1)))
            self.selected.emit(keys[idx])
        elif event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return):
            self.activated.emit(keys[idx])
        else:
            super().keyPressEvent(event)

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            pos = event.pos()
            i = self.index(pos.y())
            col = self.column_at(pos.x())
            tip = HEADINGS[col][2]
            if self.heading.geometry().contains(pos):
                if col:
                    tip += "\n按住表头左右拖动排序，右键选择监控指标。"
                else:
                    tip = "角色列固定在最左侧。拖动角色名调整行序，右键表头选择监控指标。"
            elif i >= 0:
                s = self.rows[i]
                a = self.profiles[s.pilot]
                if col == 0:
                    tip = f"{s.pilot}\n{a.fit.title if a.fit else '未绑定配装'}\n单击查看详情，右键设置角色"
                elif col == 3 and s.ew:
                    tip = "\n".join(
                        f"{'受' if e.direction == 'in' else '施'} {e.ewar} · {e.who} · {age(s.now - e.at)}"
                        for e in s.ew[:8]
                    )
                elif col == 5:
                    tip += "\n" + s.repair_use.description
                elif col == TYPE_COL and s.enabled:
                    tip = type_tip(s.damage_types, s.width) + "\n双击查看承伤类型与攻击者"
                if not s.enabled:
                    tip += "\n" + (s.session.error if s.session and s.session.error else s.reason)
                elif s.coverage < s.width and col not in (4, 6):
                    tip += f"\n当前窗口仅覆盖 {s.coverage}/{s.width} 秒，速率暂按完整窗口折算。"
                if s.alert:
                    tip += "\n实战提示  " + s.alert
            elif col == TYPE_COL and self.foot and pos.y() >= self.height() - self.foot:
                tip = "有效角色合计\n" + type_tip(self.total_types, self.rows[0].width)
            QToolTip.showText(event.globalPos(), "<qt>" + escape(tip).replace("\n", "<br>") + "</qt>", self)
            return True
        return super().event(event)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            p.fillRect(self.rect(), QColor(BASE))
            spans = self.spans()
            for i, row in enumerate(self.rows):
                y = self.head + i * self.row_height
                if event.rect().bottom() < y or event.rect().top() > y + self.row_height:
                    continue
                self._row(p, i, y, spans, row)
            if self.foot:
                self._totals(p, spans)
            if self.drop >= 0 and self.drop != self.drag_from:
                y = self.head + (self.drop + int(self.drop > self.drag_from)) * self.row_height
                p.fillRect(QRectF(0, y - 1, self.width(), 2), QColor(AQUA))
            self.paints += 1
        finally:
            p.end()

    def _row(self, p, i, y, spans, s):
        mini = self.mini
        h = self.row_height
        selected = s.pilot == self.chosen
        a = self.profiles[s.pilot]
        if s.alert:
            background = "#302129" if s.alert != "余量为负" else "#2c2724"
        elif selected:
            background = "#122b31"
        elif self.hover == i:
            background = "#172533"
        else:
            background = "#101923" if i % 2 == 0 else "#111c28"
        p.fillRect(0, y, self.width(), h, QColor(background))
        p.fillRect(0, y, self.width(), 1, QColor(EDGE))
        if selected or s.alert:
            p.fillRect(0, y + 1, 3, h - 1, QColor(RED if s.alert else AQUA))
        for idx in self.columns[1:]:
            if idx != self.columns[1] and idx not in (1, 3, 4, 7):
                continue
            x = spans[idx][0]
            p.fillRect(QRectF(x, y + 6, 1, h - 12), tone(EDGE, 195))
        x, w = spans[0]
        role = a.alias or s.pilot
        color = RED if s.alert or s.reason == "日志异常" else AQUA if s.enabled else DIM
        dot = 9 if mini else 14
        p.setPen(NONE)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(dot + 2, y + (h / 2 if mini else 23)), 3.2, 3.2)
        left = 19 if mini else 28
        avail = w - left - 6
        top = y if mini else y + 10
        role_size = 13 if mini else 15
        role_text = role if not a.pinned else "• " + role
        p.setFont(font(role_size, True))
        name_width = p.fontMetrics().horizontalAdvance(role_text)
        if a.group and not mini and avail - name_width >= 42:
            tw = min(avail - name_width - 6, p.fontMetrics().horizontalAdvance(a.group) + 9)
            tx = left + name_width + 6
            p.setBrush(tone(AQUA if selected else BLUE, 22))
            p.setPen(NONE)
            p.drawRoundedRect(QRectF(tx, y + 13, tw, 19), 4, 4)
            drawtext(
                p, QRectF(tx + 2, y + 12, tw - 4, 20), a.group, AQUA if selected else BLUE, 11, False, CENTER
            )
        drawtext(
            p,
            QRectF(left, top, avail, h if mini else 25),
            role_text,
            WHITE if s.enabled else MUTED,
            role_size,
            True,
        )
        if not mini:
            sub = a.fit.title if a.fit else ("未绑定配装" if not a.alias else s.pilot)
            if s.enabled and s.coverage < s.width:
                sub = f"采集中  {s.coverage}/{s.width} 秒"
            if not s.enabled:
                sub = age(s.now - s.last) if s.last else s.reason
            if s.alert:
                sub = s.alert
            drawtext(p, QRectF(left, y + 34, avail, 20), sub, RED if s.alert else MUTED, 12)
        if not s.enabled:
            for j in self.columns[1:]:
                x, w = spans[j]
                text = s.reason if j == 3 else "—"
                drawtext(
                    p,
                    QRectF(x + 3, y, w - 6, h),
                    text,
                    RED if j == 3 and s.reason == "日志异常" else DIM,
                    12 if j == 3 else 14,
                    False,
                    CENTER,
                )
            return
        for j in self.columns[1:]:
            x, w = spans[j]
            if j == 3:
                self._ew(p, y, spans[j], s)
                continue
            if j == TYPE_COL:
                pad = 7 if mini else 13
                paint_type_bars(p, QRectF(x + 3, y + pad, w - 6, h - 2 * pad), s.damage_types)
                continue
            value, color = metric_text(s, j, mini)
            ty = y
            graph = self._curves.get((i, j))
            has_graph = graph and any(v for v in graph if v is not None)
            subtext = ""
            if not mini and j == 5:
                use = s.repair_use
                if use.attempts:
                    subtext = "待标定" if use.uncalibrated else f"{use.attempts} 次 · 零修 {use.zeros}"
            if not mini and j == 2 and s.margin is not None:
                subtext = "峰值不足" if s.margin < 0 else "峰值余量"
            if not mini and j == 10 and s.apply is not None and a.fit:
                subtext = "纸面 " + rate(a.fit.paper, 0)
            if has_graph or subtext:
                ty = y - 8
            size = 16 if mini else 20
            while font_width(p, value, size) > w - 6 and size > 10:
                size -= 1
            drawtext(p, QRectF(x + 2, ty, w - 4, h), value, color, size, True, CENTER, NUM)
            if has_graph:
                numbers = [0.0, *(v for v in graph if v is not None)]
                low, high = min(numbers), max(numbers)
                stroke = MUTED if color == DIM else color
                if j == 1:
                    stroke = RED if low < 0 and s.net <= 0 else AQUA
                curve(p, QRectF(x + 12, y + h - 21, w - 24, 12), graph, low, high, stroke, 1.25, 24)
            elif subtext:
                drawtext(p, QRectF(x + 1, y + h - 25, w - 2, 20), subtext, MUTED, 11, False, CENTER)

    def _ew(self, p, y, span, s):
        x, w = span
        ew = s.last_ew
        if not ew:
            drawtext(p, QRectF(x + 9, y, w - 13, self.row_height), "近期未见", DIM, 12)
            return
        incoming = ew.direction == "in"
        color = AMBER if incoming else BLUE
        event = ew.ewar
        if self.mini:
            event = event.replace("ECM 干扰", "ECM")
        text = ("受" if incoming else "施") + ("" if self.mini else " ") + event
        t = f"{s.now - ew.at}s"
        pad = 7 if self.mini else 10
        box = QRectF(x + pad, y if self.mini else y + 10, w - pad - 4, self.row_height if self.mini else 24)
        size = (11 if w < 106 else 12) if self.mini else 14
        drawtext(p, box.adjusted(0, 0, -27, 0), text, color, size, True)
        drawtext(p, box.adjusted(0, 0, -5, 0), t, MUTED, 11 if self.mini else 12, False, RIGHT, EN)
        if not self.mini:
            more = f"  +{len(s.ew) - 1}" if len(s.ew) > 1 else ""
            drawtext(p, QRectF(x + pad, y + 34, w - pad - 6, 21), ew.peer + more, MUTED, 12)

    def _totals(self, p, spans):
        y = self.height() - self.foot
        p.fillRect(0, y, self.width(), self.foot, QColor("#15212e"))
        p.fillRect(0, y, self.width(), 1, QColor("#304456"))
        rows = [s for s in self.rows if s.enabled]
        label = f"合计   {len(rows)} / {len(self.rows)}" if self.mini else f"合计    {len(rows)} 个有效角色"
        drawtext(p, QRectF(12, y, spans[0][1] - 14, self.foot), label, MUTED, 12, True)
        if TYPE_COL in self.columns:
            x, w = spans[TYPE_COL]
            paint_type_bars(p, QRectF(x + 3, y + 6, w - 6, self.foot - 12), self.total_types)
        for j, k in (
            (1, "net"),
            (4, "rep_out"),
            (5, "repair_use"),
            (6, "rep_in"),
            (7, "dps"),
            (8, "incoming"),
        ):
            if j not in self.columns:
                continue
            items = [value for s in rows if (value := getattr(s, k)) is not None]
            x, w = spans[j]
            if j == 5:
                text = sum(items, RepairUse()).label(0 if self.mini else 1)
            else:
                val = sum(items) if items else None
                digits = 0 if self.mini else 2 if j in (4, 6) else 1
                text = fmt(val, True) if j == 1 else rate(val, digits)
            drawtext(
                p,
                QRectF(x + 1, y, w - 2, self.foot),
                text,
                "#c4d4e1" if items else DIM,
                13 if self.mini else 14,
                True,
                CENTER,
                NUM,
            )


def font_width(p, value, px):
    p.setFont(font(px, True, NUM))
    return p.fontMetrics().horizontalAdvance(value)
