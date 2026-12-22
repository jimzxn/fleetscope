from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QSizePolicy,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from . import details
from .engine import Snapshot
from .events import utc
from .profiles import MODES, Pilot
from .style import (
    AA,
    AQUA,
    BASE,
    CENTER,
    DIM,
    EDGE,
    EN,
    LEFT,
    MUTED,
    NONE,
    NUM,
    RIGHT,
    WHITE,
    button,
    curve,
    drawtext,
    font,
    label,
    line,
    pen,
    rate,
)
from .type_chart import TypeChart


class Combo(QComboBox):
    def __init__(self, items=(), width=0):
        super().__init__()
        self.setMinimumContentsLength(4)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.addItems(items)
        if width:
            self.setFixedWidth(width)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def wheelEvent(self, e):
        e.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(AA)
        p.setPen(pen(MUTED if self.isEnabled() else DIM, 1.4))
        x = self.width() - 14
        y = self.height() / 2
        p.drawLine(QPointF(x - 3.5, y - 1.5), QPointF(x, y + 2))
        p.drawLine(QPointF(x, y + 2), QPointF(x + 3.5, y - 1.5))
        p.end()

    def assign(self, items, index):
        self.blockSignals(True)
        if items != [self.itemText(i) for i in range(self.count())]:
            self.clear()
            self.addItems(items)
        self.setCurrentIndex(index)
        self.blockSignals(False)
        self.setToolTip(self.currentText())


class Plot(QWidget):
    def __init__(self):
        super().__init__()
        self.data = None
        self.cursor = -1
        self.setMinimumWidth(220)
        self.setMinimumHeight(110)
        self.setMouseTracking(True)
        self.now = 0
        self.width_sec = 10
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def mouseMoveEvent(self, e):
        self.cursor = max(0, min(59, round((e.position().x() - 49) * 59 / max(1, self.width() - 70))))
        self.update()

    def leaveEvent(self, e):
        self.cursor = -1
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            p.fillRect(self.rect(), QColor(BASE))
            d = self.data
            if d is None:
                return
            w, h = self.width(), self.height()
            drawtext(p, QRectF(15, 5, w - 30, 23), d.title, WHITE, 13, True)
            if d.facts:
                gap = (h - 39) / len(d.facts)
                for i, (name, v, color) in enumerate(d.facts):
                    r = QRectF(16, 31 + i * gap, w - 32, gap)
                    if i:
                        p.fillRect(QRectF(16, r.top(), w - 32, 1), QColor(EDGE))
                    drawtext(p, r, name, MUTED, 13)
                    drawtext(p, r, v, color, 18, True, RIGHT, NUM)
                return
            if not d.series:
                return
            hover = self.cursor >= 0
            x = 16
            for name, color, data in d.series:
                p.setBrush(QColor(color))
                p.setPen(NONE)
                p.drawEllipse(QPointF(x + 3, 39), 3, 3)
                val = data[self.cursor] if hover else data[-1]
                txt = name + " " + rate(val)
                drawtext(p, QRectF(x + 10, 28, w - x - 14, 21), txt, color, 12)
                x += p.fontMetrics().horizontalAdvance(txt) + 23
            r = QRectF(48, 57, w - 68, max(16, h - 85))
            vals = [0.0, *(v for _, _, data in d.series for v in data if v is not None)]
            low = min(vals)
            high = max(vals)
            if high == low:
                high = 2
            for val in (low, (high + low) / 2, high):
                y = r.bottom() - r.height() * (val - low) / (high - low)
                p.setPen(pen(EDGE))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                drawtext(
                    p,
                    QRectF(2, y - 10, 39, 20),
                    rate(val, 1 if high - low < 2 else 0),
                    DIM,
                    11,
                    False,
                    RIGHT,
                    EN,
                )
            if low < 0 < high:
                y = r.bottom() + r.height() * low / (high - low)
                p.setPen(pen("#455e6e"))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            for i, (_, color, data) in enumerate(d.series):
                curve(p, r, data, low, high, color, 1.85, 25 if not i else 12)
            drawtext(p, QRectF(r.left(), h - 24, 57, 20), "−59s", DIM, 11, False, LEFT, EN)
            drawtext(p, QRectF(r.right() - 65, h - 24, 65, 20), "现在", DIM, 11, False, RIGHT)
            if hover:
                x = r.left() + self.cursor * r.width() / 59
                p.setPen(pen(MUTED))
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                drawtext(
                    p,
                    QRectF(0, h - 23, w, 20),
                    utc(self.now - 59 + self.cursor),
                    WHITE,
                    11,
                    False,
                    CENTER,
                    EN,
                )
            else:
                caption = d.series_label or f"{self.width_sec} 秒滑动均值"
                drawtext(p, QRectF(0, h - 23, w, 20), caption, DIM, 11, False, CENTER)
        finally:
            p.end()


class DetailModel(QAbstractTableModel):
    """Virtual cells avoid rebuilding thousands of QTableWidgetItems during a fleet fight."""

    def __init__(self, parent):
        super().__init__(parent)
        self.view = details.Detail([])

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.view.rows)

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.view.headers)

    def headerData(self, section, orientation, role):
        if orientation != Qt.Orientation.Horizontal or section >= len(self.view.headers):
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.view.headers[section][0]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return CENTER if section in self.view.numeric else LEFT
        return None

    def data(self, index, role):
        if not index.isValid():
            return None
        col = index.column()
        value = self.view.rows[index.row()][col]
        val, color = value if isinstance(value, tuple) else (value, WHITE)
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return val
        if role == Qt.ItemDataRole.ForegroundRole:
            return QColor(color)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return CENTER if col in self.view.numeric else LEFT
        if role == Qt.ItemDataRole.FontRole:
            return font(13, False, NUM if col in self.view.numeric else "Microsoft YaHei UI")
        return None

    def replace(self, d):
        if self.view.headers != d.headers or len(self.view.rows) != len(d.rows):
            self.beginResetModel()
            self.view = d
            self.endResetModel()
        elif self.view.rows != d.rows:
            self.view = d
            if d.rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(d.rows) - 1, len(d.headers) - 1))


class Grid(QTableView):
    def __init__(self):
        super().__init__()
        self.headers = []
        self.cells = DetailModel(self)
        self.setModel(self.cells)
        self.verticalHeader().hide()
        self.setWordWrap(False)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.horizontalHeader().setDefaultAlignment(LEFT)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setMinimumSectionSize(28)
        self.horizontalHeader().setFixedHeight(29)
        self.verticalHeader().setDefaultSectionSize(31)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumWidth(300)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.adjust_widths()

    def adjust_widths(self):
        if not self.headers:
            return
        w = self.viewport().width()
        total = sum(width for _, width in self.headers)
        for j, (_, width) in enumerate(self.headers):
            self.setColumnWidth(j, int(w * width / total))

    def show_detail(self, d):
        position = self.verticalScrollBar().value() if d.headers == self.headers else 0
        self.headers = d.headers
        self.cells.replace(d)
        self.adjust_widths()
        self.verticalScrollBar().setValue(position)

    def rowCount(self):
        return self.cells.rowCount()


class Inspector(QFrame):
    change_fit = Signal(int)
    change_mode = Signal(int)
    edit = Signal()
    manage = Signal()
    collapse = Signal()
    switched = Signal(int)
    damage_selected = Signal(str, bool, str)
    module_selected = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.sample = None
        self.profile = None
        self.live = True
        self.setMinimumHeight(252)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(14, 8, 9, 7)
        top.setSpacing(8)
        self.pilot_name = label("", WHITE, 14, True)
        self.pilot_name.setMaximumWidth(230)
        self.pilot_name.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.pilot_name.setMinimumWidth(80)
        top.addWidget(self.pilot_name, 3)
        self.fits = Combo()
        self.fits.setMinimumWidth(132)
        self.fits.setMaximumWidth(305)
        self.fits.setAccessibleName("切换配装")
        self.fits.activated.connect(lambda i: self.change_fit.emit(i - 1))
        self.mode = Combo(MODES, 114)
        self.mode.setAccessibleName("战斗模式")
        self.mode.activated.connect(self.change_mode)
        self.edit_btn = button(" 配装", "fit", "编辑当前角色的船体与配装")
        self.edit_btn.clicked.connect(self.edit)
        top.addWidget(self.fits, 5)
        top.addWidget(self.mode)
        top.addWidget(self.edit_btn)
        self.rufa = button("Rufa", tip="同步当前角色的 Rufa 配装    Ctrl+Shift+R", kind="accent")
        top.addWidget(self.rufa)
        top.addStretch(1)
        self.people = button(" 角色管理", "pilots", "别名、分组、显示和排序", kind="flat")
        self.people.clicked.connect(self.manage)
        top.addWidget(self.people)
        close = button("", "up", "收起详情", kind="flat")
        close.clicked.connect(self.collapse)
        top.addWidget(close)
        layout.addLayout(top)
        layout.addWidget(line())
        nav = QHBoxLayout()
        nav.setContentsMargins(6, 0, 12, 0)
        nav.setSpacing(3)
        self.tabs = QButtonGroup(self)
        for j, (name, symbol) in enumerate(
            [("电容战", "cap"), ("电子战", "ew"), ("遥修", "rep"), ("火力", "fire"), ("日志", "log")]
        ):
            b = button(" " + name, symbol, kind="tab", check=True, size=16)
            b.setMinimumHeight(24)
            self.tabs.addButton(b, j)
            nav.addWidget(b)
        self.tabs.button(0).setChecked(True)
        self.tabs.idClicked.connect(self.select_tab)
        nav.addStretch()
        self.seen = QCheckBox("包含旁观记录")
        self.seen.toggled.connect(self.refresh)
        self.seen.hide()
        self.rep_direction = Combo(["对外遥修", "收到遥修"], 126)
        self.rep_direction.setAccessibleName("遥修方向")
        self.rep_direction.currentIndexChanged.connect(self.refresh)
        self.rep_direction.hide()
        self.damage = Combo(
            [
                "输出 · 按目标",
                "输出 · 按武器",
                "分组兑现率",
                "命中质量",
                "承伤 · 按来源",
                "输出 · 伤害分类",
                "承伤 · 伤害分类",
                "承伤 · 伤害类型",
            ],
            151,
        )
        self.damage.currentIndexChanged.connect(self.refresh)
        self.damage.hide()
        self.export = button(
            " 导出诊断", "export", "仅导出所选角色的匿名统计，不含名称、文件路径和原文", kind="flat"
        )
        self.export.hide()
        nav.addWidget(self.seen)
        nav.addWidget(self.rep_direction)
        nav.addWidget(self.damage)
        nav.addWidget(self.export)
        layout.addLayout(nav)
        layout.addWidget(line())
        main = QHBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        self.plot = Plot()
        main.addWidget(self.plot, 31)
        self.type_chart = TypeChart()
        self.type_chart.element_clicked.connect(lambda name: self.damage_selected.emit(name, True, "element"))
        self.type_chart.hide()
        main.addWidget(self.type_chart, 31)
        main.addWidget(line(True))
        self.stack = QStackedWidget()
        self.table = Grid()
        self.table.doubleClicked.connect(self.open_row)
        self.empty = label("", MUTED, 13)
        self.empty.setAlignment(CENTER)
        self.empty.setWordWrap(True)
        self.stack.addWidget(self.table)
        self.stack.addWidget(self.empty)
        main.addWidget(self.stack, 69)
        layout.addLayout(main, 1)
        layout.addWidget(line())
        self.note = label("", MUTED, 12)
        self.note.setMinimumHeight(31)
        self.note.setContentsMargins(13, 3, 10, 3)
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.note)

    def open_row(self, index):
        if not index.isValid() or self.plot.data is None:
            return
        module = self.plot.data.module_rows.get(index.row())
        if module:
            self.module_selected.emit(*module)
            return
        view = self.damage.currentIndex()
        if self.tabs.checkedId() == 3 and view in (1, 3, 5, 6, details.TYPE_VIEW):
            by = {1: "weapon", 3: "quality", details.TYPE_VIEW: "type"}.get(view, "class")
            self.damage_selected.emit(index.siblingAtColumn(0).data(), view in (6, details.TYPE_VIEW), by)

    def show_damage_types(self):
        self.damage.setCurrentIndex(details.TYPE_VIEW)
        self.select_tab(3)

    def select_tab(self, index):
        self.tabs.button(index).setChecked(True)
        self.seen.setVisible(index == 1)
        self.rep_direction.setVisible(index == 2)
        self.damage.setVisible(index == 3)
        self.export.setVisible(index == 4)
        self.switched.emit(index)
        self.table.scrollToTop()
        self.refresh()

    def display(self, s: Snapshot, a: Pilot, live):
        if not self.sample or s.pilot != self.sample.pilot:
            self.table.scrollToTop()
        self.sample = s
        self.profile = a
        self.live = live
        self.fits.assign(["未绑定配装"] + [f.title for f in a.fits], a.selected + 1)
        self.mode.assign(list(MODES), a.mode)
        self.mode.setEnabled(bool(a.fit))
        self.mode.setToolTip("配装耗电模式，切换后重新积累窗口")
        self.refresh()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.sample:
            self._text()

    def _text(self):
        pilot = self.sample.pilot
        data = self.profile
        who = f"{data.alias}  /  {pilot}" if data.alias else pilot
        self.pilot_name.setText(
            self.pilot_name.fontMetrics().elidedText(
                who, Qt.TextElideMode.ElideRight, self.pilot_name.width() - 3
            )
        )
        self.pilot_name.setToolTip(who)
        if self.plot.data:
            note = self.plot.data.note
            self.note.setToolTip(note)
            self.note.setText(
                self.note.fontMetrics().elidedText(
                    note, Qt.TextElideMode.ElideRight, max(self.width() - 30, 1)
                )
            )

    def refresh(self, *args):
        s, a = self.sample, self.profile
        if s is None:
            return
        tab = self.tabs.checkedId()
        if tab == 4:
            d = details.diagnostics(s, self.live)
        elif not s.enabled:
            d = details.Detail(
                [],
                title="日志状态",
                empty="当前没有可用的统计窗口，可以切换配装或查看日志状态。",
                facts=[("状态", s.reason, MUTED), ("统计窗口", f"{s.width} 秒", AQUA)],
                note="静默时不推断角色下线。新的有效日志会自动恢复显示。",
            )
        elif tab == 0:
            d = details.capacitor(s, a)
        elif tab == 1:
            d = details.electronic(s, self.seen.isChecked())
        elif tab == 2:
            d = details.repairs(s, a, incoming=self.rep_direction.currentIndex() == 1)
        else:
            d = details.damage(s, a, self.damage.currentIndex())
        types = s.enabled and tab == 3 and self.damage.currentIndex() == details.TYPE_VIEW
        self.plot.setVisible(not types)
        self.type_chart.setVisible(types)
        if types:
            self.type_chart.assign(s.damage_types, s.width)
        self.plot.data = d
        self.plot.now = s.now
        self.plot.width_sec = s.width
        self.plot.update()
        self._text()
        if d.rows:
            self.stack.setCurrentIndex(0)
            self.table.show_detail(d)
        else:
            self.empty.setText(d.empty)
            self.stack.setCurrentIndex(1)
