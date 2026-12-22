"""Toolbar, playback transport, idle state and the quiet status line."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .events import utc
from .inspector import Combo
from .profiles import WINDOWS
from .style import (
    AA,
    AMBER,
    AQUA,
    BLUE,
    EDGE,
    EN,
    MUTED,
    NOBRUSH,
    NONE,
    RED,
    WHITE,
    button,
    font,
    icon,
    label,
    line,
    pen,
    pixmap,
    tone,
)


class Toolbar(QFrame):
    window_changed = Signal(int)

    def __init__(self):
        super().__init__()
        self.is_mini = False
        self.row = QHBoxLayout(self)
        h = self.row
        h.setContentsMargins(3, 2, 3, 2)
        h.setSpacing(7)
        self.mark = QLabel()
        self.brand = label("FleetScope", WHITE, 21, True, EN)
        self.brand.setToolTip("本机多角色战斗监控")
        h.addWidget(self.mark)
        h.addWidget(self.brand)
        h.addSpacing(5)
        self.status = label("实时监听", AQUA, 12, True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        h.addWidget(self.status)
        h.addStretch(1)
        self.caption = label("窗口", MUTED, 12)
        h.addWidget(self.caption)
        self.periods = QButtonGroup(self)
        switch = QFrame()
        switch.setObjectName("strip")
        sp = QHBoxLayout(switch)
        sp.setSpacing(0)
        sp.setContentsMargins(2, 2, 2, 2)
        for n in WINDOWS:
            b = button(f"{n}s", kind="window", check=True)
            b.setFixedWidth(46)
            b.setFont(font(13, True, EN))
            b.setToolTip(f"当前 {n} 秒与前 {n} 秒对比")
            self.periods.addButton(b, n)
            sp.addWidget(b)
        self.periods.idClicked.connect(self.window_changed)
        h.addWidget(switch)
        self.sep = line(True)
        self.sep.setFixedHeight(24)
        h.addSpacing(3)
        h.addWidget(self.sep)
        h.addSpacing(3)
        self.room = button(" 联机", "pilots", "创建或加入舰队房间  Ctrl+J", kind="accent")
        self.room.setFixedWidth(79)
        h.addWidget(self.room)
        self.history = button(" 回放", "clock", "选择日志或打开三角色演示  Ctrl+O")
        self.columns = button("监视列", tip="选择监视列，按住表头左右拖动排序")
        self.fold = button("收起", tip="收起为单指标横条，默认显示承伤 DPS")
        self.pin = button(" 置顶", "pin", "窗口置顶  Ctrl+T", check=True)
        self.compact = button(" 紧凑", "compact", "切换紧凑面板  Ctrl+M", check=True)
        self.options = button("", "gear", "监控设置与日志目录", kind="flat", size=20)
        for b in (self.history, self.columns, self.pin, self.compact, self.fold, self.options):
            h.addWidget(b)
        self.key = None

    def badge(self, mode):
        if mode == self.key:
            return
        self.key = mode
        color, bg, txt = {
            "demo": (AMBER, "#362c21", "演示回放"),
            "replay": (AMBER, "#362c21", "历史回放"),
            "live": (AQUA, "#12312f", "实时监听"),
            "start": (MUTED, "#192735", "正在连接"),
            "bad": (RED, "#361f26", "日志异常"),
        }[mode]
        self.status.setText("●  " + txt)
        self.status.setStyleSheet(f"color:{color};background:{bg};border-radius:6px;padding:5px 9px;")

    def mini(self, v):
        self.is_mini = v
        self.mark.setPixmap(pixmap("brand", AQUA, 26 if v else 35))
        self.brand.setFont(font(17 if v else 21, True, EN))
        self._fit_labels()
        self.row.setSpacing(4 if v else 7)
        self.compact.setIcon(icon("expand" if v else "compact", "#b9cfde"))
        for b, txt in ((self.history, " 回放"), (self.pin, " 置顶"), (self.compact, " 紧凑")):
            b.setText("" if v else txt)
            b.setFixedWidth(39 if v else 78)

    def _fit_labels(self):
        # Reserve room for the three fixed-width period buttons on narrow monitors.
        self.brand.setVisible(not self.is_mini and self.width() >= 980)
        self.caption.setVisible(not self.is_mini and self.width() >= 920)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_labels()


class Scrubber(QSlider):
    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setObjectName("timeline")
        self.setMinimumWidth(76)
        self.setAccessibleName("回放时间轴")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.base = 0

    def position_to_time(self, x):
        return min(self.maximum(), max(0, round((x - 7) / max(1, self.width() - 14) * self.maximum())))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self.setValue(self.position_to_time(e.position().x()))
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        t = self.position_to_time(e.position().x())
        self.setToolTip(utc(self.base + t, "%Y.%m.%d %H:%M:%S") + " UTC")
        if self.isSliderDown():
            self.setValue(t)
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.isSliderDown():
            self.setSliderDown(False)
            e.accept()
        else:
            super().mouseReleaseEvent(e)


class Transport(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("replay")
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 5, 10, 5)
        row.setSpacing(6)
        self.prev = button("", "prev", "上一事件  ←", kind="flat")
        self.play = button("", "play", "播放 / 暂停  空格")
        self.next = button("", "next", "下一事件  →", kind="flat")
        self.stamp = button("UTC", kind="flat")
        self.stamp.setFont(font(13, True, EN))
        self.stamp.setStyleSheet(
            "QPushButton {color:#ffc176;padding:3px 5px;} QPushButton:hover {background:#413627;}"
        )
        self.stamp.setMinimumWidth(64)
        self.track = Scrubber()
        self.speed = Combo(["0.5×", "1×", "2×", "5×", "10×", "30×", "60×"], 78)
        self.speed.setAccessibleName("回放速度")
        self.speed.setCurrentIndex(1)
        self.skip = QCheckBox("跳过空档")
        self.skip.setChecked(True)
        self.analysis = button(" 战斗复盘", "signal", "查看整场趋势与区间明细  Ctrl+B", kind="accent")
        self.live = button(" 回到实时", "back", "结束回放，回到实时监控  Ctrl+L", kind="accent")
        for b in (self.prev, self.play, self.next, self.stamp):
            row.addWidget(b)
        row.addWidget(self.track, 1)
        for b in (self.speed, self.skip, self.analysis, self.live):
            row.addWidget(b)
        self.was_playing = None
        self.hide()

    def attach(self, r):
        self.track.blockSignals(True)
        self.track.setRange(0, r.end - r.start)
        self.track.base = r.start
        self.track.setValue(r.now - r.start)
        self.track.blockSignals(False)
        self.speed.setCurrentIndex(1)
        self.skip.setChecked(True)
        self.show()

    def sync(self, r, mini=False):
        if r.playing != self.was_playing:
            self.was_playing = r.playing
            self.play.setIcon(icon("pause" if r.playing else "play", AMBER))
        self.skip.setVisible(not mini)
        self.analysis.setText(" 复盘" if mini else " 战斗复盘")
        self.stamp.setText(utc(r.now, "%H:%M:%S" if mini else "%Y.%m.%d  %H:%M:%S UTC"))
        self.stamp.setToolTip("点击跳转到指定 UTC 时间  Ctrl+G")
        if not self.track.isSliderDown():
            self.track.blockSignals(True)
            self.track.setValue(r.now - r.start)
            self.track.blockSignals(False)


class Radar(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(275, 235)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            p.translate(self.width() / 2, self.height() / 2)
            for size in (24, 47, 72, 98):
                p.setPen(pen("#233b49"))
                p.drawEllipse(QPointF(0, 0), size, size)
            for j in range(60):
                p.setPen(pen("#386170" if j % 5 == 0 else "#223947", 1.6 if j % 5 == 0 else 0.9))
                p.drawLine(QPointF(0, -104), QPointF(0, -110 if j % 5 == 0 else -106))
                p.rotate(6)
            for _ in range(4):
                p.setPen(pen(EDGE))
                p.drawLine(QPointF(0, -97), QPointF(0, -12))
                p.rotate(90)
            p.setPen(NONE)
            for j in range(41):
                p.setBrush(tone(AQUA, 42 - j))
                p.drawPie(QRectF(-97, -97, 194, 194), int((35 + j * 1.5) * 16), 24)
            p.setPen(pen(AQUA, 1.2))
            p.drawLine(QPointF(0, 0), QPointF(80, -56))
            for x, y, c in [(-37, 37, BLUE), (42, -35, AQUA), (22, 18, BLUE), (-63, -17, AMBER)]:
                p.setPen(NONE)
                p.setBrush(tone(c, 28))
                p.drawEllipse(QPointF(x, y), 8, 8)
                p.setBrush(QColor(c))
                p.drawEllipse(QPointF(x, y), 3, 3)
            p.setPen(pen(AQUA, 1.7))
            p.setBrush(NOBRUSH)
            p.drawEllipse(QPointF(0, 0), 6, 6)
        finally:
            p.end()


class Standby(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        h = QHBoxLayout(self)
        h.setContentsMargins(15, 12, 15, 12)
        h.setSpacing(20)
        self.art = Radar()
        h.addStretch()
        h.addWidget(self.art)
        msg = QVBoxLayout()
        msg.setSpacing(14)
        self.heading = label("等待游戏日志", WHITE, 23, True)
        self.explain = label("", MUTED, 13)
        self.explain.setWordWrap(True)
        self.explain.setMaximumWidth(445)
        self.explain.setMinimumWidth(300)
        self.explain.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        msg.addStretch()
        msg.addWidget(self.heading)
        msg.addWidget(self.explain)
        actions = QHBoxLayout()
        self.demo = button(" 三角色演示", "play", kind="primary")
        self.people = button(" 角色管理", "pilots")
        self.location = button(" 日志目录", "folder")
        for w in (self.demo, self.people, self.location):
            actions.addWidget(w)
        actions.addStretch()
        msg.addLayout(actions)
        msg.addStretch()
        h.addLayout(msg)
        h.addStretch()

    def show_state(self, reason, hidden):
        if reason:
            self.heading.setText("检查日志目录")
            self.explain.setText(reason + "。请选择 EVE 的 Gamelogs 文件夹，恢复访问后会自动继续监听。")
        elif hidden:
            self.heading.setText("没有可见角色")
            self.explain.setText("已识别的角色都被隐藏了。打开角色管理，取消隐藏即可恢复显示。")
        else:
            self.heading.setText("等待游戏写入日志")
            self.explain.setText(
                "进入游戏后，每个角色会自动占一行。也可以先在角色管理中从历史日志找回角色、预设配装，或用三角色演示检查面板。"
            )


class Status(QFrame):
    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self.info = label("", MUTED, 12)
        self.info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.folder = button("", "folder", "日志目录与监控设置", kind="flat")
        self.demo = button(" 三角色演示", "play", "使用内置的匿名示例", kind="flat", size=13)
        self.show_details = button(" 详情", "down", "展开当前角色详情", kind="flat", size=14)
        self.people = button("", "pilots", "管理角色与配装", kind="flat")
        self.rufa = button("Rufa", tip="同步选中角色的 Rufa 配装    Ctrl+Shift+R", kind="flat")
        self.clock = label("", MUTED, 12, False, EN)
        row.addWidget(self.folder)
        row.addWidget(self.info, 1)
        row.addWidget(self.demo)
        row.addWidget(self.show_details)
        row.addWidget(self.rufa)
        row.addWidget(self.people)
        row.addWidget(self.clock)
        self.setFixedHeight(30)
