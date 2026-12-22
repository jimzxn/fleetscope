"""A single scrolling row of pilots for either monitor's folded view."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QToolTip

from .style import AA, AMBER, AQUA, BASE, CENTER, EDGE, MUTED, NUM, RIGHT, WHITE, drawtext, font
from .type_chart import paint_type_bars


@dataclass(slots=True)
class StripEntry:
    name: str
    value: str
    color: str
    tip: str = ""
    types: dict | None = None
    total: bool = False
    warning: bool = False


class MetricStrip(QAbstractScrollArea):
    def __init__(self):
        super().__init__()
        self.entries: list[StripEntry] = []
        self.empty = ""
        self.cell_width = 142
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(42)
        self.setMinimumWidth(135)
        self.setAccessibleName("角色监视横条，滚轮横向浏览")

    def display(self, entries: list[StripEntry], empty: str):
        self.entries = entries
        self.empty = empty
        self._layout()
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout()

    def _layout(self):
        # Values can change every tick. Only the viewport and roster size affect scrolling.
        width = self.viewport().width()
        count = len(self.entries)
        visible = max(1, min(count, width // 142))
        self.cell_width = max(1, width // visible)
        bar = self.horizontalScrollBar()
        bar.setPageStep(width)
        bar.setSingleStep(self.cell_width)
        bar.setRange(0, max(0, self.cell_width * count - width))

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        pixels, angle = event.pixelDelta(), event.angleDelta()
        delta = pixels.x() or pixels.y() or round((angle.x() or angle.y()) * self.cell_width / 120)
        if not delta or not bar.maximum():
            event.ignore()
            return
        bar.setValue(bar.value() - delta)
        event.accept()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index = (event.pos().x() + self.horizontalScrollBar().value()) // self.cell_width
            text = self.empty
            if 0 <= index < len(self.entries):
                entry = self.entries[index]
                text = f"{entry.name}  {entry.value}".rstrip()
                if entry.tip:
                    text += "\n" + entry.tip
            tip = "<qt>" + escape(text).replace("\n", "<br>") + "</qt>"
            QToolTip.showText(event.globalPos(), tip, self.viewport())
            return True
        return super().viewportEvent(event)

    def paintEvent(self, event):
        view = self.viewport()
        with QPainter(view) as p:
            p.setRenderHint(AA)
            p.fillRect(view.rect(), QColor(BASE))
            if not self.entries:
                drawtext(p, QRectF(view.rect()).adjusted(8, 0, -8, 0), self.empty, MUTED, 13, False, CENTER)
                return
            offset = self.horizontalScrollBar().value()
            width = self.cell_width
            for i in range(offset // width, len(self.entries)):
                x = i * width - offset
                if x >= view.width():
                    break
                self._paint_cell(p, self.entries[i], x, width, view.height())

    @staticmethod
    def _paint_cell(p, entry, x, width, height):
        if entry.warning:
            p.fillRect(x, 0, width, height, QColor("#382a20"))
            p.fillRect(x, 0, 3, height, QColor(AMBER))
        elif entry.total:
            p.fillRect(x, 0, width, height, QColor("#183439"))
        p.fillRect(x + width - 1, 5, 1, height - 10, QColor(EDGE))
        size = 18
        value_width = 80
        if entry.types is None:
            # Compact long status strings before taking space from the pilot's name.
            for size in (18, 16, 14, 12):
                p.setFont(font(size, True, NUM))
                value_width = max(58, p.fontMetrics().horizontalAdvance(entry.value) + 2)
                if value_width <= width - 64:
                    break
            value_width = min(width - 54, value_width)
        p.setFont(font(13, True))
        name_width = min(width - value_width - 24, p.fontMetrics().horizontalAdvance(entry.name) + 2)
        name = p.fontMetrics().elidedText(entry.name, Qt.TextElideMode.ElideMiddle, name_width)
        left = x + (width - name_width - value_width - 8) // 2
        color = AMBER if entry.warning else AQUA if entry.total else WHITE
        drawtext(p, QRectF(left, 0, name_width, height), name, color, 13, True)
        value_rect = QRectF(left + name_width + 8, 0, value_width, height)
        if entry.types is not None:
            paint_type_bars(p, value_rect.adjusted(0, 5, 0, -5), entry.types)
        else:
            drawtext(p, value_rect, entry.value, entry.color, size, True, RIGHT, NUM)
