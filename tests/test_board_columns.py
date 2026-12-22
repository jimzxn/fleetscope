"""Pointer interaction and logical column identity on the custom-painted board."""

import os

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip

from fleetscope import board
from fleetscope.board import HEADINGS, TYPE_COL, Board, metric_text
from fleetscope.engine import Snapshot
from fleetscope.profiles import Pilot
from fleetscope.style import AQUA, DIM, MUTED, RED, configure


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    instance = QApplication.instance() or QApplication([])
    instance.setQuitOnLastWindowClosed(False)
    configure(instance)
    return instance


@pytest.fixture
def panel(app):
    widget = Board()
    rows = [
        Snapshot("A", 100, 10, enabled=True, incoming=100, dps=25),
        Snapshot("B", 100, 10, enabled=True, incoming=250, dps=70),
        Snapshot("C", 100, 10, reason="等待日志"),
    ]
    widget.set_rows(rows, {s.pilot: Pilot() for s in rows}, "A", False)
    widget.resize(930, widget.height())
    widget.show()
    app.processEvents()
    yield widget
    widget.close()


def heading(panel, col):
    x, w = panel.spans()[col]
    return QPoint(x + w // 2, panel.heading.y() + panel.head // 2)


def drag(panel, start, end):
    QTest.mousePress(panel, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(panel, end)
    QTest.mouseRelease(panel, Qt.MouseButton.LeftButton, pos=end)


def test_drag_scrolled_header_preserves_pilot_and_row_drag(panel):
    changes, menus, pilots = [], [], []
    panel.columns_changed.connect(changes.append)
    panel.columns_requested.connect(menus.append)
    panel.reorder.connect(lambda *args: pilots.append(args))
    panel.set_columns([0, 8, 3, TYPE_COL])
    panel.scroll_heading(49)
    point = heading(panel, 8)
    QTest.mouseClick(panel, Qt.MouseButton.RightButton, pos=point)
    assert menus == [panel.mapToGlobal(point)]
    drag(panel, heading(panel, 0), point)
    drag(panel, point, point + QPoint(2, 0))
    assert not changes and not pilots
    drag(panel, point, heading(panel, TYPE_COL))
    assert panel.columns == [0, 3, TYPE_COL, 8]
    drag(panel, heading(panel, 8), heading(panel, 0))
    assert panel.columns == [0, 8, 3, TYPE_COL]
    assert changes == [[0, 3, TYPE_COL, 8], panel.columns]
    assert not pilots
    panel.scroll_heading(0)
    start = QPoint(10, panel.head + 12)
    drag(panel, start, start + QPoint(0, panel.row_height))
    assert pilots == [("A", "B")] and len(changes) == 2


@pytest.mark.parametrize("mini", [True, False])
def test_reordered_hit_testing_and_hidden_cells(panel, mini, monkeypatch):
    panel.set_rows(panel.rows, panel.profiles, "A", mini)
    panel.set_columns([0, TYPE_COL, 8])
    panel.resize(360, panel.height())
    spans = panel.spans()
    assert spans[TYPE_COL][0] == spans[0][1]
    assert spans[8][0] == sum(spans[TYPE_COL])
    assert sum(spans[8]) == panel.width()
    assert not any(w for j, (_, w) in enumerate(spans) if j not in panel.columns)
    types, active, tips = [], [], []
    panel.types_activated.connect(types.append)
    panel.activated.connect(active.append)
    monkeypatch.setattr(QToolTip, "showText", lambda pos, text, *args: tips.append(text))
    pos = QPoint(heading(panel, TYPE_COL).x(), panel.head + panel.row_height + 5)
    QTest.mouseDClick(panel, Qt.MouseButton.LeftButton, pos=pos)
    assert types == ["B"] and not active
    panel.set_columns([0, 8])
    pos.setX(heading(panel, 8).x())
    QTest.mouseDClick(panel, Qt.MouseButton.LeftButton, pos=pos)
    assert active == ["B"] and types == ["B"]
    QApplication.sendEvent(panel, QHelpEvent(QEvent.Type.ToolTip, pos, panel.mapToGlobal(pos)))
    assert HEADINGS[8][2] in tips[0]
    assert {col for _, col in panel._curves} == (set() if mini else {8})

    painted, charts = [], []
    monkeypatch.setattr(board, "drawtext", lambda p, rect, text, *args: painted.append(text))
    monkeypatch.setattr(board, "paint_type_bars", lambda *args: charts.append("bars"))
    monkeypatch.setattr(board, "type_key", lambda *args: charts.append("key"))
    panel.grab()
    assert not charts and "输出" not in painted and "近期未见" not in painted
    assert ("350" if mini else "350.0") in painted
    assert painted.count("—") == 1
    panel.set_columns(list(range(len(HEADINGS))))
    panel.grab()
    assert charts.count("key") == 1 and charts.count("bars") == 3


def test_numeric_metric_formats_and_colors(panel):
    row = panel.rows[0]
    row.rep_out, row.rep_in, row.apply = None, 12.345, 66.6
    assert metric_text(row, 1) == ("0.0", MUTED)
    assert metric_text(row, 2) == ("—", DIM)
    assert metric_text(row, 4) == ("待下轮", DIM)
    assert metric_text(row, 6)[0] == "12.35"
    assert metric_text(row, 6, True)[0] == "12.3"
    assert metric_text(row, 8) == ("100.0", RED)
    assert metric_text(row, 8, True) == ("100", RED)
    assert metric_text(row, 10, True)[0] == "67%"
    row.net = 0.9
    assert metric_text(row, 1) == ("+0.9", AQUA)
