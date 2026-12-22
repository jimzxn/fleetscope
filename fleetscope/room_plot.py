"""Pilot overlays sharing one inclusive UTC range and one scale per metric."""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from .events import utc
from .style import (
    AA,
    AQUA,
    BASE,
    BG,
    CENTER,
    DIM,
    EDGE,
    MUTED,
    NOBRUSH,
    NONE,
    NUM,
    RIGHT,
    WHITE,
    drawtext,
    pen,
    rate,
    tone,
)
from .trend_chart import grid_step, tick_text
from .trends import NAMES, NET, ROUND_LANES, UNITS


def _envelope(points, start, pixels_per_second):
    """Keep both extrema of each crowded pixel, in time order, plus the segment ends."""
    if len(points) <= 2 + 2 * (points[-1][0] - points[0][0]) * pixels_per_second:
        yield from points
        return
    yield points[0]
    column = int((points[0][0] - start + 0.5) * pixels_per_second)
    low = high = previous = 0
    for i, (at, value) in enumerate(points):
        x = int((at - start + 0.5) * pixels_per_second)
        if x != column:
            for index in sorted({low, high}):
                if index != previous:
                    yield points[index]
                    previous = index
            column = x
            low = high = i
        elif value < points[low][1]:
            low = i
        elif value > points[high][1]:
            high = i
    for index in sorted({low, high, len(points) - 1}):
        if index != previous:
            yield points[index]


def _vertical(p, bounds, x, color):
    p.setPen(pen(color))
    p.drawLine(QPointF(x, bounds.top()), QPointF(x, bounds.bottom()))


def _zero(box, lane):
    return box.center().y() if lane == NET else box.bottom()


class ComparisonPlot(QWidget):
    hovered = Signal(object)
    # EVE timestamps are absolute seconds and can exceed Qt's signed int range.
    pinned = Signal("qlonglong")
    selected = Signal("qlonglong", "qlonglong")
    reset = Signal()
    inspect = Signal("qlonglong")

    @staticmethod
    def minimum_for(count: int) -> int:
        return max(180, count * 54 + 27)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMinimumSize(310, self.minimum_for(0))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("全队曲线对比。拖选或滚轮缩放，右键恢复，双击查看战斗原文。")
        self.data = self.cache = None
        self.pilots = self.lanes = ()
        self.start = self.end = 0
        self.focus = ""
        self.pin = self.hover = self.drag = None
        self.graphs = {}

    def assign(self, data, colors, pilots, lanes, start, end, pin):
        self.hover = self.drag = None
        self.data, self.colors = data, colors
        self.pilots, self.lanes = pilots, lanes
        self.start, self.end, self.pin = start, end, pin
        self.setMinimumHeight(self.minimum_for(len(lanes)))
        self.setCursor(Qt.CursorShape.CrossCursor if self.active else Qt.CursorShape.ArrowCursor)
        self.cache = None
        self.graphs.clear()
        self.update()

    def set_pin(self, at):
        if at != self.pin:
            self.pin = at
            self.update()

    def highlight(self, pilot):
        if pilot != self.focus:
            self.focus = pilot
            self.update()

    def resizeEvent(self, event):
        self.cache = None
        super().resizeEvent(event)

    @property
    def active(self):
        return self.data is not None and bool(self.pilots and self.lanes) and self.start <= self.end

    @property
    def compact(self):
        return self.height() - 27 < 115 * len(self.lanes)

    def area(self):
        left = 116 if self.compact else 57
        return QRectF(left, 0, self.width() - left - 20, self.height() - 27)

    def pos_at(self, at):
        # Center points within their second so even the last repair interval is visible.
        box = self.area()
        return box.left() + box.width() * (at - self.start + 0.5) / max(1, self.end - self.start + 1)

    def time_at(self, x):
        box = self.area()
        offset = int((x - box.left()) * (self.end - self.start + 1) / box.width())
        return min(self.end, max(self.start, self.start + offset))

    def paintEvent(self, event):
        with QPainter(self) as p:
            if not self.active:
                p.fillRect(self.rect(), QColor(BASE))
                if not self.lanes:
                    text = "勾选指标以显示战斗曲线"
                elif not self.pilots:
                    text = "勾选角色以对比战斗曲线"
                else:
                    text = "当前没有可显示的战斗数据"
                drawtext(p, QRectF(self.rect()), text, MUTED, 14, False, CENTER)
                return
            dpr = self.devicePixelRatioF()
            if self.cache is None or self.cache.devicePixelRatio() != dpr:
                self.cache = QPixmap(self.size() * dpr)
                self.cache.setDevicePixelRatio(dpr)
                self.cache.fill(QColor(BASE))
                with QPainter(self.cache) as background:
                    self._static(background)
            p.drawPixmap(0, 0, self.cache)
            p.setRenderHint(AA)
            self._cursor(p)

    def _static(self, p):
        p.setRenderHint(AA)
        area = self.area()
        height = area.height() / len(self.lanes)
        self.cross_day = self.start // 86400 != self.end // 86400
        fmt = "%m.%d  %H:%M:%S" if self.cross_day else "%H:%M:%S"
        spacing = 112 if self.cross_day else 80
        divisions = min(self.end - self.start, max(1, int((area.width() - 45) / spacing)))
        ticks = []
        self.labels = []
        for i in range(divisions + 1):
            at = self.start + round((self.end - self.start) * i / max(1, divisions))
            x = self.pos_at(at)
            ticks.append(x)
            width = spacing - 20
            left = max(29, min(self.width() - width, x - width / 2))
            rect = QRectF(left, area.bottom(), width, 24)
            if not self.labels or rect.left() >= self.labels[-1][0].right():
                self.labels.append((rect, utc(at, fmt)))
        for index, lane in enumerate(self.lanes):
            top = index * height
            if self.compact:
                box = QRectF(area.left(), top + 9, area.width(), height - 18)
            else:
                box = QRectF(area.left(), top + 28, area.width(), height - 39)
                drawtext(p, QRectF(5, top, 44, 20), NAMES[lane], WHITE, 13, True)
                unit = QRectF(12 + 13 * len(NAMES[lane]), top, 40, 20)
                drawtext(p, unit, UNITS[lane], MUTED, 12, family=NUM)
            p.fillRect(box, QColor("#0c1621"))
            for x in ticks:
                _vertical(p, box, x, tone("#526a83", 60))
            # Read the compact rate index first. Generate coordinates for only
            # one segment at a time even in a long recording with many pilots.
            peaks = {pilot: self._peak(pilot, lane) for pilot in self.pilots}
            peak = max((value for value in peaks.values() if value is not None), default=None)
            scale = self._scale(p, box, lane, peak)
            traces = {}
            self.graphs[lane] = box, scale, traces
            if peak is None:
                note = f"没有可计算的{NAMES[lane]}轮次" if lane in ROUND_LANES else "这个时段没有可用数据"
                drawtext(p, box, note, MUTED, 12, False, CENTER)
                continue
            for pilot, value in peaks.items():
                if value is not None:
                    groups = self.data.paths(pilot, lane, self.start, self.end)
                    traces[pilot] = self._trace(box, scale, groups, lane)
                    self._draw(p, pilot, traces[pilot])

    def _scale(self, p, box, lane, peak):
        # Both sides of the net-capacitor axis have the same absolute scale.
        zero = _zero(box, lane)
        span = zero - box.top()
        divisions = min(3 if lane == NET else 6, max(1, int(span / (22 if self.compact else 32))))
        step = grid_step(peak or 0, divisions)
        for i in range(-divisions if lane == NET else 0, divisions + 1):
            y = zero - i * span / divisions
            p.setPen(pen(EDGE if i else "#496075"))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            if peak is not None:
                text = ("+" if lane == NET and i > 0 else "") + tick_text(i * step)
                rect = QRectF(box.left() - 57, y - 8, 49, 16)
                drawtext(p, rect, text, MUTED, 11, False, RIGHT, NUM)
        return span / (divisions * step)

    def _peak(self, pilot, lane):
        if hasattr(self.data, "peak"):
            return self.data.peak(pilot, lane, self.start, self.end)
        paths = self.data.paths(pilot, lane, self.start, self.end)
        return max((abs(v) for points in paths for _, v in points), default=None)

    def _trace(self, box, scale, groups, lane):
        stepped = lane in ROUND_LANES
        zero = _zero(box, lane)
        path = QPainterPath()
        points = QPolygonF()
        dx = box.width() / (self.end - self.start + 1)
        for group in groups:
            # Each group starts a fresh stroke. A gap is not a zero reading.
            if len(group) == 1:
                at, value = group[0]
                points.append(QPointF(self.pos_at(at), zero - value * scale))
                if not stepped:
                    continue
            for i, (at, value) in enumerate(_envelope(group, self.start, dx)):
                x = box.left() + (at - self.start + (0 if stepped else 0.5)) * dx
                y = zero - value * scale
                if i == 0:
                    path.moveTo(x, y)
                else:
                    if stepped:
                        path.lineTo(x, path.currentPosition().y())
                    path.lineTo(x, y)
            if stepped:
                path.lineTo(x + dx, y)
        return path, points

    def _draw(self, p, pilot, trace, focus=False):
        path, points = trace
        color = self.colors[pilot]
        p.setPen(pen(color, 2.7 if focus else 0 if path.elementCount() > 2 * self.width() else 1.8))
        p.setBrush(NOBRUSH)
        p.drawPath(path)
        if points:
            p.setPen(pen(color, 6 if focus else 4.5))
            p.drawPoints(points)

    def _cursor(self, p):
        area = self.area()
        at = self.hover if self.hover is not None else self.pin
        focus = self.focus if self.focus in self.pilots else ""
        if self.compact:
            for lane, (box, _, _) in self.graphs.items():
                y = box.center().y() - (24 if focus else 17)
                drawtext(p, QRectF(0, y, 56, 17), NAMES[lane], WHITE, 13, True, CENTER)
                drawtext(p, QRectF(0, y + 17, 56, 16), UNITS[lane], MUTED, 11, False, CENTER, NUM)
        if focus:
            for box, _, traces in self.graphs.values():
                p.fillRect(box.adjusted(-3, -3, 3, 3), tone(BG, 150))
                if focus in traces:
                    self._draw(p, focus, traces[focus], True)
        if at is None or not self.start <= at <= self.end:
            self._axis(p, area)
            return
        x = self.pos_at(at)
        dragging = self.drag is not None and self.drag != at
        for lane, (box, scale, traces) in self.graphs.items():
            if self.pin is not None and self.start <= self.pin <= self.end and self.pin != at:
                _vertical(p, box, self.pos_at(self.pin), tone(WHITE, 90))
            if dragging:
                anchor = self.pos_at(self.drag)
                p.fillRect(QRectF(min(anchor, x), box.top(), abs(anchor - x), box.height()), tone(AQUA, 35))
                _vertical(p, box, anchor, AQUA)
            _vertical(p, box, x, tone(WHITE, 160))
            for pilot in (focus,) if focus else traces:
                value = self.data.value(pilot, lane, at)
                color = self.colors[pilot]
                if focus:
                    if self.compact:
                        rect = QRectF(0, box.center().y() + 8, 56, 16)
                        drawtext(p, rect, rate(value), color, 12, True, CENTER, NUM)
                    else:
                        rect = QRectF(92, box.top() - 28, self.width() - 102, 20)
                        drawtext(p, rect, f"{pilot}    {rate(value)}", color, 12, True, RIGHT)
                if value is not None:
                    p.setBrush(QColor(color))
                    p.setPen(pen(BG, 1.5))
                    p.drawEllipse(QPointF(x, _zero(box, lane) - value * scale), 4.5, 4.5)
        stamp = utc(at, "%m.%d  %H:%M:%S" if self.cross_day else "%H:%M:%S")
        if dragging:
            stamp += f"   ·   {abs(self.drag - at) + 1:,} 秒"
        width = (112 if self.cross_day else 76) + (86 if dragging else 0)
        rect = QRectF(max(32, min(self.width() - width, x - width / 2)), area.bottom() + 1, width, 23)
        self._axis(p, area, rect)
        p.setBrush(QColor("#194441"))
        p.setPen(NONE)
        p.drawRoundedRect(rect, 5, 5)
        drawtext(p, rect, stamp, AQUA, 12, True, CENTER)

    def _axis(self, p, area, cursor=None):
        drawtext(p, QRectF(1, area.bottom(), 30, 24), "UTC", DIM, 11, True, family=NUM)
        for rect, text in self.labels:
            if cursor is None or not cursor.intersects(rect):
                drawtext(p, rect, text, MUTED, 11, False, CENTER, NUM)

    def _hover(self, at):
        if at != self.hover:
            self.hover = at
            self.hovered.emit(at)
            self.update()

    def mouseMoveEvent(self, event):
        if self.active:
            self._hover(self.time_at(event.position().x()))

    def leaveEvent(self, event):
        if self.drag is None:
            self._hover(None)

    def mousePressEvent(self, event):
        if not self.active:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.drag = None
            self.reset.emit()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.drag = self.time_at(event.position().x())
            self._hover(self.drag)

    def mouseReleaseEvent(self, event):
        if self.drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        start, self.drag = self.drag, None
        end = self.time_at(event.position().x())
        if abs(self.pos_at(end) - self.pos_at(start)) >= 4:
            self.selected.emit(min(start, end), max(start, end))
        else:
            self.pinned.emit(end)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.active and event.button() == Qt.MouseButton.LeftButton:
            self.drag = None
            self.inspect.emit(self.time_at(event.position().x()))

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.pixelDelta().y()
        if not delta or not self.active:
            event.ignore()
            return
        at = self.time_at(event.position().x())
        n = self.end - self.start + 1
        total = self.data.last - self.data.first + 1
        count = max(1, int(n * 0.75)) if delta > 0 else min(total, ceil(n / 0.75))
        ratio = (at - self.start + 0.5) / n
        start = max(self.data.first, min(self.data.last - count + 1, at - int(ratio * count)))
        if count != n:
            self.selected.emit(start, start + count - 1)
        event.accept()
