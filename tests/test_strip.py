"""Folded monitors use the same single-row scroll surface."""

import os

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QHelpEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QToolTip

from fleetscope.strip import MetricStrip, StripEntry
from fleetscope.style import AMBER, RED, configure
from fleetscope.type_chart import TYPE_COLORS


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


@pytest.fixture
def strip(app):
    widget = MetricStrip()
    widget.resize(300, 42)
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def test_wheel_and_data_refresh_preserve_position(strip, app, monkeypatch):
    entries = [StripEntry(f"Pilot {i}", "125.5", RED) for i in range(14)]
    strip.display(entries, "")
    app.processEvents()
    bar = strip.horizontalScrollBar()
    assert bar.isVisible() and strip.height() == 42
    wheel = QWheelEvent(
        QPointF(15, 10),
        QPointF(15, 10),
        QPoint(),
        QPoint(0, -120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    app.sendEvent(strip.viewport(), wheel)
    pos = bar.value()
    assert pos > 0
    entries[1] = StripEntry("Pilot <1>", "110.2", RED, "早 & 晚\n第二行")
    strip.display(entries, "")
    app.processEvents()
    assert bar.value() == pos
    tips = []
    monkeypatch.setattr(QToolTip, "showText", lambda point, text, widget: tips.append(text))
    app.sendEvent(strip.viewport(), QHelpEvent(QEvent.Type.ToolTip, QPoint(20, 10), QPoint(20, 10)))
    assert "Pilot &lt;1&gt;  110.2" in tips[0] and "早 &amp; 晚<br>第二行" in tips[0]
    strip.display([], "暂无共享角色")
    app.processEvents()
    assert not bar.isVisible() and bar.value() == 0 and not strip.grab().isNull()


def test_types_warning_and_total_on_narrow_strip(strip, app):
    strip.resize(135, 42)
    strip.display(
        [
            StripEntry("延迟", "307.0", RED, warning=True),
            StripEntry("合计", "", RED, types={"热能": 123}, total=True),
        ],
        "",
    )
    app.processEvents()
    assert strip.width() == 135
    assert strip.viewport().grab().toImage().pixelColor(1, 5).name() == AMBER
    bar = strip.horizontalScrollBar()
    bar.setValue(bar.maximum())
    app.processEvents()
    chart = strip.viewport().grab().toImage()
    assert any(
        chart.pixelColor(x, chart.height() // 2).name() == TYPE_COLORS["热能"] for x in range(chart.width())
    )
    strip.resize(580, 42)
    app.processEvents()
    assert bar.value() == 0 and not bar.isVisible()
