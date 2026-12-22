"""Offline analysis page shared by standalone replay and the monitor's history view."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .battles import Battle, battles_for, interval_text
from .events import utc
from .fitting import local_warning
from .inspector import Combo
from .profiles import Settings
from .replay import Replay
from .review_parts import BattleRows, Breakdown, InfoHeading, Metric, Offset, Seconds
from .style import (
    AMBER,
    AQUA,
    CENTER,
    DIM,
    MUTED,
    NUM,
    WHITE,
    button,
    icon,
    label,
    line,
    pixmap,
)
from .trend_chart import Overview, TrendChart, clock
from .trends import ALL_LANES, CAP_LANES, NEUT, Interval, Series


def row(spacing=8):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    return layout


def assign_value(widget, value):
    with QSignalBlocker(widget):
        widget.setValue(value)


class Review(QWidget):
    history = Signal()
    new_demo = Signal()
    live = Signal()
    inspect = Signal(str, int)
    changed = Signal()

    def __init__(self, cfg: Settings, directory: Path, offline=True):
        super().__init__()
        self.cfg = cfg
        self.directory = directory
        self.offline = offline
        self.replay: Replay | None = None
        self.fights: list[Battle] = []
        self.shown: list[Battle] = []
        self.series: Series | None = None
        self.view: Interval | None = None
        self.full: Interval | None = None
        self.smooth = cfg.smooth
        self.anchor = None
        self.pulse = QTimer(self)
        self.pulse.setInterval(33)
        self.elapsed = QElapsedTimer()
        self._build()
        self._wire()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 10)
        root.setSpacing(9)
        self.actions = top = row(10)
        logo = label()
        logo.setPixmap(pixmap("brand", size=34))
        top.addWidget(logo)
        top.addWidget(label("FleetScope", WHITE, 20, True, NUM))
        self.brand = label("战斗复盘", MUTED, 15, True)
        top.addWidget(self.brand)
        self.mode = label("", AMBER, 12, True)
        self.mode.setStyleSheet(
            "color:#ffc98d; background:#2c241e; border:1px solid #503b28;border-radius:5px;padding:4px 9px;"
        )
        top.addWidget(self.mode)
        top.addStretch()
        self.demo = button(" 演示", "signal", "重新载入合成战斗  Ctrl+D", kind="flat")
        self.settings = button("", "settings", "日志目录与两种面板的不透明度  Ctrl+,", kind="flat")
        self.open = button(
            " 打开日志", "folder", "选择一个或多个角色会话  Ctrl+O\n也可以直接拖入 Gamelogs 的 txt 文件"
        )
        self.exit = button(" 实时面板", "back", "退出复盘并回到实时监控  Ctrl+L", kind="flat")
        self.exit.setVisible(not self.offline)
        self.play = button(" 逐秒回放", "play", "从定位点进入逐秒回放  空格", kind="primary")
        for widget in (self.exit, self.settings, self.demo, self.open, self.play):
            top.addWidget(widget)
        root.addLayout(top)
        root.addWidget(line())
        body = row(16)
        body.addWidget(self._sidebar())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._workspace())
        blank = QWidget()
        layout = QVBoxLayout(blank)
        layout.addStretch()
        self.empty = label("", WHITE, 16, True)
        self.empty.setAlignment(CENTER)
        layout.addWidget(self.empty)
        self.suggestion = label("", MUTED, 13)
        self.suggestion.setAlignment(CENTER)
        self.suggestion.setWordWrap(True)
        layout.addWidget(self.suggestion)
        layout.addStretch()
        self.pages.addWidget(blank)
        body.addWidget(self.pages, 1)
        root.addLayout(body, 1)

    def _sidebar(self):
        panel = QFrame()
        panel.setObjectName("card")
        panel.setFixedWidth(240)
        col = QVBoxLayout(panel)
        col.setContentsMargins(10, 10, 10, 10)
        col.setSpacing(8)
        title = row()
        title.addWidget(label("战斗列表", WHITE, 15, True))
        title.addStretch()
        self.count = label("", MUTED, 12)
        title.addWidget(self.count)
        col.addLayout(title)
        filters = row(6)
        self.pilots = Combo()
        self.pilots.setAccessibleName("按角色筛选")
        self.kinds = Combo(["全部", "交火", "后勤", "其他"], 80)
        self.kinds.setToolTip("按伤害、纯后勤或其他个人记录筛选")
        filters.addWidget(self.pilots, 1)
        filters.addWidget(self.kinds)
        col.addLayout(filters)
        self.list = QListWidget()
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(BattleRows(self))
        self.list.setUniformItemSizes(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setStyleSheet(
            "QListWidget{background: transparent; border:0; padding:0; outline:0;}"
            "QListWidget::item{padding:0;margin:0;}"
        )
        self.list.setAccessibleName("按时间倒序排列的战斗片段")
        self.list.setMinimumHeight(110)
        col.addWidget(self.list, 1)
        col.addWidget(line())
        rule = row()
        rule.addWidget(label("伤害空档", WHITE, 13, True))
        rule.addStretch()
        self.gap = Seconds("两次命中相隔达到此秒数则分场。跳门总是分场。", 15, 600, " 秒", 91)
        self.gap.setValue(self.cfg.battle_gap)
        rule.addWidget(self.gap)
        col.addLayout(rule)
        self.extend = QCheckBox("遥修也可延续战斗")
        self.extend.setChecked(self.cfg.repair_extends)
        self.extend.setToolTip(
            "勾选后大于零的收修、给修与命中一起计算空档。零修计次，不能单独成场或延续战斗。"
        )
        col.addWidget(self.extend)
        self.split_note = label("跳门强制分场  ·  按角色独立判断", DIM, 11)
        col.addWidget(self.split_note)
        return panel

    def _workspace(self):
        page = QWidget()
        right = QVBoxLayout(page)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(9)
        title = row(12)
        self.heading = InfoHeading()
        title.addWidget(self.heading, 1)
        self.reason = label("", AQUA, 12, True)
        self.reason.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        self.reason.setAlignment(CENTER)
        self.reason.setFixedHeight(30)
        self.reason.setStyleSheet(
            "color:#79dcc8; background:#102a2c; border:1px solid #214844;border-radius:5px;padding:5px 9px;"
        )
        title.addWidget(self.reason)
        self.combined = QCheckBox("同时段合计")
        self.combined.setToolTip(
            "对齐已载入角色的同一 UTC 区间，分别相加各视角数值。不能据此认定在同一战场。"
        )
        title.addWidget(self.combined)
        right.addLayout(title)
        cards = row(6)
        self.metrics = [Metric(i) for i in ALL_LANES]
        for metric in self.metrics:
            cards.addWidget(metric, 1)
        right.addLayout(cards)
        surface = QFrame()
        surface.setObjectName("card")
        graph = QVBoxLayout(surface)
        graph.setContentsMargins(11, 9, 11, 8)
        graph.setSpacing(4)
        tools = row(7)
        self.y_note = label("伤害与遥修", WHITE, 14, True)
        self.y_note.setToolTip(
            "输出和承伤为 DPS，收修和给修为 HP/s。净电容、毁电和被毁电共用独立的 GJ/s 刻度。"
        )
        tools.addWidget(self.y_note)
        self.pair = button(
            "承伤 + 收修", tip="仅叠加承伤与收到的远程维修，保留相同刻度", kind="flat", check=True
        )
        self.offense = button(
            "输出 + 毁电", tip="对照输出 DPS 和对外能量中和 GJ/s，分别使用独立刻度", kind="flat", check=True
        )
        self.power = button(
            "电容战",
            tip="对照净电容、毁电和被毁电。双向中和并存时，浅绿虚线表示被毁电。",
            kind="flat",
            check=True,
        )
        self.all_lines = button("全部", tip="显示所有曲线", kind="flat", check=True)
        tools.addWidget(self.pair)
        tools.addWidget(self.offense)
        tools.addWidget(self.power)
        tools.addWidget(self.all_lines)
        tools.addStretch()
        tools.addWidget(label("平滑", MUTED, 12))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 120)
        self.slider.setValue(self.smooth)
        self.slider.setMinimumWidth(62)
        self.slider.setMaximumWidth(165)
        self.slider.setToolTip(
            "平滑影响伤害、净电容和悬停时的窗口效率。收修、给修、毁电和被毁电始终按轮计算。"
        )
        self.slider.setAccessibleName("移动平均秒数")
        tools.addWidget(self.slider, 1)
        self.window = Seconds(self.slider.toolTip(), 1, 120, " 秒", 84)
        self.window.setValue(self.smooth)
        tools.addWidget(self.window)
        self.same_window = button(
            "同实时", tip="使用实时面板的统计秒数，手动改为其他值可独立平滑", kind="flat", check=True
        )
        self.same_window.clicked.connect(lambda: self.set_smoothing(self.cfg.window))
        tools.addWidget(self.same_window)
        self.raw = button("原始", tip="伤害和净电容按秒显示，遥修和毁电仍按轮计算", kind="flat", check=True)
        tools.addWidget(self.raw)
        graph.addLayout(tools)
        self.chart = TrendChart()
        graph.addWidget(self.chart, 1)
        self.overview = Overview()
        graph.addWidget(self.overview)
        graph.addSpacing(2)
        graph.addWidget(line())
        graph.addSpacing(2)
        limits = row(6)
        limits.addWidget(label("区间", MUTED, 12))
        self.start = Offset("相对整场开始的起点。可输入分秒或秒数。", width=92)
        self.end = Offset("终点也计入所选区间。可输入分秒或秒数。", width=92)
        limits.addWidget(self.start)
        limits.addWidget(label("至", DIM, 12))
        limits.addWidget(self.end)
        self.span = label("", AQUA, 13, True)
        limits.addWidget(self.span)
        self.reset = button("整场", "back", "取消缩放，重置为整场  右键", kind="flat")
        limits.addWidget(self.reset)
        limits.addStretch()
        self.preview = button(" 播放选区", "play", "让定位线在选区内播放 / 暂停  P", kind="flat")
        self.speed = Combo(["1×", "2×", "5×", "10×", "30×", "60×"], 68)
        self.speed.setCurrentIndex(2)
        self.speed.setToolTip("选区播放速度")
        self.speed.setAccessibleName("选区播放速度")
        self.loop = QCheckBox("循环")
        self.loop.setToolTip("到达终点后从选区起点重新播放  L")
        limits.addWidget(self.preview)
        limits.addWidget(self.speed)
        limits.addWidget(self.loop)
        limits.addStretch()
        self.details = button(
            " 区间明细", "log", "查看伤害分类、毁电、来源、目标、峰值和电子战事件", kind="accent"
        )
        self.export = button(" CSV", "export", "导出选中区间的原始数值与曲线，遥修和毁电速率按轮计算")
        limits.addWidget(self.details)
        limits.addWidget(self.export)
        graph.addLayout(limits)
        right.addWidget(surface, 1)
        status = row(12)
        self.hint = label("", MUTED, 12)
        self.hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        status.addWidget(self.hint, 1)
        self.point = label("", WHITE, 12, True, NUM)
        status.addWidget(self.point)
        right.addLayout(status)
        return page

    def _wire(self):
        self.open.clicked.connect(self.history)
        self.demo.clicked.connect(self.new_demo)
        self.exit.clicked.connect(self.live)
        self.play.clicked.connect(self.drill_down)
        self.gap.valueChanged.connect(self.rebuild)
        self.extend.toggled.connect(self.rebuild)
        self.pilots.currentIndexChanged.connect(self.filter)
        self.kinds.currentIndexChanged.connect(self.filter)
        self.list.currentRowChanged.connect(self.select_battle)
        self.list.itemDoubleClicked.connect(lambda _: self.drill_down())
        self.combined.toggled.connect(self.refresh_series)
        self.slider.valueChanged.connect(self.set_smoothing)
        self.window.valueChanged.connect(self.set_smoothing)
        self.raw.clicked.connect(lambda: self.set_smoothing(1 if self.smooth != 1 else self.last_smooth))
        for metric in self.metrics:
            metric.clicked.connect(self.toggle_line)
        modes = ("class", "in_class", "rep_in_module", "rep_out_module", "cap_module", "module", "in_module")
        for metric, mode in zip(self.metrics, modes, strict=True):
            metric.more.clicked.connect(lambda checked=False, key=mode: self.breakdown(key))
        self.metrics[1].types.clicked.connect(lambda: self.breakdown("in_type"))
        self.all_lines.clicked.connect(lambda: self.set_lines(ALL_LANES))
        self.pair.clicked.connect(lambda: self.set_lines((1, 2)))
        self.offense.clicked.connect(lambda: self.set_lines((0, NEUT)))
        self.power.clicked.connect(lambda: self.set_lines(CAP_LANES))
        self.reset.clicked.connect(self.whole)
        self.preview.clicked.connect(self.toggle_preview)
        self.speed.currentIndexChanged.connect(self.restart_clock)
        self.pulse.timeout.connect(self.advance_preview)
        self.chart.selected.connect(self.select)
        self.chart.located.connect(self.locate)
        self.chart.inspect.connect(self.open_point)
        self.overview.selected.connect(self.select)
        self.start.valueChanged.connect(lambda t: self.select(t, max(self.view.end, t)))
        self.end.valueChanged.connect(lambda t: self.select(min(self.view.start, t), t))
        self.details.clicked.connect(lambda: self.breakdown())
        self.export.clicked.connect(self.write_csv)
        self.last_smooth = self.smooth if self.smooth > 1 else 10

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_preview()
        QTimer.singleShot(0, self.reveal_selection)

    def reveal_selection(self):
        if self.list.currentItem():
            self.list.scrollToItem(self.list.currentItem(), QAbstractItemView.ScrollHint.EnsureVisible)

    def sync_preview(self):
        small = self.width() < 1110
        self.y_note.setVisible(self.width() >= 1180)
        playing = self.pulse.isActive()
        self.preview.setIcon(icon("pause" if playing else "play", AQUA))
        self.preview.setText("" if small else (" 暂停播放" if playing else " 播放选区"))
        self.preview.setFixedWidth(36 if small else 101)
        self.export.setText("" if small else " CSV")
        self.export.setFixedWidth(39 if small else 75)
        self.reset.setText("" if small else " 整场")
        self.reset.setFixedWidth(34 if small else 70)

    def restart_clock(self):
        if self.series and self.pulse.isActive():
            self.preview_start = self.pin
            self.elapsed.start()

    def toggle_preview(self):
        if self.pulse.isActive():
            self.stop_preview()
        elif self.series and self.view.duration > 1:
            if self.pin == self.view.end:
                self.pin = self.view.start
            self.chart.hover = None
            self.chart.follow = True
            self.pulse.start()
            self.restart_clock()
            self.locate(self.pin, preview=True)
            self.sync_preview()

    def advance_preview(self):
        if not self.pulse.isActive():
            return
        rate = int(self.speed.currentText().rstrip("×"))
        t = self.preview_start + self.elapsed.elapsed() * rate // 1000
        if t > self.view.end:
            if not self.loop.isChecked():
                self.locate(self.view.end)
                return
            t = self.view.start + (t - self.view.start) % self.view.duration
        if t != self.pin:
            self.locate(t, preview=True)

    def stop_preview(self):
        if self.pulse.isActive():
            self.pulse.stop()
            self.chart.follow = False
            self.chart.update()
            self.sync_preview()

    def set_busy(self, busy):
        self.stop_preview()
        self.open.setText(" 正在载入…" if busy else " 打开日志")
        for w in (self.open, self.demo, self.play):
            w.setEnabled(not busy)

    def alias(self, key):
        profiles = self.replay.demo if self.replay.demo is not None else self.cfg.pilots
        return (profiles[key].alias or key) if key in profiles else key

    def release(self):
        """Release a previous history selection when returning to the monitor."""
        self.stop_preview()
        self.replay = self.series = self.view = self.full = None
        self.fights.clear()
        self.shown.clear()
        with QSignalBlocker(self.list):
            self.list.clear()
        self.chart.series = self.chart.view = self.chart.cache = None
        self.overview.view = self.overview.cache = None

    def attach(self, replay: Replay, pilot="", at=None):
        if self.replay is replay and self.series and self.series.fight.pilot == pilot and at is not None:
            f = self.series.fight
            if f.start <= at <= f.end:
                offset = at - f.start
                if not self.view.start <= offset <= self.view.end:
                    self.whole()
                self.locate(offset)
                return
        self.replay = replay
        source = "演示数据" if replay.demo is not None else "历史日志"
        self.mode.setText(source + ("  ·  监听关闭" if self.offline else "  ·  后台监听"))
        with QSignalBlocker(self.pilots):
            self.pilots.clear()
            self.pilots.addItem("所有角色", "")
            for k in replay.tracks:
                name = self.alias(k)
                self.pilots.addItem(name if name == k else f"{name} · {k}", k)
        assign_value(self.slider, self.smooth)
        with QSignalBlocker(self.kinds):
            self.kinds.setCurrentIndex(0)
        with QSignalBlocker(self.combined):
            self.combined.setChecked(False)
        self.combined.setVisible(len(replay.tracks) > 1)
        for metric in self.metrics:
            metric.setChecked(True)
        self.series = self.view = None
        self.anchor = (pilot, at) if pilot and at is not None else None
        self.rebuild()

    def rebuild(self):
        gap = self.gap.value()
        extend = self.extend.isChecked()
        if (self.cfg.battle_gap, self.cfg.repair_extends) != (gap, extend):
            self.cfg.battle_gap, self.cfg.repair_extends = gap, extend
            self.changed.emit()
        if self.replay is not None:
            self.fights = battles_for(self.replay, gap, extend)
            self.filter()

    def filter(self):
        pilot = self.pilots.currentData()
        kind = self.kinds.currentText()
        anchor, self.anchor = self.anchor, None
        if self.series:
            old = self.series.fight
            anchor = (old.pilot, old.start + self.pin)
        self.shown = [
            f for f in self.fights if (not pilot or f.pilot == pilot) and (kind == "全部" or f.kind == kind)
        ]
        self.count.setText(f"{len(self.shown)} 段")
        picked = self.pick(anchor)
        with QSignalBlocker(self.list):
            self.list.clear()
            for f in self.shown:
                title = self.alias(f.pilot) + " · " + (f.system or "未知星系")
                item = QListWidgetItem(title)
                item.setToolTip(
                    title
                    + "\n"
                    + interval_text(f.start, f.end, True)
                    + " UTC\n"
                    + f"{len(f.events):,} 条个人记录   ·   "
                    + f.label
                )
                self.list.addItem(item)
            if picked >= 0:
                self.list.setCurrentRow(picked)
                self.list.scrollToItem(self.list.item(picked), QAbstractItemView.ScrollHint.EnsureVisible)
        self.select_battle(picked)
        if picked >= 0 and anchor:
            f = self.shown[picked]
            if f.start <= anchor[1] <= f.end:
                self.locate(anchor[1] - f.start)

    def pick(self, anchor):
        if not self.shown:
            return -1
        if anchor:
            pilot, at = anchor
            covering = [i for i, f in enumerate(self.shown) if f.start <= at <= f.end]
            if covering:
                return max(covering, key=lambda i: (self.shown[i].pilot == pilot, self.shown[i].significance))
            same = [i for i, f in enumerate(self.shown) if f.pilot == pilot]
            if same:
                return min(
                    same, key=lambda i: min(abs(self.shown[i].start - at), abs(self.shown[i].end - at))
                )
        return max(range(len(self.shown)), key=lambda i: self.shown[i].significance)

    def select_battle(self, index):
        self.stop_preview()
        if index < 0:
            self.series = self.view = None
            self.pages.setCurrentIndex(1)
            self.empty.setText(
                "没有符合筛选条件的片段" if self.fights else "未找到可分场的个人事件。零修不会单独成场。"
            )
            self.suggestion.setText(
                "更换角色或片段类型，或打开其他日志。"
                if self.fights
                else "旁观电子战不会单独成场。可以进入逐秒回放查看，或选择另一份日志。"
            )
            return
        self.pages.setCurrentIndex(0)
        self.refresh_series(reset=True)

    def refresh_series(self, checked=False, *, reset=False):
        if self.list.currentRow() < 0:
            return
        fight = self.shown[self.list.currentRow()]
        self.series = Series(self.replay, fight, self.combined.isChecked())
        n = len(self.series.members)
        self.heading.assign(self.alias(fight.pilot), fight, n if self.combined.isChecked() else 0)
        reasons = {"空档": f"空档 ≥ {self.gap.value()} 秒", "交火前": "随后进入交火", "记录截止": "记录截止"}
        self.reason.setText(reasons.get(fight.cause, fight.label))
        self.reason.setToolTip(
            f"{fight.label}   ·   {utc(fight.ended_at)} UTC\n"
            "区间仅计入首末个人事件之间的时间。记录截止表示尚无足够信息确认脱战。"
        )
        self.full = self.series.select(window=self.smooth)
        if reset or not self.view:
            self.pin = 0
            self.whole()
        else:
            self.select(self.view.start, self.view.end)

    def set_smoothing(self, value):
        if self.smooth > 1:
            self.last_smooth = self.smooth
        self.smooth = self.cfg.smooth = value
        self.changed.emit()
        assign_value(self.window, value)
        assign_value(self.slider, value)
        if self.series:
            self.full = self.series.select(window=value)
            self.select(self.view.start, self.view.end)

    def whole(self):
        if self.series:
            self.select(0, self.series.length - 1)

    def select(self, start, end):
        if not self.series:
            return
        maximum = self.series.length - 1
        self.view = self.full if (start, end) == (0, maximum) else self.series.select(start, end, self.smooth)
        for control, value in ((self.start, start), (self.end, end)):
            with QSignalBlocker(control):
                control.setRange(0, maximum)
                control.setValue(value)
        self.span.setText(f"  {self.view.duration:,} 秒")
        self.span.setToolTip(
            interval_text(self.series.fight.start + start, self.series.fight.start + end, True) + " UTC"
        )
        self.heading.show_range(self.span.toolTip(), self.view is self.full)
        self.reset.setEnabled(self.view is not self.full)
        self.preview.setEnabled(self.view.duration > 1)
        for widget in self.metrics:
            widget.assign(self.series, self.view)
        self.raw.setChecked(self.smooth == 1)
        self.same_window.setChecked(self.smooth == self.cfg.window)
        self.redraw()
        self.locate(self.pin if start <= self.pin <= end else start)

    def locate(self, offset, *, preview=False):
        if not self.series:
            return
        if not preview:
            self.stop_preview()
        self.pin = offset
        self.chart.pinned = offset if preview or offset != self.view.start else None
        self.chart.update()
        at = self.series.fight.start + offset
        self.point.setText(utc(at) + "  UTC    +" + clock(offset))
        self.play.setToolTip("从 " + utc(at) + " UTC 进入逐秒回放")
        self.hint.setText(
            "点击数值卡开关曲线    ·    拖选或滚轮缩放    ·    双击定位回放    ·    菱形标记电子战与缺电"
        )
        self.hint.setToolTip("单击曲线定位，双击进入逐秒回放。下方缩略图可拖动两端和平移。右键恢复整场。")

    def step(self, seconds):
        if self.series:
            self.locate(min(self.view.end, max(self.view.start, self.pin + seconds)))
            self.chart.hover = self.pin

    def toggle_line(self):
        if not any(m.isChecked() for m in self.metrics):
            self.sender().setChecked(True)
        self.redraw()

    def set_lines(self, lanes):
        for j, metric in enumerate(self.metrics):
            metric.setChecked(j in lanes)
        self.redraw()

    def redraw(self):
        if not self.series:
            return
        visible = tuple(i for i, m in enumerate(self.metrics) if m.isChecked())
        self.pair.setChecked(visible == (1, 2))
        self.offense.setChecked(visible == (0, NEUT))
        self.power.setChecked(visible == CAP_LANES)
        self.all_lines.setChecked(visible == ALL_LANES)
        self.chart.assign(self.series, self.view, visible)
        self.y_note.setText("电容趋势" if self.chart.cap_only else "战斗趋势")
        self.overview.assign(self.full, self.view, visible)

    def drill_down(self):
        if self.series:
            self.open_point(self.pin)
        elif self.replay:
            self.inspect.emit(next(iter(self.replay.tracks)), self.replay.now)

    def open_point(self, offset):
        self.locate(offset)
        f = self.series.fight
        self.inspect.emit(f.pilot, f.start + offset)

    def breakdown(self, mode=None):
        self.stop_preview()
        dlg = Breakdown(self.series, self.view, self, mode)
        if dlg.exec() and dlg.locate is not None:
            if dlg.lane != "events" and not self.metrics[dlg.lane].isChecked():
                self.metrics[dlg.lane].setChecked(True)
                self.redraw()
            self.locate(dlg.locate)
            self.chart.hover = self.pin
        dlg.deleteLater()

    def write_csv(self):
        self.stop_preview()
        name = "FleetScope-" + utc(self.series.fight.start + self.view.start, "%Y%m%d-%H%M%S") + ".csv"
        path, _ = QFileDialog.getSaveFileName(self, "导出所选区间的数值", name, "CSV (*.csv)")
        if not path:
            return
        path = Path(path)
        try:
            if path.suffix.lower() != ".csv" or path.resolve().is_relative_to(self.directory.resolve()):
                raise ValueError("请在游戏日志目录之外另存为 .csv 文件。")
            self.series.write_csv(path, self.view)
        except (ValueError, OSError) as ex:
            local_warning(self, ex)
            return
        self.hint.setText(f"已导出所选 {self.view.duration:,} 秒的数值，不含角色名与日志路径。")
