"""Shared visual system. All icons are original, resolution-independent Qt paths."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton

BG = "#0b111a"
BASE = "#101923"
CARD = "#131f2b"
LIFT = "#192735"
EDGE = "#263645"
MUTED = "#91a6b8"
DIM = "#657d92"
WHITE = "#edf5fc"
AQUA = "#53e2c5"
BLUE = "#75b8ff"
RED = "#ff837e"
AMBER = "#ffc176"
LILAC = "#b8a0ff"
PINK = "#ff99d1"
CN = "Microsoft YaHei UI"
EN = "Segoe UI"
NUM = "Segoe UI"
CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
RIGHT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
AA = QPainter.RenderHint.Antialiasing
NONE = Qt.PenStyle.NoPen
NOBRUSH = Qt.BrushStyle.NoBrush


def configure(app: QApplication):
    if app.platformName() == "offscreen":
        win = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for file in (
            "msyh.ttc",
            "msyhbd.ttc",
            "segoeui.ttf",
            "segoeuib.ttf",
            "seguisb.ttf",
            "consola.ttf",
            "consolab.ttf",
        ):
            if (win / file).exists():
                QFontDatabase.addApplicationFont(str(win / file))
    app.setStyle("Fusion")
    app.setFont(font(13))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(brand_icon())


@lru_cache(maxsize=128)
def font(px: int, bold=False, family=CN):
    f = QFont(family)
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.Weight.DemiBold if family == EN else QFont.Weight.Bold)
    return f


def tone(color: str, alpha: int):
    c = QColor(color)
    c.setAlpha(alpha)
    return c


def pen(color, width=1):
    return QPen(
        QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
    )


def label(text="", color=WHITE, size=13, bold=False, family=CN):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setFont(font(size, bold, family))
    w.setStyleSheet(f"color:{color};background:transparent;border:none;")
    return w


def line(vertical=False):
    w = QFrame()
    w.setStyleSheet(f"background:{EDGE};border:none;")
    if vertical:
        w.setFixedWidth(1)
    else:
        w.setFixedHeight(1)
    return w


def button(text="", symbol="", tip="", *, kind="normal", check=False, size=17):
    b = QPushButton(text)
    b.setProperty("role", kind)
    b.setCheckable(check)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    b.setAutoDefault(False)
    if symbol:
        b.setIcon(icon(symbol, BG if kind == "primary" else AQUA if kind == "accent" else "#b9cfde"))
        b.setIconSize(QSize(size, size))
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    if not text:
        b.setFixedWidth(34)
    return b


def pixmap(name, color=AQUA, size=48):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(AA)
    p.scale(size / 24, size / 24)
    p.setPen(pen(color, 1.7))

    def path(*coords):
        p.drawPolyline(QPolygonF([QPointF(*pt) for pt in coords]))

    def circle(x, y, r):
        p.drawEllipse(QPointF(x, y), r, r)

    def solid(*points):
        p.save()
        p.setPen(NONE)
        p.setBrush(QColor(color))
        p.drawPolygon(QPolygonF([QPointF(*q) for q in points]))
        p.restore()

    if name == "brand":
        p.setPen(NONE)
        p.setBrush(QColor("#102e32"))
        p.drawRoundedRect(QRectF(0.25, 0.25, 23.5, 23.5), 6, 6)
        p.setPen(pen("#2a746d", 0.7))
        p.setBrush(NOBRUSH)
        circle(12, 12, 9.3)
        solid((12, 2.5), (21.3, 18.8), (12, 13.7), (2.7, 18.8))
        p.setPen(NONE)
        p.setBrush(QColor("#102e32"))
        p.drawPolygon(QPolygonF([QPointF(12, 7), QPointF(15.5, 15), QPointF(8.5, 15)]))
        solid((8, 17.3), (12, 15.1), (16, 17.3), (12, 20.2))
    elif name == "pin":
        path(
            (8, 3),
            (17, 3),
            (17, 5),
            (15.5, 6),
            (16, 12),
            (19, 15),
            (5, 15),
            (8, 12),
            (8.5, 6),
            (7, 5),
            (7, 3),
            (8, 3),
        )
        path((12, 15), (12, 22))
    elif name == "compact":
        p.drawRoundedRect(QRectF(3, 5, 18, 14), 2, 2)
        path((7, 9), (17, 9))
        path((7, 14), (13, 14))
    elif name == "expand":
        for x, y, sx, sy in [(3, 4, 1, 1), (21, 4, -1, 1), (21, 20, -1, -1), (3, 20, 1, -1)]:
            path((x + sx * 6, y), (x, y), (x, y + sy * 5))
    elif name == "gear":
        for i in range(3):
            y = 5 + i * 7
            x = 8 if i != 1 else 16
            path((3, y), (x - 2.2, y))
            path((x + 2.2, y), (21, y))
            circle(x, y, 2.3)
    elif name == "clock":
        p.drawArc(QRectF(3.4, 3.4, 17.2, 17.2), 150 * 16, -300 * 16)
        path((3, 3.7), (3, 9), (8, 9))
        path((12, 7), (12, 12), (15.6, 14.2))
    elif name == "folder":
        path(
            (3, 18),
            (3, 5),
            (9, 5),
            (11, 7),
            (20, 7),
            (20, 10),
            (6, 10),
            (3, 18),
            (19, 18),
            (22, 10),
            (20, 10),
        )
    elif name == "settings":
        for i in range(8):
            p.save()
            p.translate(12, 12)
            p.rotate(i * 45)
            path((0, 7), (0, 9.5))
            p.restore()
        circle(12, 12, 7)
        circle(12, 12, 2.5)
    elif name == "play":
        solid((6, 3), (20, 12), (6, 21))
    elif name == "pause":
        p.setPen(pen(color, 3.5))
        path((8, 5), (8, 19))
        path((16, 5), (16, 19))
    elif name in ("prev", "next"):
        if name == "prev":
            p.translate(24, 0)
            p.scale(-1, 1)
        solid((5, 5), (16, 12), (5, 19))
        path((18, 5), (18, 19))
    elif name in ("up", "down", "left", "right"):
        p.translate(12, 12)
        p.rotate({"up": 0, "down": 180, "left": -90, "right": 90}[name])
        p.translate(-12, -12)
        path((6, 15), (12, 9), (18, 15))
    elif name == "close":
        path((5, 5), (19, 19))
        path((5, 19), (19, 5))
    elif name == "back":
        path((9, 4), (2, 11), (9, 18))
        path((2, 11), (16, 11), (20, 15), (20, 19))
    elif name == "pilots":
        circle(9, 8, 3.8)
        circle(17.5, 9.5, 2.5)
        p.drawArc(QRectF(2, 14, 14, 10), 0, 180 * 16)
        p.drawArc(QRectF(14, 14, 8, 9), 0, 95 * 16)
    elif name == "fit":
        path((12, 2), (21, 7), (21, 17), (12, 22), (3, 17), (3, 7), (12, 2))
        path((3, 7), (12, 12), (21, 7))
        path((12, 12), (12, 22))
    elif name == "plus":
        path((5, 12), (19, 12))
        path((12, 5), (12, 19))
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 13), 2, 2)
        path((4, 16), (4, 4), (16, 4))
    elif name == "trash":
        path((3, 6), (21, 6))
        path((9, 5), (9, 3), (15, 3), (15, 5))
        path((6, 6), (7, 21), (17, 21), (18, 6))
        path((10, 10), (10, 17))
        path((14, 10), (14, 17))
    elif name in ("import", "export"):
        path((4, 15), (4, 20), (20, 20), (20, 15))
        path((12, 3), (12, 15))
        if name == "import":
            path((7, 10), (12, 15), (17, 10))
        else:
            path((7, 8), (12, 3), (17, 8))
    elif name == "signal":
        path((2, 13), (7, 13), (10, 5), (14, 19), (17, 10), (19, 13), (22, 13))
    elif name == "cap":
        path((14, 2), (4, 14), (11, 14), (10, 22), (20, 9), (13, 9), (14, 2))
    elif name == "ew":
        circle(12, 12, 2)
        for r in (5.7, 9.6):
            for a in (-48, 132):
                p.drawArc(QRectF(12 - r, 12 - r, r * 2, r * 2), a * 16, 96 * 16)
    elif name == "rep":
        path(
            (9, 3),
            (15, 3),
            (15, 9),
            (21, 9),
            (21, 15),
            (15, 15),
            (15, 21),
            (9, 21),
            (9, 15),
            (3, 15),
            (3, 9),
            (9, 9),
            (9, 3),
        )
    elif name == "fire":
        circle(12, 12, 7.5)
        circle(12, 12, 2)
        for i in range(4):
            p.save()
            p.translate(12, 12)
            p.rotate(i * 90)
            path((0, 6), (0, 10))
            p.restore()
    elif name == "log":
        p.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        for y in (8, 12, 16):
            path((8, y), (16 if y != 16 else 13, y))
    elif name == "check":
        path((4, 13), (10, 18), (20, 6))
    elif name == "warning":
        path((12, 3), (22, 20), (2, 20), (12, 3))
        path((12, 9), (12, 13))
        circle(12, 16.5, 0.3)
    p.end()
    return pix


@lru_cache(maxsize=128)
def icon(symbol, color=MUTED):
    i = QIcon(pixmap(symbol, color))
    i.addPixmap(pixmap(symbol, AQUA), QIcon.Mode.Normal, QIcon.State.On)
    i.addPixmap(pixmap(symbol, DIM), QIcon.Mode.Disabled)
    return i


def brand_icon():
    i = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        i.addPixmap(pixmap("brand", AQUA, s))
    return i


def total_text(value: float) -> str:
    return f"{value:,.1f}".removesuffix(".0").replace("-", "−")


def fmt(n, sign=False, digits=1):
    if n is None:
        return "—"
    if abs(n) < 0.5 * (10**-digits):
        n = 0.0
    return ("+" if sign and n > 0 else "") + f"{n:.{digits}f}".replace("-", "−")


def rate(n, digits=1):
    if n is None:
        return "—"
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 10_000:
        return f"{n / 1000:.1f}k"
    return fmt(n, digits=digits)


def age(seconds):
    if seconds < 0:
        return "时钟偏差"
    if seconds < 60:
        return f"{int(seconds)} 秒前"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分前"
    return f"{int(seconds // 3600)} 小时前"


def sign_color(n):
    if n is None:
        return DIM
    if n > 0.049:
        return AQUA
    if n < -0.049:
        return RED
    return MUTED


def elide(p: QPainter, text: str, width: float) -> str:
    return p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(width)))


def drawtext(
    p: QPainter, rect: QRectF, text, color=WHITE, px=13, bold=False, align=LEFT, family=CN, clip=True
):
    p.setFont(font(px, bold, family))
    p.setPen(QColor(color))
    if clip:
        text = elide(p, str(text), rect.width())
    p.drawText(rect, align, str(text))


def curve(
    p: QPainter,
    box: QRectF,
    points: list[float | None],
    low: float,
    high: float,
    color: str,
    width: float = 1.65,
    fill: int = 0,
):
    if not points or high <= low:
        return
    linepath = QPainterPath()
    started = False
    for i, v in enumerate(points):
        if v is None:
            started = False
            continue
        x = box.left() + box.width() * i / max(1, len(points) - 1)
        y = box.bottom() - box.height() * (v - low) / (high - low)
        if started:
            linepath.lineTo(x, y)
        else:
            linepath.moveTo(x, y)
            started = True
            first = x
    if linepath.isEmpty():
        return
    p.save()
    p.setRenderHint(AA)
    p.setBrush(NOBRUSH)
    if fill:
        area = QPainterPath(linepath)
        zero = box.bottom() - box.height() * (0 - low) / (high - low)
        area.lineTo(x, zero)
        area.lineTo(first, zero)
        area.closeSubpath()
        p.fillPath(area, tone(color, fill))
    p.setPen(pen(color, width))
    p.drawPath(linepath)
    p.restore()


STYLE = """
QWidget {color:#e0ebf4; selection-background-color:#20574f; selection-color:#f2fffe;}
QMainWindow, QDialog, QMessageBox, QMenuBar {background:#0b111a;}
QLabel {background:transparent;}
QToolTip {color:#e6f1fa; background:#192838; border:1px solid #375163; padding:5px; font-size:12px;}
QFrame#card {background:#101923; border:1px solid #263645; border-radius:8px;}
QFrame#surface {background:#101923; border:none;}
QFrame#strip {background:#141e2b; border:1px solid #304154; border-radius:7px;}
QFrame#replay {background:#211e1c; border:1px solid #493a2b; border-radius:7px;}
QPushButton {background:#192735; border:1px solid #304254; padding:5px 11px; border-radius:6px; min-height:20px; color:#deebf4;}
QPushButton:hover {background:#223446; border-color:#4e657c;}
QPushButton:pressed {background:#0f1c29;}
QPushButton:checked, QPushButton[role="accent"] {background:#112f30; border-color:#236057; color:#68e6cc;}
QPushButton:checked:hover, QPushButton[role="accent"]:hover {background:#16423e; border-color:#388579;}
QPushButton[role="primary"] {background:#55dec3; color:#09211f; border-color:#55dec3; font-weight:bold;}
QPushButton[role="primary"]:hover {background:#7aefd6;}
QPushButton[role="flat"], QPushButton[role="tab"], QPushButton[role="window"] {background:transparent; border:1px solid transparent; padding:4px 8px;}
QPushButton[role="flat"]:hover,QPushButton[role="tab"]:hover,QPushButton[role="window"]:hover {background:#1c2b3a;}
QPushButton[role="flat"]:checked, QPushButton[role="window"]:checked {background:#173e3c; color:#66e3cb; border-color:#224d49;}
QPushButton[role="tab"] {border:none; color:#9cb1c5; border-bottom:2px solid transparent; border-radius:0; padding:6px 13px;}
QPushButton[role="tab"]:checked {border-bottom:2px solid #53e2c5; color:#60e5cc; background:#142a30;}
QPushButton[role="danger"] {color:#ff9691; background:#301f25; border-color:#513139;}
QPushButton:disabled {color:#607485; background:#121b26; border-color:#1f2b37;}
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus {border-color:#468e88;}
QLineEdit, QComboBox, QSpinBox {background:#0d1620; border:1px solid #314253; border-radius:5px; min-height:20px; padding:5px 8px;}
QComboBox:hover {border-color:#537187;}
QComboBox:disabled, QLineEdit:disabled {color:#61768a; background:#111b26;}
QComboBox::drop-down {border:none; width:22px;}
QComboBox QAbstractItemView, QListWidget, QMenu {background:#13202d; border:1px solid #314456; border-radius:5px; outline:none; padding:4px;}
QComboBox QAbstractItemView::item, QListWidget::item, QMenu::item {color:#dce9f2; min-height:23px; padding:5px 10px; border-radius:3px;}
QMenu::item:disabled {color:#6c8196;}
QComboBox QAbstractItemView::item:selected, QListWidget::item:selected, QMenu::item:selected {background:#1e443f;color:#7cecd5;}
QMenu::separator {height:1px;background:#2c3b4b;margin:4px;}
QScrollArea, QStackedWidget {border:none;background:transparent;}
QScrollBar:vertical {background:#0c141e; border:none; width:9px; margin:0;}
QScrollBar:horizontal {background:#0c141e; border:none; height:9px; margin:0;}
QScrollBar::handle {background:#35495d; border-radius:4px; min-height:24px; min-width:22px;}
QScrollBar::handle:hover {background:#557184;}
QScrollBar::sub-page, QScrollBar::add-page, QScrollBar::add-line, QScrollBar::sub-line {background:none; width:0; height:0;}
QSlider::groove:horizontal {background:#334355; height:4px; border-radius:2px;}
QSlider::sub-page:horizontal {background:#53dfc2; border-radius:2px;}
QSlider::handle:horizontal {width:12px; height:12px; background:#dcfffb; border:1px solid #44c5b0; border-radius:7px; margin:-5px 0;}
QSlider#timeline::sub-page:horizontal {background:#e8b576;}
QSlider#timeline::handle:horizontal {border:1px solid #e8b576;background:#ffe5be;}
QTableWidget, QTableView {border:none; background:#101923; alternate-background-color:#121e2a; gridline-color:#21313f;outline:none;selection-background-color:#1c3a3e;selection-color:#c3ffef;}
QTableWidget::item, QTableView::item {padding:4px;border:none;}
QHeaderView, QHeaderView::section {background:#152230; color:#97adc1;border:none;font-size:12px;padding:4px;}
QTableCornerButton::section {background:#152230; border:none;}
QCheckBox {spacing:7px;}
QCheckBox::indicator {width:15px;height:15px;background:#101923;border:1px solid #41566b;border-radius:4px;}
QCheckBox::indicator:checked {background:#57dfc5;border:3px solid #183d3d;width:11px;height:11px;}
QTabWidget::pane {border:1px solid #283b4b;background:#101923;border-radius:4px;}
QTabBar::tab {background:#162432;color:#a3b8cb;padding:9px 15px;border-bottom:2px solid #182733;}
QTabBar::tab:selected {color:#62e3cc; border-bottom:2px solid #53e2c5; background:#172f34;}
QGroupBox {border:1px solid #273a4b; border-radius:6px; margin-top:10px; padding-top:12px;}
QGroupBox::title {subcontrol-origin:margin;left:10px;padding:0 6px;color:#bacddd;}
"""
