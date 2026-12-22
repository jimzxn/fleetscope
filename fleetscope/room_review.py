"""Offline combat analysis of the raw lines volunteers shared during a room."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from operator import itemgetter

from PySide6.QtCore import QAbstractTableModel, QDateTime, QSignalBlocker, Qt, QTimeZone
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateTimeEdit,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QPlainTextEdit,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .events import LOG_LINE, plain, utc
from .inspector import Combo
from .profiles import Settings
from .review import Review
from .room_compare_view import ComparisonView
from .style import AMBER, AQUA, BG, CENTER, MUTED, WHITE, button, icon, label
from .tasks import Job


def _load(recording, cancel):
    combat = recording.load_combat(cancel=cancel)
    if not combat.lines:
        raise ValueError("未找到可供复盘的战斗原文。")
    # Lists share their tuples. The table uses binary search on the selected
    # pilot's UTC-ordered rows, without rebuilding widgets or copies on a seek.
    groups = {"": combat.lines}
    for i, entry in enumerate(combat.lines):
        if i % 1024 == 0 and cancel():
            raise ValueError("已取消")
        groups.setdefault(entry[1], []).append(entry)
    return combat.replay, groups


class _Lines(QAbstractTableModel):
    headings = ("日志时间 UTC", "角色", "战斗记录")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.begin = self.stop = 0

    def select(self, rows, start, end):
        self.beginResetModel()
        self.rows = rows
        self.begin = bisect_left(rows, start, key=itemgetter(0))
        self.stop = bisect_right(rows, end, key=itemgetter(0))
        self.endResetModel()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else self.stop - self.begin

    def columnCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.headings)

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.headings[section]

    def entry(self, index):
        return self.rows[self.begin + index.row()]

    def data(self, index, role):
        if role != Qt.ItemDataRole.DisplayRole or not index.isValid():
            return None
        at, pilot, raw = self.entry(index)
        if index.column() == 0:
            return utc(at, "%Y.%m.%d  %H:%M:%S")
        if index.column() == 1:
            return pilot
        match = LOG_LINE.fullmatch(raw)
        return plain(match[3] if match else raw)


def _utc(at):
    return QDateTime.fromSecsSinceEpoch(at, QTimeZone.utc())


class _Originals(QWidget):
    """The source line is always rendered as plain text, including EVE markup."""

    def __init__(self, groups, chart):
        super().__init__()
        self.groups = groups
        self.scope = None
        self.visible_rows = groups[""]
        self.chart = chart
        self.first, self.last = groups[""][0][0], groups[""][-1][0]
        root = QVBoxLayout(self)
        heading = QHBoxLayout()
        heading.addWidget(label("战斗原文", WHITE, 18, True))
        self.count = label("", AQUA, 13, True)
        heading.addWidget(self.count)
        heading.addStretch()
        self.locate = button(" 定位曲线", "signal", "查看所选角色在这一秒的曲线", kind="accent")
        self.back = button(" 返回曲线", "back")
        if not chart:
            heading.addWidget(label("没有可分场的事件，仍可查看逐笔原文。", AMBER))
        for control in (self.locate, self.back):
            control.setVisible(bool(chart))
            heading.addWidget(control)
        root.addLayout(heading)
        controls = QHBoxLayout()
        self.pilot = Combo()
        self.pilot.setAccessibleName("筛选原文角色")
        self.pilot.addItem("所有角色", "")
        for key in groups:
            if key:
                self.pilot.addItem(key, key)
        controls.addWidget(self.pilot, 1)
        self.start, self.end = QDateTimeEdit(), QDateTimeEdit()
        for editor, title in ((self.start, "UTC"), (self.end, "至")):
            editor.setTimeZone(QTimeZone.utc())
            editor.setDisplayFormat("yyyy.MM.dd HH:mm:ss")
            editor.setDateTimeRange(_utc(self.first), _utc(self.last))
            editor.setKeyboardTracking(False)
            editor.setButtonSymbols(QDateTimeEdit.ButtonSymbols.NoButtons)
            editor.setToolTip("点击日期或时间输入数值，也可用上下键调整。起点和终点均计入。")
            editor.setStyleSheet(
                "QDateTimeEdit{background:#101923; border:1px solid #314253; border-radius:5px; padding:5px;}"
            )
            controls.addWidget(label(title, MUTED))
            controls.addWidget(editor)
            editor.dateTimeChanged.connect(self._filter)
        self.start.setAccessibleName("起始 UTC，含本秒")
        self.end.setAccessibleName("结束 UTC，含本秒")
        reset = button("全部时间", tip="清除时间范围，保留角色筛选")
        reset.clicked.connect(lambda: self.select(self.pilot.currentData(), scope=self.scope))
        controls.addWidget(reset)
        root.addLayout(controls)
        self.model = _Lines(self)
        self.grid = QTableView()
        self.grid.setModel(self.model)
        self.grid.setAccessibleName("逐笔战斗记录")
        self.grid.setAlternatingRowColors(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grid.setWordWrap(False)
        self.grid.setShowGrid(False)
        self.grid.verticalHeader().hide()
        self.grid.verticalHeader().setDefaultSectionSize(30)
        self.grid.setColumnWidth(0, 176)
        self.grid.setColumnWidth(1, 190)
        self.grid.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.grid, 1)
        self.note = label("", MUTED)
        root.addWidget(self.note)
        self.original = QPlainTextEdit()
        self.original.setReadOnly(True)
        self.original.setAccessibleName("选中记录的完整原文")
        self.original.setStyleSheet(
            "QPlainTextEdit{background:#101923; border:1px solid #263645; border-radius:6px; padding:7px;}"
        )
        self.original.setFixedHeight(90)
        root.addWidget(self.original)
        self.pilot.currentIndexChanged.connect(self._filter)
        self.grid.selectionModel().currentRowChanged.connect(self._show_line)
        self.grid.doubleClicked.connect(self.locate.click)

    def select(self, pilot="", start=None, end=None, *, scope=None):
        with QSignalBlocker(self.pilot), QSignalBlocker(self.start), QSignalBlocker(self.end):
            if scope != self.scope:
                self.scope = scope
                names = scope if scope is not None else tuple(n for n in self.groups if n)
                self.pilot.clear()
                self.pilot.addItem(f"已勾选角色（{len(names)}）" if scope is not None else "所有角色", "")
                for name in names:
                    self.pilot.addItem(name, name)
                selected = set(names)
                rows = self.groups[""]
                self.visible_rows = (
                    rows
                    if len(names) == len(self.groups) - 1
                    else [entry for entry in rows if entry[1] in selected]
                )
            self.pilot.setCurrentIndex(max(0, self.pilot.findData(pilot)))
            self.start.setDateTime(_utc(self.first if start is None else start))
            self.end.setDateTime(_utc(self.last if end is None else end))
        self._filter()

    def _filter(self):
        start, end = self.start.dateTime(), self.end.dateTime()
        if start > end:
            if self.sender() == self.start:
                self.end.setDateTime(start)
            else:
                self.start.setDateTime(end)
            return
        pilot = self.pilot.currentData()
        self.model.select(
            self.groups[pilot] if pilot else self.visible_rows,
            start.toSecsSinceEpoch(),
            end.toSecsSinceEpoch(),
        )
        count = self.model.rowCount()
        self.count.setText(f"{count:,} 行")
        self.locate.setEnabled(bool(self.chart and count))
        if count:
            self.grid.selectRow(0)
            self.grid.scrollToTop()
        else:
            self.original.clear()
            self.note.setText("此范围没有收到所选角色的战斗原文。可切换角色或选择「全部时间」。")

    def _show_line(self, index):
        if index.isValid():
            _, pilot, line = self.model.entry(index)
            self.note.setText(f"{pilot}   ·   完整原文")
            self.original.setPlainText(line)


class _Charts(Review):
    """Reuse local fight splitting, curves, zoom and breakdowns in isolated settings."""

    def __init__(self, path, window, show_lines):
        super().__init__(Settings(window=window, smooth=window), path.parent)
        self.show_lines = show_lines
        self.brand.setText("全队复盘")
        self.compare = button(
            " 角色对比",
            "signal",
            "在同一时间轴上对比各角色的伤害、遥修和电容，支持自由勾选指标",
            kind="accent",
        )
        self.actions.insertWidget(self.actions.indexOf(self.open), self.compare)
        self.demo.hide()
        self.settings.hide()
        self.export.hide()
        self.split_note.setText("无跳门记录  ·  按角色独立分场")
        self.gap.setToolTip("两次命中相隔达到此秒数则分场。房间战斗原文不含跳门。")
        self.open.setText(" 全部原文")
        self.open.setIcon(icon("log"))
        self.open.setToolTip("查看所有共享角色和时段的战斗原文")
        self.open.setAccessibleName("全部原文")
        self.history.connect(self.show_lines)
        self.play.setText(" 选区原文")
        self.play.setIcon(icon("log", BG))
        self.play.setAccessibleName("选区原文")
        self.play.setToolTip("查看当前曲线选区内的战斗原文，勾选同时段合计可查看所有角色")
        self.same_window.setText("同回放")
        self.same_window.setToolTip(f"恢复房间回放的 {window} 秒窗口")
        for key, slot in (("P", self.toggle_preview), ("L", self.loop.toggle), ("Space", self.drill_down)):
            shortcut = QShortcut(QKeySequence(key), self, slot)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def select_battle(self, index):
        super().select_battle(index)
        self.compare.setEnabled(bool(self.fights))
        self.play.setEnabled(bool(self.series))
        if not self.series:
            self.suggestion.setText("请更换筛选条件，或点「全部原文」查看未分场的记录。")

    def locate(self, offset, *, preview=False):
        super().locate(offset, preview=preview)
        text = "拖选或滚轮缩放，右键恢复整场。双击曲线看这一秒的原文，空格查看选区原文。"
        self.hint.setText(text)
        self.hint.setToolTip(text)
        self.play.setToolTip("查看选区原文，勾选「同时段合计」可看全部角色。")

    def drill_down(self):
        if self.series:
            fight = self.series.fight
            pilot = "" if self.combined.isChecked() else fight.pilot
            self.show_lines(pilot, fight.start + self.view.start, fight.start + self.view.end)

    def open_point(self, offset):
        self.locate(offset)
        fight = self.series.fight
        at = fight.start + offset
        self.show_lines("" if self.combined.isChecked() else fight.pilot, at, at)


class RoomReview(QDialog):
    def __init__(self, parent, recording, window=10):
        super().__init__(parent)
        self.setWindowTitle(f"全队复盘  ·  {recording.path.name}  ·  FleetScope")
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        self.recording = recording
        self.period = window
        self.closed = False
        self.chart = self.lines = self.comparison = None
        root = QVBoxLayout(self)
        root.setContentsMargins(4, 4, 4, 8)
        self.pages = QStackedWidget()
        self.status = label("正在读取战斗原文…", MUTED, 15)
        self.status.setAlignment(CENTER)
        self.status.setWordWrap(True)
        self.pages.addWidget(self.status)
        root.addWidget(self.pages, 1)
        footer = QHBoxLayout()
        footer.setContentsMargins(14, 0, 14, 0)
        text = "仅含主动共享的战斗原文。未授权时段无数据，曲线按游戏日志 UTC 对齐。"
        if recording.log_gaps:
            text += f" 已知记录缺口 {recording.log_gaps:,} 次。"
        self.coverage = label(text, AMBER if recording.log_gaps else MUTED, 12)
        self.coverage.setWordWrap(True)
        footer.addWidget(self.coverage, 1)
        self.back = button(" 取消", "back")
        self.back.clicked.connect(self.reject)
        footer.addWidget(self.back)
        root.addLayout(footer)
        screen = self.screen().availableGeometry()
        self.resize(min(1380, screen.width() - 30), min(810, screen.height() - 55))
        self.job = Job(_load, recording, self)
        self.job.result.connect(self._ready)
        self.job.failed.connect(self._failed)
        self.job.start()

    def _failed(self, message):
        self.status.setText(f"无法载入全队复盘。{message}")
        self.back.setText(" 返回房间回放")

    def _ready(self, result):
        if self.closed:
            return
        replay, groups = result
        self.back.setText(" 返回房间回放")
        if replay is not None:
            self.chart = _Charts(self.recording.path, self.period, self.show_lines)
            self.pages.addWidget(self.chart)
            self.chart.attach(replay)
            self.chart.compare.clicked.connect(self.show_comparison)
            self.chart.mode.setText(f"共享原文  ·  {len(groups) - 1} 角色  ·  {len(groups['']):,} 行")
        self.lines = _Originals(groups, self.chart)
        self.pages.addWidget(self.lines)
        if self.chart:
            self.lines.back.clicked.connect(self._return_to_curves)
            self.lines.locate.clicked.connect(self._locate)
            self.pages.setCurrentWidget(self.chart)
        else:
            self.show_lines()

    def show_comparison(self):
        self.chart.stop_preview()
        if self.comparison is None:
            self.comparison = ComparisonView(self.chart)
            self.pages.addWidget(self.comparison)
            self.comparison.back.clicked.connect(lambda: self.pages.setCurrentWidget(self.chart))
            self.comparison.originals.connect(self._compare_lines)
        self.pages.setCurrentWidget(self.comparison)
        self.comparison.load()

    def _compare_lines(self, pilots, start, end):
        self.show_lines("", start, end, scope=pilots)

    def _return_to_curves(self):
        self.pages.setCurrentWidget(self.comparison if self.lines.scope is not None else self.chart)

    def show_lines(self, pilot="", start=None, end=None, *, scope=None):
        if self.chart:
            self.chart.stop_preview()
        self.lines.select(pilot, start, end, scope=scope)
        self.pages.setCurrentWidget(self.lines)

    def _locate(self):
        current = self.lines.grid.currentIndex()
        if not current.isValid():
            return
        at, pilot, _ = self.lines.model.entry(current)
        chart = self.chart
        fight = next((f for f in chart.fights if f.pilot == pilot and f.start <= at <= f.end), None)
        if not fight:
            self.lines.note.setText("该角色在这一秒没有可定位的战斗片段。")
            return
        if self.lines.scope is not None:
            page = self.comparison
            if not page.start <= at <= page.end:
                page.whole()
            page.locate(at)
            page.roster.setCurrentRow(page.data.pilots.index(pilot))
            self.pages.setCurrentWidget(page)
            return
        chart.combined.setChecked(False)
        chart.pilots.setCurrentIndex(chart.pilots.findData(pilot))
        chart.kinds.setCurrentIndex(0)
        chart.list.setCurrentRow(chart.shown.index(fight))
        if not chart.view.start <= at - fight.start <= chart.view.end:
            chart.whole()
        chart.locate(at - fight.start)
        self.pages.setCurrentWidget(chart)

    def done(self, result):
        self.closed = True
        self.job.requestInterruption()
        self.job.wait()
        if self.comparison:
            self.comparison.shutdown()
        if self.chart:
            self.chart.stop_preview()
        super().done(result)
