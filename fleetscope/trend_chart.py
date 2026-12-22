"""Shared-scale damage/repair canvas and an independent whole-fight range selector."""

from __future__ import annotations

from math import ceil, floor, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from .events import utc
from .style import (
    AA,
    AMBER,
    AQUA,
    BASE,
    BG,
    BLUE,
    CENTER,
    DIM,
    EDGE,
    LEFT,
    LILAC,
    MUTED,
    NOBRUSH,
    NONE,
    NUM,
    PINK,
    RED,
    RIGHT,
    WHITE,
    drawtext,
    fmt,
    font,
    pen,
    rate,
    tone,
)
from .trends import ALL_LANES, CAP_LANES, IN_NEUT, NAMES, NET, NEUT, ROUND_LANES, UNITS, Interval, Series

PALETTE = (BLUE, RED, AQUA, LILAC, AMBER, PINK, "#bcdb7d")
WEAPON_COLORS = {
    "炮台": BLUE,
    "无人机": AQUA,
    "导弹": AMBER,
    "立体炸弹": LILAC,
    "电弧投射器": PINK,
    "末日武器": RED,
    "其他": "#bcdb7d",
    "未知": MUTED,
}
BOUNDS = (63, 38)


def clock(t: int) -> str:
    m, s = divmod(t, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def grid_step(maximum: float, divisions: int) -> float:
    desired = max(maximum, 1) / divisions
    unit = 10 ** floor(log10(desired))
    return next(unit * n for n in (1, 1.25, 1.5, 2, 2.5, 3, 4, 5, 6, 7.5, 8, 10) if unit * n >= desired)


def tick_text(value: float) -> str:
    if value == 0:
        return "0"
    for limit, suffix in ((1e6, "M"), (1e4, "k")):
        if abs(value) >= limit:
            divisor = 1e6 if suffix == "M" else 1e3
            return f"{value / divisor:g}" + suffix
    return f"{value:g}"


def samples(values, pixels):
    """Keep extrema, in timestamp order, when many seconds occupy one pixel."""
    n = len(values)
    if n <= 2 * pixels:
        yield from enumerate(values)
        return
    for j in range(pixels):
        first = j * n // pixels
        last = (j + 1) * n // pixels
        indices = range(first, last)
        low = min(indices, key=values.__getitem__)
        high = max(indices, key=values.__getitem__)
        if j == 0 and first not in (low, high):
            yield first, values[first]
        if low > high:
            low, high = high, low
        yield low, values[low]
        if low != high:
            yield high, values[high]
        if j == pixels - 1 and last - 1 != high:
            yield last - 1, values[last - 1]


def _line(p, box, values, color, top, width=2.1, fill=0, signed=False, *, dashed=False, coverage=None):
    zero = box.center().y() if signed else box.bottom()
    scale = (zero - box.top()) / top
    p.setRenderHint(AA)
    if len(values) == 1:
        p.setPen(pen(BASE))
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(box.center().x(), zero - scale * values[0]), 4, 4)
        p.setBrush(NOBRUSH)
        return
    dx = box.width() / (len(values) - 1)
    x0 = box.left()
    path = QPainterPath()
    points = samples(values, max(1, int(box.width())))
    if coverage is None:
        path.moveTo(x0, zero - scale * values[0])
        for i, number in points:
            if i:
                path.lineTo(x0 + i * dx, zero - scale * number)
    else:
        # Hold each round's rate constant until the next start. Break the
        # stroke in uncovered gaps instead of implying a measured zero.
        previous = None
        for i, number in points:
            x = x0 + i * dx
            if previous is not None:
                path.lineTo(x, previous)
            if coverage[i]:
                y = zero - scale * number
                if previous is None:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
                previous = y
            else:
                previous = None
    if coverage is None and fill and dx >= 0.8:
        area = QPainterPath(path)
        area.lineTo(box.right(), zero)
        area.lineTo(box.left(), zero)
        area.closeSubpath()
        gradient = QLinearGradient(0, box.top(), 0, box.bottom())
        gradient.setColorAt(0, tone(color, fill))
        gradient.setColorAt(1, tone(color, 5))
        p.fillPath(area, gradient)
    # Dense overlapping strokes are both illegible and expensive to rasterize.
    # A cosmetic pen retains the per-pixel envelope and uses Qt's fast line path.
    stroke = pen(color, width)
    if dashed:
        stroke.setDashPattern([3.5, 2.5])
    if dx < 1.25:
        stroke.setWidth(0)
    p.setPen(stroke)
    p.setBrush(NOBRUSH)
    p.drawPath(path)


def _hline(p, box, y, color=EDGE):
    p.setPen(pen(color))
    p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))


def _vline(p, box, x, color=EDGE, width=1):
    p.setPen(pen(color, width))
    p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))


def _x(box, i, n):
    return box.left() + box.width() * i / (n - 1) if n > 1 else box.center().x()


def _index(box, x, n):
    return min(n - 1, max(0, round((x - box.left()) * (n - 1) / box.width())))


class DamageChart(QWidget):
    """Compare weapon classes at the same scale and UTC second in the details dialog."""

    located = Signal(int)

    def __init__(self, series: Series, view: Interval, *, incoming=False):
        super().__init__()
        self.incoming = incoming
        self.start = series.fight.start + view.start
        self.view = view
        self.hover = None
        self.curves = series.damage_curves(view, incoming=incoming)
        self.step = grid_step(max((max(values) for values in self.curves.values()), default=0), 2)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName(("承伤" if incoming else "输出") + "伤害分类趋势，双击定位到所选时刻")
        self.setFixedHeight(170 if len(self.curves) <= 4 else 198)

    def area(self):
        return QRectF(56, self.height() - 132, self.width() - 94, 100)

    def mouseMoveEvent(self, event):
        self.hover = _index(self.area(), event.position().x(), self.view.duration)
        self.update()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.area().contains(event.position()):
            i = _index(self.area(), event.position().x(), self.view.duration)
            self.located.emit(self.view.start + i)

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            box = self.area()
            p.fillRect(self.rect(), QColor(BASE))
            p.fillRect(box, QColor("#0e1823"))
            p.setRenderHint(AA)
            heading = f"DPS  ·  {self.view.window} 秒平滑"
            if self.hover is not None:
                heading = utc(self.start + self.hover) + "   ·   DPS"
            drawtext(p, QRectF(12, 4, 109, 22), heading, WHITE, 12, True)
            x, y = 124, 4
            for name, values in self.curves.items():
                text = name if self.hover is None else f"{name}  {rate(values[self.hover])}"
                p.setFont(font(12, True))
                size = p.fontMetrics().horizontalAdvance(text) + 24
                if x + size > self.width():
                    x, y = 12, y + 24
                drawtext(p, QRectF(x, y, size, 22), text, WEAPON_COLORS[name], 12, True)
                x += size
            for i in range(3):
                y = box.bottom() - box.height() * i / 2
                _hline(p, box, y)
                drawtext(
                    p,
                    QRectF(0, y - 9, box.left() - 9, 18),
                    tick_text(i * self.step),
                    MUTED,
                    11,
                    False,
                    RIGHT,
                    NUM,
                )
            n = self.view.duration
            steps = min(n - 1, 5)
            for i in range(steps + 1):
                sec = round((n - 1) * i / max(steps, 1))
                x = _x(box, sec, n)
                _vline(p, box, x, tone(EDGE, 152))
                drawtext(
                    p,
                    QRectF(x - 34, box.bottom() + 4, 68, 20),
                    utc(self.start + sec),
                    MUTED,
                    11,
                    False,
                    CENTER,
                    NUM,
                )
            for name, values in self.curves.items():
                _line(p, box, values, WEAPON_COLORS[name], self.step * 2, 1.8, 22)
            if self.hover is not None:
                x = _x(box, self.hover, n)
                _vline(p, box, x, tone(WHITE, 175))
                for name, values in self.curves.items():
                    y = box.bottom() - box.height() * values[self.hover] / (2 * self.step)
                    p.setPen(pen(BASE))
                    p.setBrush(QColor(WEAPON_COLORS[name]))
                    p.drawEllipse(QPointF(x, y), 4, 4)
        finally:
            p.end()


class TrendChart(QWidget):
    selected = Signal(int, int)
    located = Signal(int)
    inspect = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(350, 195)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("所选时间的趋势图。拖选放大，滚轮缩放，右键回到整场。")
        self.series: Series | None = None
        self.view: Interval | None = None
        self.visible = ALL_LANES
        self.cap_lanes = ()
        self.cap_only = self.cap_signed = False
        self.hover = self.pinned = self.drag = None
        self.follow = False
        self.cache = None
        self.top = self.cap_top = 1

    def assign(self, series: Series, view: Interval, visible: tuple[int, ...]):
        if self.series is not series or (self.view.start, self.view.end) != (view.start, view.end):
            self.hover = self.drag = None
        self.series, self.view, self.visible = series, view, visible
        self.cap_lanes = tuple(j for j in visible if j in CAP_LANES and view.stats[j].peak)
        self.cap_signed = NET in self.cap_lanes
        self.cap_only = bool(self.cap_lanes) and not any(
            view.stats[j].peak for j in visible if j not in CAP_LANES
        )
        self.cache = None
        self.update()

    def boxes(self):
        left, right = BOUNDS
        w = self.width() - left - right
        if self.cap_only:
            area = QRectF(left, 15, w, self.height() - 68)
            return area, area
        cap_height = min(96, max(48, self.height() * 0.23)) if self.cap_lanes else 0
        h = self.height() - cap_height - (75 if cap_height else 68)
        main = QRectF(left, 15, w, h)
        cap = QRectF(left, main.bottom() + 28, w, cap_height)
        return main, cap

    def pos_at(self, offset):
        return _x(self.boxes()[0], offset - self.view.start, self.view.duration)

    def offset_at(self, x):
        return _index(self.boxes()[0], x, self.view.duration) + self.view.start

    def resizeEvent(self, event):
        self.cache = None
        super().resizeEvent(event)

    def paintEvent(self, event):
        if not self.view:
            return
        p = QPainter(self)
        try:
            dpr = self.devicePixelRatioF()
            if self.cache is None or self.cache.devicePixelRatio() != dpr:
                self.cache = QPixmap(self.size() * dpr)
                self.cache.setDevicePixelRatio(dpr)
                self.cache.fill(QColor(BASE))
                background = QPainter(self.cache)
                try:
                    self._static(background)
                finally:
                    background.end()
            p.drawPixmap(0, 0, self.cache)
            p.setRenderHint(AA)
            self._cursor(p)
        finally:
            p.end()

    def _power_axis(self, p, cap):
        peak = max(abs(self.view.stats[j].peak) for j in self.cap_lanes)
        divisions = (2 if self.cap_signed else 4) if cap.height() >= 130 else 1
        step = grid_step(peak, divisions)
        self.cap_top = divisions * step
        zero = cap.center().y() if self.cap_signed else cap.bottom()
        color = (
            PALETTE[self.cap_lanes[0]] if len(self.cap_lanes) == 1 else AMBER if self.cap_signed else MUTED
        )
        for i in range(-divisions if self.cap_signed else 0, divisions + 1):
            y = zero - (zero - cap.top()) * i / divisions
            _hline(p, cap, y, "#4b4339" if i == 0 else "#253242")
            if self.cap_signed and i == 0:
                continue
            text = ("+" if self.cap_signed and i > 0 else "") + tick_text(i * step)
            drawtext(p, QRectF(0, y - 8, cap.left() - 11, 16), text, color, 11, False, RIGHT, NUM)
        y = zero if self.cap_signed else cap.top() + cap.height() / (2 * divisions)
        drawtext(p, QRectF(0, y - 8, cap.left() - 11, 16), "GJ/s", MUTED, 11, True, RIGHT, NUM)

    def _static(self, p):
        main, cap = self.boxes()
        v = self.view
        full = (
            main.united(cap)
            if cap.height() and not self.cap_only
            else QRectF(main.left(), main.top(), main.width(), main.height() + 26)
        )
        p.setRenderHint(AA)
        p.fillRect(main, QColor("#0e1823"))
        primary = [k for k in self.visible if k not in CAP_LANES]
        maximum = max((v.stats[i].peak for i in primary), default=0)
        divisions = 5 if main.height() > 205 else 4 if main.height() > 138 else 3
        step = grid_step(maximum, divisions)
        self.top = step * divisions
        if not self.cap_only:
            for i in range(divisions + 1):
                y = main.bottom() - i * main.height() / divisions
                _hline(p, main, y, "#2d4050" if i == 0 else "#213142")
                drawtext(
                    p,
                    QRectF(0, y - 11, main.left() - 11, 22),
                    tick_text(i * step),
                    MUTED,
                    12,
                    False,
                    RIGHT,
                    NUM,
                )
        if cap.height():
            p.fillRect(cap, QColor("#0e1823"))
            self._power_axis(p, cap)
        marks_y = main.bottom() + 14
        drawtext(p, QRectF(1, marks_y - 9, main.left() - 12, 18), "事件", DIM, 11, False, RIGHT)
        _hline(p, main, marks_y, "#213142")
        den = min(v.duration - 1, max(2, int(main.width() / 101)))
        for j in range(den + 1):
            i = round((v.duration - 1) * j / max(1, den))
            x = _x(main, i, v.duration)
            _vline(p, full, x, tone("#536981", 50))
            drawtext(
                p,
                QRectF(x - 35, self.height() - 26, 70, 22),
                utc(self.series.fight.start + i + v.start),
                MUTED,
                12,
                False,
                CENTER,
                NUM,
            )
        for index, marks in self.series.marks.items():
            if not v.start <= index <= v.end:
                continue
            x = self.pos_at(index)
            low = "电容不足" in marks
            color = AMBER if low else LILAC
            p.setPen(pen(color, 1.3))
            p.setBrush(tone(color, 82))
            p.save()
            p.translate(x, marks_y)
            p.rotate(45)
            p.drawRect(QRectF(-3, -3, 6, 6))
            p.restore()
        p.setBrush(NOBRUSH)
        for j in (0, 3, 1, 2):
            if j in primary and v.stats[j].peak > 0:
                _line(
                    p,
                    main,
                    v.curves[j],
                    PALETTE[j],
                    self.top,
                    2.3 if j in (1, 2) else 1.9,
                    44 if j in (1, 2) else 14,
                    coverage=v.coverage.get(j),
                )
        if not maximum and not self.cap_lanes:
            message = "区间内无已选曲线的数值记录"
            if any(j in ROUND_LANES and v.stats[j].total and not v.stats[j].covered for j in self.visible):
                message = "未见下一轮，已计入总量"
            elif any(j in ROUND_LANES and v.stats[j].covered for j in self.visible):
                message = "所选曲线在此区间内的速率为零"
            drawtext(p, main, message, MUTED, 13, False, CENTER)
        for j in self.cap_lanes:
            _line(
                p,
                cap,
                v.curves[j],
                PALETTE[j],
                self.cap_top,
                1.9,
                35,
                self.cap_signed,
                dashed=j == IN_NEUT and NEUT in self.cap_lanes,
                coverage=v.coverage.get(j),
            )

    def _cursor(self, p):
        v = self.view
        main, cap = self.boxes()
        full = main.united(cap) if cap.height() and not self.cap_only else main.adjusted(0, 0, 0, 26)
        if self.drag is not None and self.hover is not None and self.hover != self.drag:
            lo, hi = sorted((self.drag, self.hover))
            a, b = self.pos_at(lo), self.pos_at(hi)
            p.fillRect(QRectF(a, full.top(), b - a, full.height()), tone(AQUA, 35))
            for x in (a, b):
                _vline(p, full, x, AQUA)
            text = f"{clock(lo)} – {clock(hi)}   ·   {hi - lo + 1} 秒"
            rect = QRectF(max(4, min(self.width() - 188, (a + b) / 2 - 92)), main.top() + 7, 184, 28)
            p.fillRect(rect, tone(BG, 235))
            drawtext(p, rect, text, AQUA, 12, True, CENTER)
            return
        if self.pinned is not None and v.start <= self.pinned <= v.end:
            x = self.pos_at(self.pinned)
            _vline(p, full, x, tone(WHITE, 130))
            p.setPen(NONE)
            p.setBrush(QColor(WHITE))
            p.drawEllipse(QPointF(x, main.top()), 3, 3)
        offset = self.pinned if self.follow and self.hover is None else self.hover
        if offset is None or not v.start <= offset <= v.end:
            return
        i = offset - v.start
        x = self.pos_at(offset)
        _vline(p, full, x, tone(WHITE, 185), 1.15)
        for lane in self.visible:
            val = v.curves[lane][i]
            if val:
                if lane in CAP_LANES:
                    zero = cap.center().y() if self.cap_signed else cap.bottom()
                    y = zero - (zero - cap.top()) * val / self.cap_top
                else:
                    y = main.bottom() - main.height() * val / self.top
                p.setPen(pen(BASE, 1.5))
                p.setBrush(QColor(PALETTE[lane]))
                p.drawEllipse(QPointF(x, y), 4.3, 4.3)
        marks = self.series.marks.get(offset, {})
        lines = "  ·  ".join(k + (f" ×{n}" if n > 1 else "") for k, n in marks.items())
        efficiencies = {}
        start = offset - v.window + 1
        for lane in self.visible:
            if lane == 2:
                use = self.series.received_efficiency(start, offset)
            elif lane == 3:
                use = self.series.efficiency(start, offset)
            elif lane in (NEUT, IN_NEUT):
                use = self.series.neut_efficiency(start, offset, incoming=lane == IN_NEUT)
            else:
                continue
            if use.attempts:
                efficiencies[lane] = use.efficiency
        damage = []
        class_lane = 0 if self.visible in ((0,), (0, NEUT)) else 1 if self.visible in ((1,), (1, 2)) else None
        if class_lane is not None and v.curves[class_lane][i]:
            totals = self.series.damage_totals(offset - v.window + 1, offset, incoming=class_lane == 1)
            damage = sorted(((k, n / v.window) for k, n in totals.items() if n), key=lambda item: -item[1])
        rows = len(self.visible) + bool(lines)
        room = (self.height() - 46) // 17
        terms = {}
        for lane in self.visible:
            if lane in ROUND_LANES and v.coverage[lane][i]:
                terms[lane] = self.series.round_terms(lane, offset)
        if rows + len(terms) + bool(damage) <= room:
            rows += len(terms)
        else:
            terms.clear()
        inline = rows + len(efficiencies) + bool(damage) > room
        width = min(261 if inline else 225, self.width() - 15)
        if not inline:
            rows += len(efficiencies)
        available = max(1, (self.height() - 46) // 17 - rows)
        if len(damage) > available:
            rest = sum(value for _, value in damage[available - 1 :])
            damage = damage[: available - 1] + [("其余合计", rest)]
        rows += len(damage)
        spacing = min(21, (self.height() - 46) // rows)
        height = 36 + spacing * rows
        left = x + 13 if x <= main.center().x() else x - width - 13
        box = QRectF(
            max(3, min(self.width() - width - 3, left)), min(21, self.height() - height - 4), width, height
        )
        p.setPen(pen("#475e72"))
        p.setBrush(tone("#111e2b", 247))
        p.drawRoundedRect(box, 7, 7)
        txt = QRectF(box.left() + 12, box.top() + 5, box.width() - 24, 21)
        drawtext(p, txt, utc(self.series.fight.start + offset) + "  UTC", WHITE, 13, True, LEFT, NUM)
        drawtext(p, txt, "+" + clock(offset), MUTED, 12, False, RIGHT, NUM)
        for lane in self.visible:
            txt.translate(0, spacing)
            caption = NAMES[lane] + ("轮均" if lane in ROUND_LANES else "")
            if inline and lane in efficiencies:
                caption += "  " + efficiencies[lane]
            drawtext(p, txt, caption, PALETTE[lane], 12, True)
            drawtext(
                p,
                txt,
                fmt(v.rate_at(lane, offset), sign=lane == NET, digits=2 if lane in ROUND_LANES else 1)
                + "  "
                + UNITS[lane],
                WHITE,
                13,
                True,
                RIGHT,
                NUM,
            )
            if lane == class_lane:
                for name, value in damage:
                    txt.translate(0, spacing)
                    drawtext(p, txt, "   ·  " + name, MUTED, 12)
                    drawtext(p, txt, fmt(value) + "  DPS", MUTED, 12, False, RIGHT, NUM)
            if lane in terms:
                parts = terms[lane]
                txt.translate(0, spacing)
                if len(parts) == 1:
                    amount, seconds = parts[0]
                    unit = "GJ" if lane in CAP_LANES else "HP"
                    explanation = f"{amount:,.2f}".rstrip("0").rstrip(".") + f" {unit} ÷ {seconds} 秒"
                else:
                    explanation = f"{len(parts)} 组分别计时后相加"
                drawtext(p, txt, "   ·  本轮", MUTED, 12)
                drawtext(p, txt, explanation, MUTED, 12, False, RIGHT)
        if not inline:
            for lane, pct in efficiencies.items():
                txt.translate(0, spacing)
                caption = NAMES[lane] + ("有效率" if lane in (2, 3) else "效率")
                drawtext(p, txt, caption, PALETTE[lane], 12, True)
                drawtext(p, txt, pct, WHITE, 13, True, RIGHT)
        if lines:
            txt.translate(0, spacing)
            drawtext(p, txt, lines, AMBER, 12)

    def mouseMoveEvent(self, event):
        if self.view:
            self.hover = self.offset_at(event.position().x())
            self.update()

    def leaveEvent(self, event):
        if self.drag is None:
            self.hover = None
            self.update()

    def mousePressEvent(self, event):
        if not self.view:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.selected.emit(0, self.series.length - 1)
        elif event.button() == Qt.MouseButton.LeftButton:
            self.hover = self.drag = self.offset_at(event.position().x())
            self.update()

    def mouseReleaseEvent(self, event):
        if self.drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        last = self.offset_at(event.position().x())
        first, self.drag = self.drag, None
        if abs(self.pos_at(last) - self.pos_at(first)) >= 4:
            self.selected.emit(min(first, last), max(first, last))
        else:
            self.located.emit(last)
        self.update()

    def mouseDoubleClickEvent(self, event):
        if self.view and event.button() == Qt.MouseButton.LeftButton:
            self.drag = self.hover = None
            self.inspect.emit(self.offset_at(event.position().x()))

    def wheelEvent(self, event):
        if not self.view or not event.angleDelta().y():
            return
        hover = self.offset_at(event.position().x())
        v = self.view
        n = v.duration
        new_n = (
            max(1, int(n * 0.74)) if event.angleDelta().y() > 0 else min(self.series.length, ceil(n / 0.74))
        )
        ratio = (hover - v.start) / (n - 1) if n > 1 else 0.5
        start = max(0, min(self.series.length - new_n, round(hover - ratio * (new_n - 1))))
        self.selected.emit(start, start + new_n - 1)
        event.accept()


class Overview(QWidget):
    """The selection uses second edges, so a one-second range still has two handles."""

    selected = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(350, 48)
        self.setMaximumHeight(68)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMouseTracking(True)
        self.setAccessibleName("整场范围选择。拖动两端更改时间，拖动中间平移。")
        self.view = None
        self.visible = ()
        self.start = self.end = 0
        self.drag = None
        self.cache = None

    def assign(self, full, view, visible):
        if self.view is not full or self.visible != visible:
            self.cache = None
        self.view = full
        self.visible = visible
        self.start, self.end = view.start, view.end
        self.update()

    def area(self):
        return QRectF(BOUNDS[0], 5, self.width() - sum(BOUNDS), self.height() - 10)

    def edge(self, index):
        box = self.area()
        return box.left() + box.width() * index / self.view.duration

    def at(self, x):
        box = self.area()
        return max(0, min(self.view.duration, round((x - box.left()) * self.view.duration / box.width())))

    def resizeEvent(self, event):
        self.cache = None
        super().resizeEvent(event)

    def paintEvent(self, event):
        if not self.view:
            return
        p = QPainter(self)
        try:
            p.setRenderHint(AA)
            box = self.area()
            dpr = self.devicePixelRatioF()
            if self.cache is None or self.cache.devicePixelRatio() != dpr:
                self.cache = QPixmap(self.size() * dpr)
                self.cache.setDevicePixelRatio(dpr)
                self.cache.fill(QColor(BASE))
                q = QPainter(self.cache)
                try:
                    drawtext(
                        q,
                        QRectF(0, box.top(), box.left() - 15, box.height() / 2),
                        "整场",
                        MUTED,
                        12,
                        True,
                        RIGHT,
                    )
                    drawtext(
                        q,
                        QRectF(0, box.center().y() - 1, box.left() - 15, box.height() / 2),
                        clock(self.view.duration),
                        DIM,
                        11,
                        False,
                        RIGHT,
                        NUM,
                    )
                    q.fillRect(box, QColor("#0a131e"))
                    lanes = [j for j in self.visible if j not in CAP_LANES and self.view.stats[j].peak]
                    power = [j for j in self.visible if j in CAP_LANES and self.view.stats[j].peak]
                    above = box.adjusted(0, 3, 0, -3)
                    below = QRectF(above)
                    if lanes and power:
                        above.setHeight(above.height() * 0.65)
                        below.setTop(above.bottom() + 3)
                    top = max((self.view.stats[j].peak for j in lanes), default=1)
                    for lane in lanes:
                        _line(
                            q,
                            above,
                            self.view.curves[lane],
                            PALETTE[lane],
                            top,
                            1.1,
                            70,
                            coverage=self.view.coverage.get(lane),
                        )
                    cap_top = max((abs(self.view.stats[j].peak) for j in power), default=1)
                    for lane in power:
                        _line(
                            q,
                            below,
                            self.view.curves[lane],
                            PALETTE[lane],
                            cap_top,
                            1.2,
                            45,
                            NET in power,
                            dashed=lane == IN_NEUT and NEUT in power,
                            coverage=self.view.coverage.get(lane),
                        )
                finally:
                    q.end()
            p.drawPixmap(0, 0, self.cache)
            a, b = self.edge(self.start), self.edge(self.end + 1)
            p.fillRect(QRectF(box.left(), box.top(), a - box.left(), box.height()), tone(BG, 188))
            p.fillRect(QRectF(b, box.top(), box.right() - b, box.height()), tone(BG, 188))
            p.setPen(pen(AQUA, 1.1))
            p.setBrush(tone(AQUA, 15))
            p.drawRect(QRectF(a, box.top(), b - a, box.height()))
            for x in (a - 4, b + 4):
                p.setPen(NONE)
                p.setBrush(QColor(AQUA))
                p.drawRoundedRect(QRectF(x - 5, box.top() - 1, 10, box.height() + 2), 3, 3)
                p.setPen(pen("#165148", 1.6))
                p.drawLine(QPointF(x, box.center().y() - 6), QPointF(x, box.center().y() + 6))
        finally:
            p.end()

    def mode(self, x):
        a, b = self.edge(self.start), self.edge(self.end + 1)
        if min(abs(x - a), abs(x - b)) < 11:
            return "left" if x <= (a + b) / 2 else "right"
        return "move" if a <= x <= b else "new"

    def mousePressEvent(self, event):
        if not self.view:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self.selected.emit(0, self.view.duration - 1)
            return
        x = event.position().x()
        self.drag = self.mode(x), self.at(x), self.start, self.end

    def mouseMoveEvent(self, event):
        if not self.view:
            return
        x = event.position().x()
        if self.drag:
            self._slide(x)
        else:
            self.setCursor(
                {"move": Qt.CursorShape.OpenHandCursor, "new": Qt.CursorShape.CrossCursor}.get(
                    self.mode(x), Qt.CursorShape.SizeHorCursor
                )
            )

    def _slide(self, x):
        mode, origin, a, b = self.drag
        current = self.at(x)
        if mode == "move":
            delta = max(-a, min(self.view.duration - 1 - b, current - origin))
            a, b = a + delta, b + delta
        elif mode == "left":
            a = max(0, min(a + current - origin, b))
        elif mode == "right":
            b = min(self.view.duration - 1, max(b + current - origin, a))
        else:
            a, b = sorted((min(self.view.duration - 1, origin), min(self.view.duration - 1, current)))
        if (a, b) != (self.start, self.end):
            self.selected.emit(a, b)

    def mouseReleaseEvent(self, event):
        if self.drag:
            self._slide(event.position().x())
            self.drag = None
