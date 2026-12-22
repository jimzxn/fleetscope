"""Local playback of the shared room table, including spectators and connection gaps."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QElapsedTimer, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
)

from .chrome import Scrubber
from .events import utc
from .inspector import Combo
from .monitor import ColumnMenu
from .profiles import ROOM_FIELDS, WINDOWS, MonitorLayout
from .room_dialog import RoomTable, _member_status
from .style import AMBER, AQUA, BG, CENTER, MUTED, NUM, WHITE, button, icon, label, line, pixmap
from .trend_chart import clock

_SPEEDS = (0.5, 1, 2, 5, 10, 30, 60)


def _time(ms):
    return f"{clock(ms // 1000)}.{ms // 100 % 10}"


class _Timeline(Scrubber):
    """Scrubber with millisecond offsets instead of whole game-log seconds."""

    def mouseMoveEvent(self, event):
        ms = self.position_to_time(event.position().x())
        self.setToolTip(f"{_time(ms)}   ·   {utc(self.base + ms // 1000)} UTC")
        if self.isSliderDown():
            self.setValue(ms)


def _describe(member, host):
    roles = []
    if host:
        roles.append("房主")
    if member["route"] == "本机":
        roles.append("本机")
    status = _member_status(member)
    if status:
        roles.append(status)
    if status != "离线":
        roles.append(f"{len(member['rows'])} 角色" if member["rows"] else "旁观")
    return member["name"] + "（" + " · ".join(roles) + "）"


class RoomViewer(QDialog):
    """A modal, read-only view. The caller owns the open recording."""

    def __init__(self, parent, recording):
        super().__init__(parent)
        self.recording = recording
        self.setWindowTitle(f"房间回放  ·  {recording.path.name}  ·  FleetScope")
        self.setWindowFlag(Qt.WindowType.WindowMinMaxButtonsHint)
        self.timer = QTimer(self)
        self.timer.setInterval(125)
        self.timer.timeout.connect(self._tick)
        self.elapsed = QElapsedTimer()
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)
        self.table = RoomTable()
        root.addLayout(self._header())
        root.addWidget(line())
        if recording.recovered or recording.log_gaps:
            warnings = []
            if recording.recovered:
                warnings.append("录制未正常结束，已恢复到最后一条完整记录。")
            if recording.log_gaps:
                warnings.append(f"战斗原文有 {recording.log_gaps:,} 次已知缺口，部分事件可能缺失。")
            self.recovery = label(" ".join(warnings), AMBER)
            root.addWidget(self.recovery)
        roster = QHBoxLayout()
        self.count = label("", AQUA, 13, True)
        self.people = label("", MUTED)
        members = QScrollArea()
        members.setFixedHeight(32)
        members.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        members.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        members.setWidget(self.people)
        self.people.setAutoFillBackground(False)
        roster.addWidget(self.count)
        roster.addWidget(members, 1)
        root.addLayout(roster)
        self.empty = label("", AMBER, 14)
        self.empty.setAlignment(CENTER)
        self.empty.setWordWrap(True)
        root.addWidget(self.empty, 1)
        root.addWidget(self.table, 1)
        root.addWidget(self._transport())
        screen = self.screen().availableGeometry()
        self.resize(min(1220, screen.width() - 30), min(600, screen.height() - 55))
        self._seek(0)

    def _header(self):
        row = QHBoxLayout()
        logo = label()
        logo.setPixmap(pixmap("brand", size=32))
        row.addWidget(logo)
        row.addWidget(label("房间回放", WHITE, 18, True))
        row.addWidget(label("离线", AMBER, 13, True))
        row.addStretch()
        self.review = button(" 全队复盘", "signal", kind="accent")
        self.review.setEnabled(self.recording.has_logs)
        if self.recording.has_logs:
            tip = "查看主动共享的战斗原文、曲线和区间明细"
            if self.recording.log_gaps:
                tip += f"。已知记录缺口 {self.recording.log_gaps} 次"
        else:
            self.review.setText("全队复盘 · 无原文")
            tip = "这份录制仅含房间统计。复盘曲线需要成员在录制时主动共享战斗原文。"
        self.review.setToolTip(tip)
        self.review.clicked.connect(self._review)
        row.addWidget(self.review)
        choose = button("监视列", tip="调整本次回放的显示列，不影响联机设置")
        labels = [s.replace("\n", " ") for s in self.table.COLUMNS]
        labels[5] = "承伤构成"
        self.columns = ColumnMenu(self.table, choose, MonitorLayout(list(ROOM_FIELDS)), ROOM_FIELDS, labels)
        row.addWidget(choose)
        self.periods = QButtonGroup(self)
        for width in WINDOWS:
            control = button(f"{width}s", tip=f"显示录制的 {width} 秒统计窗口", kind="window", check=True)
            self.periods.addButton(control, width)
            control.setChecked(width == 10)
            row.addWidget(control)
        self.periods.idClicked.connect(self._display)
        back = button(" 返回", "back", "关闭房间回放  Esc")
        back.clicked.connect(self.reject)
        row.addWidget(back)
        return row

    def _review(self):
        from .room_review import RoomReview

        self._pause()
        dialog = RoomReview(self, self.recording, self.periods.checkedId())
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _transport(self):
        panel = QFrame()
        panel.setObjectName("replay")
        box = QVBoxLayout(panel)
        box.setContentsMargins(10, 7, 10, 7)
        bar = QHBoxLayout()
        self.position = label("", AMBER, 14, True, NUM)
        self.position.setMinimumWidth(
            self.position.fontMetrics().horizontalAdvance(_time(self.recording.duration_ms))
        )
        self.track = _Timeline()
        self.track.setRange(0, self.recording.duration_ms)
        self.track.setSingleStep(1000)
        self.track.setPageStep(30_000)
        self.track.base = self.recording.started
        self.track.sliderPressed.connect(self._pause)
        self.track.valueChanged.connect(self._seek)
        bar.addWidget(self.position)
        bar.addWidget(self.track, 1)
        bar.addWidget(label(_time(self.recording.duration_ms), MUTED, 14, True, NUM))
        box.addLayout(bar)
        controls = QHBoxLayout()
        self.play = button(" 播放", "play", "播放或暂停  空格", kind="primary")
        self.play.clicked.connect(self._toggle)
        self.speed = Combo([f"{n}×" for n in _SPEEDS], 78)
        self.speed.setAccessibleName("房间回放速度")
        self.speed.setCurrentIndex(1)
        self.speed.currentIndexChanged.connect(self._anchor)
        self.stamp = label("", WHITE, 13, True, NUM)
        self.stamp.setToolTip("按录制端的开始时间和已播放时长显示")
        for step, key in ((-30, "Shift+Left"), (-1, "Left"), (1, "Right"), (30, "Shift+Right")):
            if step == 1:
                controls.addWidget(self.play)
            skip = button(f"{step:+d}s", tip=f"跳转 {step:+d} 秒   {key}")
            skip.clicked.connect(partial(self._step, step))
            controls.addWidget(skip)
            QShortcut(QKeySequence(key), self, skip.click)
        controls.addWidget(self.speed)
        controls.addStretch()
        controls.addWidget(self.stamp)
        box.addLayout(controls)
        QShortcut(QKeySequence("Space"), self, self.play.click)
        QShortcut(QKeySequence("Home"), self, partial(self._seek, 0))
        QShortcut(QKeySequence("End"), self, partial(self._seek, self.recording.duration_ms))
        return panel

    def _anchor(self):
        self.origin = self.track.value()
        self.elapsed.start()

    def _toggle(self):
        if self.timer.isActive():
            self._pause()
            return
        if self.track.value() == self.track.maximum():
            self._seek(0)
        if self.failed:
            return
        self._anchor()
        self.play.setText(" 暂停")
        self.play.setIcon(icon("pause", BG))
        self.timer.start()

    def _pause(self):
        self.timer.stop()
        self.play.setText(" 播放")
        self.play.setIcon(icon("play", BG))

    def _tick(self):
        ms = self.origin + int(self.elapsed.elapsed() * _SPEEDS[self.speed.currentIndex()])
        with QSignalBlocker(self.track):
            self.track.setValue(min(ms, self.track.maximum()))
        self._display()
        if self.track.value() == self.track.maximum():
            self._pause()

    def _step(self, seconds):
        self._seek(self.track.value() + seconds * 1000)

    def _seek(self, ms):
        self._pause()
        with QSignalBlocker(self.track):
            self.track.setValue(ms)
        self._display()

    def _display(self):
        ms = self.track.value()
        self.position.setText(_time(ms))
        self.stamp.setText(utc(self.recording.started + ms // 1000, "%Y.%m.%d  %H:%M:%S UTC"))
        try:
            members = self.recording.frame_at(ms)
            self.failed = False
        except (OSError, ValueError):
            self._pause()
            self.failed = True
            members = []
        self.play.setEnabled(not self.failed and self.recording.duration_ms > 0)
        period = self.periods.checkedId()
        # Repeated ticks inside a cached frame need only advance the playhead.
        if members is self.table.members and period == self.table.period:
            return
        _, count = self.table.display(members, period, playback=True)
        self.count.setText(f"{len(members)} 名成员" if members else "")
        roster = [_describe(m, i == 0) for i, m in enumerate(members)]
        self.people.setText("   ".join(roster))
        self.people.adjustSize()
        self.people.setToolTip(
            "\n".join(f"{title}   {m['route']}" for title, m in zip(roster, members, strict=True))
        )
        self.table.setVisible(bool(count))
        self.empty.setVisible(not count)
        if self.failed:
            self.empty.setText("无法读取此处的房间记录。请拖动时间轴查看其他时段，或检查文件是否完整。")
        elif not members:
            self.empty.setText("此处没有房间数据，可能正处于断线或录制中断期间。")
        elif not count:
            self.empty.setText("此时没有成员共享角色。")

    def hideEvent(self, event):
        self._pause()
        super().hideEvent(event)
