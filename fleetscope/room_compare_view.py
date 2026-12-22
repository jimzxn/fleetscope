"""Shared UTC cursor and pilot selection for the room comparison chart."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .battles import interval_text
from .chrome import Scrubber
from .events import utc
from .review_parts import Seconds
from .room_comparison import Comparison
from .room_plot import ComparisonPlot
from .style import (
    AA,
    AMBER,
    AQUA,
    BG,
    BLUE,
    CARD,
    CENTER,
    DIM,
    EDGE,
    LIFT,
    LILAC,
    MUTED,
    NONE,
    NUM,
    PINK,
    RED,
    WHITE,
    button,
    drawtext,
    label,
    line,
    pen,
    pixmap,
    rate,
    sign_color,
    tone,
    total_text,
)
from .tasks import Job
from .trends import ALL_LANES, CAP_LANES, NAMES, NET, NEUT, ROUND_LANES, UNITS

_PRESETS = (
    ("全部指标", ALL_LANES),
    ("输出 + 承伤 + 给修", (0, 1, 3)),
    ("承伤 + 收修", (1, 2)),
    ("输出 + 毁电", (0, NEUT)),
    ("电容战", CAP_LANES),
)
_COLORS = (AQUA, AMBER, BLUE, PINK, "#bef381", LILAC, RED, "#5ad6ff")


def _color(index):
    if index < len(_COLORS):
        return _COLORS[index]
    # Walk the hue circle without cycling back through the first eight pilots.
    brightness = 0.99 - 0.008 * (index // 192)
    return QColor.fromHsvF((index * 0.618034) % 1, 0.68 if index % 2 else 0.48, brightness).name()


def _build(args, cancel):
    return Comparison(*args, cancel=cancel)


def _caption(lane, totals):
    unit = ("GJ" if lane in CAP_LANES else "HP") if totals else UNITS[lane]
    return f"{NAMES[lane]} {unit}"


def _reading(lane, amount, totals):
    if amount is None:
        return "—"
    text = total_text(amount) if totals and abs(amount) < 1e6 else rate(amount)
    return "+" + text if lane == NET and amount >= 0.05 else text


class _PilotRows(QStyledItemDelegate):
    """Paint only visible rows when scrubbing a large roster."""

    def sizeHint(self, option, index):
        return QSize(205, 37 + 42 * len(self.parent().rows))

    def editorEvent(self, event, model, option, index):
        # The entire row is the check target. Avoid a second toggle on the indicator.
        return False

    def paint(self, p, option, index):
        view = self.parent()
        name = index.data()
        checked = name in view.selected
        color = view.colors[name]
        hover = option.state & QStyle.StateFlag.State_MouseOver
        focus = option.state & QStyle.StateFlag.State_HasFocus
        box = QRectF(option.rect).adjusted(0, 2, -3, -2)
        x, y = box.x() + 11, box.y() + 9
        p.save()
        try:
            p.setRenderHint(AA)
            p.setPen(pen(color if focus else EDGE) if checked or focus else NONE)
            p.setBrush(QColor(LIFT if hover else CARD if checked else BG))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(pen(color))
            p.setBrush(QColor(color) if checked else tone(color, 12))
            p.drawRoundedRect(QRectF(x, y + 1, 15, 15), 3, 3)
            if checked:
                p.setPen(pen(BG, 2))
                p.drawLine(QPointF(x + 3, y + 8), QPointF(x + 6, y + 11))
                p.drawLine(QPointF(x + 6, y + 11), QPointF(x + 12, y + 5))
            drawtext(
                p, QRectF(x + 24, y - 2, box.width() - 78, 21), name, color if checked else MUTED, 14, True
            )
            p.setPen(pen(color if checked else DIM, 2))
            p.drawLine(QPointF(box.right() - 34, y + 9), QPointF(box.right() - 12, y + 9))
            for row, lanes in enumerate(view.rows):
                width = box.width() / len(lanes)
                for i, lane in enumerate(lanes):
                    amount = view.value(name, lane)
                    left, top = box.left() + i * width, y + 21 + 42 * row
                    drawtext(
                        p,
                        QRectF(left, top, width, 16),
                        _caption(lane, view.totals),
                        MUTED if checked else DIM,
                        11,
                        False,
                        CENTER,
                    )
                    ink = sign_color(amount) if lane == NET else WHITE
                    text = _reading(lane, amount, view.totals)
                    drawtext(
                        p,
                        QRectF(left, top + 15, width, 21),
                        text,
                        ink if checked and amount is not None else DIM,
                        12 if len(text) >= 9 else 14,
                        True,
                        CENTER,
                        NUM,
                    )
        finally:
            p.restore()


class _Roster(QListWidget):
    changed = Signal()
    highlight = Signal(str)

    def __init__(self):
        super().__init__()
        self.selected = set()
        self.colors = {}
        self.data = None
        self.totals = False
        self.lanes = ()
        self.rows = ()
        self.set_lanes(ALL_LANES)
        self.at = self.start = self.end = 0
        self.setAccessibleName("勾选对比角色")
        self.setStyleSheet("QListWidget { background: transparent; border: none; padding: 0; }")
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setItemDelegate(_PilotRows(self))
        self.itemClicked.connect(self._toggle)
        self.itemChanged.connect(self._checked)

    def assign(self, data):
        if self.data is not None and self.data.pilots == data.pilots:
            self.data = data
            self.viewport().update()
            return
        if self.data is None:
            self.selected = set(data.pilots)
        else:
            self.selected.intersection_update(data.pilots)
        self.data = data
        with QSignalBlocker(self):
            self.clear()
            for name in data.pilots:
                self.colors.setdefault(name, _color(len(self.colors)))
                item = QListWidgetItem(name, self)
                item.setToolTip(f"{name}   ·   点击切换显示，Ctrl + 点击只看该角色")
                item.setCheckState(
                    Qt.CheckState.Checked if name in self.selected else Qt.CheckState.Unchecked
                )

    def set_lanes(self, lanes):
        if lanes == self.lanes:
            return
        self.lanes = lanes
        # Separate HP and GJ when a pilot needs two rows. The order always
        # follows the plot, regardless of the order the controls were clicked.
        if len(lanes) > 4:
            self.rows = (
                tuple(i for i in lanes if i not in CAP_LANES),
                tuple(i for i in lanes if i in CAP_LANES),
            )
        else:
            self.rows = (lanes,)
        self.doItemsLayout()
        self.viewport().update()

    def value(self, name, lane):
        if self.totals:
            return self.data.total(name, lane, self.start, self.end)
        return self.data.value(name, lane, self.at)

    def values(self, name):
        return [self.value(name, lane) for lane in self.lanes]

    def _toggle(self, item):
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            self.choose({item.text()})
        else:
            checked = item.checkState() == Qt.CheckState.Checked
            item.setCheckState(Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked)

    def _checked(self, item):
        if item.checkState() == Qt.CheckState.Checked:
            self.selected.add(item.text())
        else:
            self.selected.discard(item.text())
        self.changed.emit()

    def choose(self, names):
        self.selected = set(names)
        with QSignalBlocker(self):
            for i in range(self.count()):
                item = self.item(i)
                item.setCheckState(
                    Qt.CheckState.Checked if item.text() in self.selected else Qt.CheckState.Unchecked
                )
        self.changed.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Space and self.currentItem():
            self._toggle(self.currentItem())
            event.accept()
        else:
            super().keyPressEvent(event)

    def mouseMoveEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        self.highlight.emit(item.text() if item and item.text() in self.selected else "")
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.highlight.emit("")
        super().leaveEvent(event)


class ComparisonView(QWidget):
    originals = Signal(object, object, object)

    def __init__(self, chart):
        super().__init__()
        self.chart = chart
        self.data = self.job = None
        self._fights = None
        self.start = self.end = self.pin = 0
        self.closed = False
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        header = QHBoxLayout()
        logo = label()
        logo.setPixmap(pixmap("brand", size=34))
        header.addWidget(logo)
        header.addWidget(label("角色对比", WHITE, 18, True))
        header.addSpacing(14)
        self.metrics = QButtonGroup(self)
        self.metrics.setExclusive(False)
        for lane, name in enumerate(NAMES):
            check = QCheckBox(name)
            check.setCursor(Qt.CursorShape.PointingHandCursor)
            check.setChecked(True)
            check.setAccessibleName(f"显示{name}曲线")
            check.setStyleSheet(
                "QCheckBox{color:#91a6b8;spacing:5px;padding:4px 2px;}"
                "QCheckBox:checked{color:#dcebf4;} QCheckBox:hover{color:#68e6cc;}"
            )
            method = "按完整轮次计算" if lane in ROUND_LANES else "按平滑窗口计算"
            check.setToolTip(f"{_caption(lane, False)}，{method}。点击切换，Ctrl + 点击单看，至少保留一项。")
            self.metrics.addButton(check, lane)
            header.addWidget(check)
        self.metrics.idToggled.connect(self._toggle_metric)
        self.presets = button("组合", tip="选择常用指标组合或恢复全部指标", kind="flat")
        menu = QMenu(self.presets)
        for title, lanes in _PRESETS:
            menu.addAction(title).triggered.connect(
                lambda checked=False, choice=lanes: self.set_lanes(choice)
            )
        self.presets.setMenu(menu)
        header.addWidget(self.presets)
        header.addStretch()
        self.window = Seconds("输出、承伤和净电容平滑窗口", 1, 120, " 秒", 84)
        self.window.setToolTip("平滑仅影响输出、承伤和净电容。收修、给修、毁电和被毁电按完整轮次计算。")
        self.window.setValue(chart.smooth)
        self.window.valueChanged.connect(self.load)
        header.addWidget(label("平滑", MUTED))
        header.addWidget(self.window)
        header.addSpacing(8)
        self.details = button(" 选区原文", "log", "查看已勾选角色在当前区间的战斗原文", kind="accent")
        self.details.clicked.connect(lambda: self.originals.emit(self.pilots, self.start, self.end))
        header.addWidget(self.details)
        self.back = button(" 返回战斗列表", "back")
        header.addWidget(self.back)
        root.addLayout(header)
        root.addWidget(line())
        self.message = label("", MUTED, 15)
        self.message.setAlignment(CENTER)
        root.addWidget(self.message, 1)
        self.body = QWidget()
        body = QHBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        self.plot = ComparisonPlot()
        body.addWidget(self._sidebar())
        body.addLayout(self._workspace(), 1)
        root.addWidget(self.body, 1)
        self.plot.pinned.connect(self.locate)
        self.plot.hovered.connect(self._read)
        self.plot.selected.connect(self.select)
        self.plot.reset.connect(self.whole)
        self.plot.inspect.connect(self._inspect)

    def _sidebar(self):
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(326)
        col = QVBoxLayout(card)
        col.setContentsMargins(11, 8, 9, 10)
        top = QHBoxLayout()
        top.addWidget(label("对比角色", WHITE, 15, True))
        self.count = label("", AQUA, 13, True)
        top.addWidget(self.count)
        top.addStretch()
        self.all = button("全选", kind="flat")
        self.clear = button("清空", kind="flat")
        self.all.clicked.connect(lambda: self.roster.choose(self.data.pilots))
        self.clear.clicked.connect(lambda: self.roster.choose(()))
        top.addWidget(self.all)
        top.addWidget(self.clear)
        col.addLayout(top)
        modes = QHBoxLayout()
        self.rates = button("当前速率", check=True, kind="window")
        self.totals = button("区间总量", check=True, kind="window")
        self.totals.setToolTip("统计所选区间内的实际 HP 和 GJ，包含末轮。被毁电在净电容中只扣一次。")
        for b in (self.rates, self.totals):
            b.setAutoExclusive(True)
            modes.addWidget(b)
        self.rates.setChecked(True)
        self.totals.toggled.connect(self._mode)
        col.addLayout(modes)
        self.roster = _Roster()
        self.roster.changed.connect(self.redraw)
        self.roster.highlight.connect(self.plot.highlight)
        col.addWidget(self.roster, 1)
        col.addWidget(line())
        col.addWidget(label("指向角色高亮曲线，Ctrl + 点击只看该角色。", MUTED, 12))
        col.addWidget(label("— 表示无片段或缺少完整轮次。", MUTED, 12))
        return card

    def _workspace(self):
        col = QVBoxLayout()
        bar = QHBoxLayout()
        self.range = label("", WHITE, 14, True, NUM)
        bar.addWidget(self.range)
        bar.addStretch()
        self.anchor = button("战斗选区", tip="缩放到战斗列表中所选的时间范围")
        self.anchor.clicked.connect(self._focus)
        self.reset = button("全部时间", tip="恢复所有角色的完整战斗时间范围")
        self.reset.clicked.connect(self.whole)
        bar.addWidget(self.anchor)
        bar.addWidget(self.reset)
        col.addLayout(bar)
        col.addWidget(self.plot, 1)
        point = QHBoxLayout()
        self.stamp = label("", AMBER, 14, True, NUM)
        point.addWidget(self.stamp)
        self.track = Scrubber()
        self.track.setAccessibleName("角色对比定位秒")
        self.track.valueChanged.connect(lambda offset: self.locate(self.start + offset))
        point.addWidget(self.track, 1)
        col.addLayout(point)
        hint = label("单击固定时间，双击看该秒原文。拖选或滚轮缩放，右键恢复全部时间。", MUTED, 12)
        hint.setWordWrap(True)
        col.addWidget(hint)
        return col

    def _mode(self, totals):
        self.roster.totals = totals
        self.roster.viewport().update()

    def set_lanes(self, lanes):
        with QSignalBlocker(self.metrics):
            for i in ALL_LANES:
                self.metrics.button(i).setChecked(i in lanes)
        self.redraw()

    def _toggle_metric(self, lane, checked):
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_lanes((lane,))
        elif not checked and not any(b.isChecked() for b in self.metrics.buttons()):
            self.set_lanes((lane,))
        else:
            self.redraw()

    def load(self):
        if self._fights is self.chart.fights and self.data and self.data.window == self.window.value():
            self.anchor.setEnabled(self.chart.series is not None)
            return
        self._stop_job()
        self._fights = self.chart.fights
        self.body.hide()
        self.message.setText("正在对齐角色的战斗时间…")
        self.message.show()
        for w in (self.window, self.details):
            w.setEnabled(False)
        args = self.chart.replay, self._fights, self.window.value()
        self.job = Job(_build, args, self)
        self.job.result.connect(self._ready)
        self.job.failed.connect(self._failed)
        self.job.start()

    def _failed(self, message):
        if self.closed or self.sender() is not self.job:
            return
        self._fights = None
        self.window.setEnabled(True)
        self.message.setText(f"无法生成角色对比。{message}")

    def _ready(self, data):
        if self.closed or self.sender() is not self.job:
            return
        if self.data is None:
            self.start, self.end = data.first, data.last
            chart = self.chart
            self.pin = chart.series.fight.start + chart.pin if chart.series else data.first
        self.data = data
        self.roster.assign(data)
        self.anchor.setEnabled(self.chart.series is not None)
        self.window.setEnabled(True)
        self.message.hide()
        self.body.show()
        self.select(self.start, self.end)

    def _stop_job(self):
        if self.job:
            self.job.requestInterruption()
            self.job.wait()
            self.job.deleteLater()
            self.job = None

    def shutdown(self):
        self.closed = True
        self._stop_job()

    def select(self, start, end):
        self.start = max(self.data.first, start)
        self.end = min(self.data.last, end)
        if self.start > self.end:
            self.start, self.end = self.data.first, self.data.last
        self.pin = max(self.start, min(self.pin, self.end))
        self.range.setText(
            interval_text(self.start, self.end, True) + f" UTC    ·    {self.end - self.start + 1:,} 秒"
        )
        self.reset.setEnabled((self.start, self.end) != (self.data.first, self.data.last))
        with QSignalBlocker(self.track):
            self.track.base = self.start
            self.track.setRange(0, self.end - self.start)
            self.track.setValue(self.pin - self.start)
        self.roster.start, self.roster.end = self.start, self.end
        self.redraw()

    def _focus(self):
        chart = self.chart
        if chart.series:
            start = chart.series.fight.start
            self.pin = start + chart.pin
            self.select(start + chart.view.start, start + chart.view.end)

    def whole(self):
        self.select(self.data.first, self.data.last)

    def redraw(self):
        if self.data is None or self.body.isHidden():
            return
        self.pilots = tuple(n for n in self.data.pilots if n in self.roster.selected)
        self.count.setText(f"{len(self.pilots)} / {len(self.data.pilots)}")
        self.details.setEnabled(bool(self.pilots))
        self.lanes = tuple(i for i in ALL_LANES if self.metrics.button(i).isChecked())
        self.roster.set_lanes(self.lanes)
        self.plot.assign(
            self.data, self.roster.colors, self.pilots, self.lanes, self.start, self.end, self.pin
        )
        self._read(None)

    def _read(self, at):
        self.roster.at = self.pin if at is None else at
        self.stamp.setText(utc(self.roster.at, "%Y.%m.%d   %H:%M:%S") + " UTC")
        self.roster.viewport().update()

    def locate(self, at):
        self.pin = max(self.start, min(self.end, at))
        self.plot.set_pin(self.pin)
        with QSignalBlocker(self.track):
            self.track.setValue(self.pin - self.start)
        self._read(None)

    def _inspect(self, at):
        if self.pilots:
            self.locate(at)
            self.originals.emit(self.pilots, at, at)
