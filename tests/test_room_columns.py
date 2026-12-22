"""Native room header gestures and the incoming-DPS-only view."""

import os
import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fleetscope.room_dialog import RoomTable
from fleetscope.room_metrics import sample_rows
from fleetscope.style import configure, rate


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


@pytest.fixture
def table(app):
    table = RoomTable()
    table.show()
    yield table
    table.close()
    app.processEvents()


def member(name, age=0):
    return dict(id=name, name=name, age=age, route="直连", rows=sample_rows(name, int(time.time())))


def test_room_header_drag_and_context_menu(table, app):
    changes, menus = [], []
    table.columns_changed.connect(changes.append)
    table.columns_requested.connect(menus.append)
    table.set_columns([1, 4])
    table.resize(table.preferred_width(), 150)
    app.processEvents()
    header = table.horizontalHeader()
    viewport = header.viewport()
    assert header.sectionsMovable() and not changes
    assert [i for i in range(table.columnCount()) if not table.isColumnHidden(i)] == [1, 4]
    start, end = QPoint(40, 12), QPoint(viewport.width() - 12, 12)
    QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(viewport, start + QPoint(20, 0))
    QTest.mouseMove(viewport, end)
    assert not changes
    QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=end)
    assert changes == [[4, 1]] and table.columns == [4, 1]
    assert header.logicalIndexAt(start) == 4
    pos = viewport.mapToGlobal(start)
    app.sendEvent(viewport, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, start, pos))
    assert menus == [pos]
    table.set_columns([1, 5, 4])
    assert [header.logicalIndex(i) for i in range(3)] == [1, 5, 4]
    assert changes == [[4, 1]]


def test_incoming_only_fits_and_keeps_freshness_after_refresh(table, app):
    members = [member("甲"), member("乙", 4), member("丙", 11)]
    table.display(members, 10)
    table.set_columns([1, 4])
    width = table.preferred_width()
    table.resize(width, 130)
    app.processEvents()
    assert width <= 280
    assert table.verticalScrollBar().maximum() > 0 and table.horizontalScrollBar().maximum() == 0
    assert "乙" in table.item(1, 1).toolTip() and "4 秒前" in table.item(1, 1).toolTip()
    assert "延迟" in table.item(1, 1).text()
    assert "离线" in table.item(2, 1).text() and table.item(2, 4).text() == "—"
    assert "合计" in table.item(3, 1).text() and "2 / 3" in table.item(3, 1).text()
    for width in (5, 30):
        assert table.display(members, width) == (2, 3)
        assert table.columns == [1, 4]
        total = sum(m["rows"][0]["windows"][str(width)]["incoming"] for m in members[:2])
        assert table.item(3, 4).text() == rate(total)
    table.set_columns(list(range(table.columnCount())))
    assert "延迟" not in table.item(1, 1).text() and "延迟" in table.item(1, 2).text()
    assert table.item(3, 1).text() == "2 / 3 有效"


def test_hidden_player_column_keeps_subtotals_identifiable_and_expandable(table):
    member_a = member("后勤")
    member_a["rows"].extend(member("小号")["rows"])
    table.display([member_a], 10)
    table.cellDoubleClicked.emit(0, 0)
    assert table.rowCount() == 2
    table.set_columns([4, 1])
    assert "小计" in table.item(0, 1).text() and "后勤" in table.item(0, 1).text()
    assert table.item(0, 4).text() == table.item(1, 4).text()
    table.cellDoubleClicked.emit(0, 1)
    assert table.rowCount() == 3
    table.cellDoubleClicked.emit(1, 1)
    assert table.item(0, 1).text().startswith("★")
