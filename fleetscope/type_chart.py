"""Shared incoming-damage histogram for the fleet rows, inspector and battle selection."""

from __future__ import annotations

from math import ceil

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter
from PySide6.QtWidgets import QAbstractButton, QWidget

from .damage_types import EM_KI, MIXED, PROJECTILE, TYPE_BARS, UNASSIGNED, Split, type_bar, type_breakdown
from .style import (
    AA,
    AMBER,
    AQUA,
    BASE,
    BLUE,
    CENTER,
    DIM,
    EDGE,
    LILAC,
    MUTED,
    NONE,
    NUM,
    RED,
    RIGHT,
    WHITE,
    drawtext,
    rate,
    tone,
    total_text,
)

TYPE_COLORS = dict(zip(TYPE_BARS, (BLUE, RED, "#d2dce6", AMBER, LILAC, "#8096a9"), strict=True))
TYPE_HINT = "斜纹为按弹药或炮型比例估算的部分，未校正抗性。"
TYPE_ACTIONS = "单击柱形查看属性来源，双击表格行查看整笔命中。"


def profile_color(name: str):
    # Keep purple exclusive to damage that remains in the mixed bar.
    bar = type_bar(name)
    return AQUA if bar == MIXED and name not in (PROJECTILE, EM_KI, MIXED) else TYPE_COLORS[bar]


def type_tip(profiles, seconds):
    amounts, estimated = type_breakdown(profiles)
    total = sum(profiles.values())
    if not total:
        return f"{seconds:,} 秒内无承伤"
    lines = [f"承伤类型    {seconds:,} 秒    ·    {total_text(total)} HP"]
    for name in TYPE_BARS:
        hp = amounts[name]
        if not hp:
            continue
        part = f"    含估算 {total_text(estimated[name])} HP" if estimated[name] else ""
        lines.append(f"{name}    {total_text(hp)} HP    {hp / seconds:,.1f} DPS    {hp / total:.1%}{part}")
        if name in (MIXED, UNASSIGNED):
            for profile, value in profiles.items():
                if value and isinstance(profile, str) and type_bar(profile) == name:
                    lines.append(f"    {profile}    {total_text(value)} HP")
    if estimated:
        lines.extend(
            f"{profile.label}    {total_text(value)} HP"
            for profile, value in profiles.items()
            if isinstance(profile, Split) and profile.family and value
        )
        lines.append("斜纹为估算部分，已计入各柱。实际分布受弹药和抗性影响。")
    return "\n".join(lines)


def _paint_bar(p: QPainter, rect: QRectF, name: str, share_estimated: float, radius: float):
    """Hatch just the estimated top of the bar. The full height stays unchanged."""
    p.setPen(NONE)
    ry = min(radius, rect.height() / 2)
    p.setBrush(QColor(TYPE_COLORS[name]))
    p.drawRoundedRect(rect, radius, ry)
    if share_estimated:
        p.save()
        top = QRectF(rect)
        top.setHeight(rect.height() * share_estimated)
        p.setClipRect(top, Qt.ClipOperation.IntersectClip)
        p.setBrush(QBrush(tone(BASE, 165), Qt.BrushStyle.BDiagPattern))
        p.drawRoundedRect(rect, radius, ry)
        p.restore()


def type_key(p: QPainter, box: QRectF):
    """Single-character labels align with the same slots in every row."""
    step = box.width() / len(TYPE_BARS)
    for i, name in enumerate(TYPE_BARS):
        cell = QRectF(box.left() + i * step, box.top(), step, box.height())
        drawtext(p, cell, name[0], TYPE_COLORS[name], max(1, min(11, int(step))), True, CENTER, clip=False)


def paint_type_bars(p: QPainter, box: QRectF, profiles):
    """A full track is 100% of this row's HP, including unassigned damage."""
    amounts, estimated = type_breakdown(profiles)
    total = sum(profiles.values())
    if not total:
        drawtext(p, box, "—", DIM, 12, False, CENTER)
        return
    step = box.width() / len(TYPE_BARS)
    width = min(16, step * 0.66)
    p.setPen(NONE)
    for i, name in enumerate(TYPE_BARS):
        x = box.left() + (i + 0.5) * step - width / 2
        track = QRectF(x, box.top(), width, box.height())
        p.setBrush(tone(MUTED, 29))
        p.drawRoundedRect(track, 1.5, 1.5)
        if amounts[name]:
            height = max(1, box.height() * amounts[name] / total)
            track.setTop(box.bottom() - height)
            _paint_bar(p, track, name, estimated[name] / amounts[name], 1.5)


class TypeButton(QAbstractButton):
    """Small clickable chart inside the incoming DPS card."""

    def __init__(self, parent):
        super().__init__(parent)
        self.profiles = {}
        self.setAccessibleName("承伤 · 伤害类型")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def assign(self, profiles, seconds):
        self.profiles = profiles
        self.setToolTip(type_tip(profiles, seconds) + "\n点击查看伤害类型和来源")
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(AA)
            active = self.underMouse() or self.hasFocus()
            if active:
                p.fillRect(self.rect(), tone(BLUE, 22))
            drawtext(p, QRectF(0, 0, 26, self.height()), "类型", WHITE if active else MUTED, 11)
            paint_type_bars(p, QRectF(27, 2, self.width() - 27, self.height() - 4), self.profiles)


class TypeChart(QWidget):
    """Labeled bars and exact per-type readings for the active window or selection."""

    element_clicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(220, 110)
        self.setAccessibleName("承伤类型直方图")
        self.setMouseTracking(True)
        self.hover = -1
        self.pressed = -1
        self.assign({}, 1)

    def assign(self, profiles, seconds):
        self.amounts, self.estimated = type_breakdown(profiles)
        self.total = sum(profiles.values())
        self.seconds = seconds
        hint = type_tip(profiles, seconds)
        if self.total:
            hint += "\n单击柱形查看计入该属性的攻击者和伤害"
        self.setToolTip(hint)
        self.setAccessibleDescription(hint)
        self.update()

    def column_at(self, pos):
        if not 29 <= pos.y() < self.height():
            return -1
        left, step = self.slots()
        i = int((pos.x() - left) // step)
        return i if 0 <= i < len(TYPE_BARS) and self.amounts[TYPE_BARS[i]] else -1

    def mouseMoveEvent(self, event):
        self.hover = self.column_at(event.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.hover >= 0 else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed = self.column_at(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            i, self.pressed = self.pressed, -1
            if i >= 0 and i == self.column_at(event.position()):
                self.element_clicked.emit(TYPE_BARS[i])

    def leaveEvent(self, event):
        self.hover = -1
        self.update()

    def slots(self):
        left = 40 if self.width() >= 320 else 8
        return left, (self.width() - left - 8) / len(TYPE_BARS)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(AA)
            p.fillRect(self.rect(), QColor(BASE))
            w, h = self.width(), self.height()
            total = self.total
            if not total:
                drawtext(p, QRectF(self.rect()), "当前区间无承伤", MUTED, 13, False, CENTER)
                return
            title, value, color = "承伤类型", f"{self.seconds:,} 秒  ·  {total_text(total)} HP", WHITE
            if self.estimated:
                title = "占比估算"
            if self.hover >= 0 and self.amounts[TYPE_BARS[self.hover]]:
                title = TYPE_BARS[self.hover]
                hp = self.amounts[title]
                approx = "≈ " if self.estimated[title] else ""
                value = f"{approx}{total_text(hp)} HP  ·  {rate(hp / self.seconds)} DPS"
                if self.estimated[title] and w >= 480:
                    value += f"  ·  含估算 {total_text(self.estimated[title])} HP"
                color = TYPE_COLORS[title]
            drawtext(p, QRectF(12, 3, 67, 23), title, color, 13, True)
            drawtext(p, QRectF(75, 3, w - 87, 23), value, MUTED, 12, False, RIGHT)
            left, step = self.slots()
            bottom = h - 25
            height = bottom - 49
            width = min(56, step * 0.55)
            scale = ceil(5 * max(self.amounts.values()) / total) / 5
            for fraction in (0, 0.5, 1):
                y = bottom - height * fraction
                p.fillRect(QRectF(left, y, w - left - 8, 1), QColor(EDGE))
                if left > 8:
                    drawtext(
                        p,
                        QRectF(0, y - 9, left - 6, 18),
                        f"{scale * fraction:.0%}",
                        DIM,
                        11,
                        False,
                        RIGHT,
                        NUM,
                    )
            for i, name in enumerate(TYPE_BARS):
                x = left + i * step
                color = TYPE_COLORS[name]
                share = self.amounts[name] / total
                if i == self.hover:
                    p.fillRect(QRectF(x, 29, step, h - 29), tone(color, 20))
                text = QRectF(x, bottom + 2, step, 20)
                drawtext(
                    p, text, name, color if share else MUTED, 12 if step >= 39 else 11, bool(share), CENTER
                )
                if not share:
                    continue
                size = max(1, height * share / scale)
                bar = QRectF(x + (step - width) / 2, bottom - size, width, size)
                _paint_bar(p, bar, name, self.estimated[name] / self.amounts[name], 3)
                text.moveBottom(bottom - size - 1)
                pct = f"{share:.1%}" if step >= 50 else f"{share:.0%}"
                if pct in ("0%", "0.0%"):
                    pct = "<0.1%" if step >= 50 else "<1%"
                drawtext(p, text, pct, color, 12 if step >= 50 else 11, True, CENTER, NUM)
