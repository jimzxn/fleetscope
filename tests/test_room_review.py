"""Recorded combat lines feed the same per-pilot and aligned analysis as local replay."""

import os
from pathlib import Path
from threading import Event

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fleetscope.events import timestamp, utc
from fleetscope.room_compare_view import _caption, _color, _reading
from fleetscope.room_recording import RoomRecorder, RoomRecording
from fleetscope.room_review import RoomReview
from fleetscope.room_viewer import RoomViewer
from fleetscope.style import configure
from fleetscope.trends import ALL_LANES, CAP_LANES, NAMES, NET

BASE = timestamp("2026.12.21 23:59:58")


def record(pilot, offset, body):
    return pilot, pilot, f"[ {utc(BASE + offset, '%Y.%m.%d %H:%M:%S')} ] (combat) {body}"


FIRST = record("Alpha", 0, "<color=0xff123456>100 to Ace[C](Merlin) - Railgun II - Hits</color>")
UNKNOWN = record("Beta", 20, "unknown <url=showinfo:1234>战斗行</url>")


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


def recording(tmp_path, lines):
    with RoomRecorder(tmp_path) as writer:
        writer.append([], {})
        writer.append_logs(lines, gaps=2)
    return RoomRecording(writer.path)


@pytest.fixture
def review(app, tmp_path):
    events = [
        FIRST,
        record("Beta", 1, "300 to Ace - Warrior II - Hits"),
        record("Alpha", 2, "200 from Ace - Heavy Pulse Laser II - Hits"),
        record("Beta", 2, "500 remote armor repaired to Alpha"),
        UNKNOWN,
    ]
    with recording(tmp_path, events) as source:
        dialog = RoomReview(None, source, 5)
        dialog.show()
        try:
            assert dialog.job.wait(3000)
            app.processEvents()
            assert dialog.lines, dialog.status.text()
            yield dialog
        finally:
            dialog.close()
            app.processEvents()


def test_individual_and_combined_curves_and_originals(review):
    chart = review.chart
    assert review.pages.currentWidget() is chart
    assert "缺口 2 次" in review.coverage.text()
    assert chart.export.isHidden() and chart.settings.isHidden() and chart.demo.isHidden()
    assert chart.cfg.pilots == {} and chart.smooth == 5
    chart.pilots.setCurrentIndex(chart.pilots.findData("Alpha"))
    assert chart.series.fight.pilot == "Alpha"
    assert chart.view.stats[0].total == 100 and chart.view.stats[1].total == 200
    assert chart.series.events[0].module == "Railgun II" and chart.series.events[0].peer == "Ace"
    chart.combined.click()
    assert chart.view.stats[0].total == 400
    assert chart.view.stats[3].total == 500
    chart.select(1, 2)
    chart.toggle_preview()
    chart.play.click()
    assert not chart.pulse.isActive()
    lines = review.lines
    assert review.pages.currentWidget() is lines and lines.model.rowCount() == 3
    assert lines.start.dateTime().toSecsSinceEpoch() == BASE + 1
    assert lines.end.dateTime().toSecsSinceEpoch() == BASE + 2
    assert lines.start.text() == "2026.12.21 23:59:59" and lines.end.text() == "2026.12.22 00:00:00"
    lines.pilot.setCurrentIndex(lines.pilot.findData("Beta"))
    assert lines.model.rowCount() == 2
    lines.locate.click()
    assert review.pages.currentWidget() is chart
    assert not chart.combined.isChecked()
    assert chart.series.fight.pilot == "Beta" and chart.series.fight.start + chart.pin == BASE + 1


def test_full_original_and_chart_double_click_preserve_raw_text(review):
    chart, lines = review.chart, review.lines
    chart.open.click()
    assert lines.model.rowCount() == 5 and lines.original.isReadOnly()
    assert lines.original.toPlainText() == FIRST[2]
    assert lines.model.index(0, 2).data() == "100 to Ace[C](Merlin) - Railgun II - Hits"
    lines.grid.selectRow(4)
    assert lines.original.toPlainText() == UNKNOWN[2]
    lines.locate.click()
    assert "没有可定位" in lines.note.text()
    lines.back.click()
    chart.pilots.setCurrentIndex(chart.pilots.findData("Alpha"))
    chart.chart.inspect.emit(2)
    assert lines.model.rowCount() == 1 and lines.pilot.currentData() == "Alpha"
    assert lines.start.dateTime() == lines.end.dateTime()
    lines.start.setDateTime(lines.start.dateTime().addSecs(1))
    assert not lines.model.rowCount() and not lines.original.toPlainText()
    assert not lines.locate.isEnabled()


def compare(review):
    review.chart.compare.click()
    page = review.comparison
    assert page.job.wait(5000)
    QApplication.processEvents()
    assert review.pages.currentWidget() is page and page.data
    return page


def test_same_time_personal_values_controls_and_interactions(review):
    chart = review.chart
    chart.pilots.setCurrentIndex(chart.pilots.findData("Alpha"))
    chart.select(1, 2)
    chart.toggle_preview()
    page = compare(review)
    assert not chart.pulse.isActive()
    assert page.lanes == ALL_LANES and page.pilots == ("Alpha", "Beta")
    assert (page.start, page.end) == (BASE, BASE + 2)
    assert len(set(page.roster.colors.values())) == 2
    assert len(set(map(_color, range(4096)))) == 4096
    colors = page.roster.colors.copy()
    page.anchor.click()
    assert (page.start, page.end) == (BASE + 1, BASE + 2)
    page.presets.menu().actions()[1].trigger()
    assert page.lanes == (0, 1, 3)
    page.track.setValue(1)
    assert page.roster.values("Alpha") == [20, 40, None]
    assert page.roster.values("Beta") == [60, 0, None]
    assert "2026.12.22" in page.stamp.text()
    page.totals.click()
    assert page.roster.values("Alpha") == [0, 200, 0]
    assert page.roster.values("Beta") == [300, 0, 500]
    page.rates.click()
    QTest.mouseClick(page.metrics.button(3), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier)
    assert page.lanes == (3,)
    page.reset.click()
    assert page.start == BASE and page.pin == BASE + 2
    page.plot.hovered.emit(BASE)
    assert page.roster.values("Beta") == [None]
    page.plot.hovered.emit(None)
    assert page.roster.at == page.pin
    roster = page.roster
    QTest.mouseClick(roster.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(17, 19))
    assert page.pilots == ("Beta",)
    page.all.click()
    QTest.mouseClick(
        roster.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        roster.visualItemRect(roster.item(0)).center(),
    )
    assert page.pilots == ("Alpha",)
    page.window.setValue(1)
    assert page.job.wait(5000)
    QApplication.processEvents()
    assert page.roster.values("Alpha") == [None]
    assert page.pilots == ("Alpha",) and page.roster.colors == colors
    assert page.lanes == (3,) and page.data.window == 1
    page.clear.click()
    assert not page.pilots and not page.details.isEnabled()
    page.plot.inspect.emit(BASE)
    assert review.pages.currentWidget() is page
    page.all.click()
    page.presets.menu().actions()[0].trigger()
    assert page.plot.lanes == ALL_LANES and page.pilots == ("Alpha", "Beta")
    assert page.roster.values("Alpha") == [0, 200, None, None, 0, None, None]
    page.back.click()
    assert review.pages.currentWidget() is chart and chart.smooth == 5
    assert (chart.view.start, chart.view.end) == (1, 2)


def test_metric_checkboxes_and_presets_preserve_scope_cursor_and_zoom(review):
    page = compare(review)
    page.select(BASE + 1, BASE + 2)
    page.locate(BASE + 2)
    page.roster.choose({"Beta"})
    data = page.data
    for lane in ALL_LANES:
        box = page.metrics.button(lane)
        assert box.text() == NAMES[lane] and box.isChecked()
    for lane in (1, 3, 0):
        QTest.mouseClick(page.metrics.button(lane), Qt.MouseButton.LeftButton)
    assert page.lanes == page.plot.lanes == page.roster.lanes == (2, 4, 5, 6)
    assert page.roster.rows == ((2, 4, 5, 6),)
    assert page.roster.values("Beta") == [None, 0, None, None]
    page.metrics.button(0).click()
    assert page.roster.rows == ((0, 2), (4, 5, 6))
    page.metrics.button(3).click()
    page.totals.click()
    assert page.roster.values("Beta") == [300, 0, 500, 0, 0, 0]
    page.details.click()
    assert review.lines.scope == ("Beta",) and review.lines.model.rowCount() == 2
    review.lines.back.click()
    assert page.lanes == (0, 2, 3, 4, 5, 6) and page.totals.isChecked()
    for action, lanes in zip(
        page.presets.menu().actions(), (ALL_LANES, (0, 1, 3), (1, 2), (0, 5), CAP_LANES), strict=True
    ):
        action.trigger()
        assert page.plot.lanes == page.roster.lanes == lanes
        assert page.data is data and page.pilots == ("Beta",)
        assert (page.start, page.end, page.pin) == (BASE + 1, BASE + 2, BASE + 2)
    # Ctrl can focus an unchecked metric too. A normal click can't hide the last one.
    QTest.mouseClick(page.metrics.button(2), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier)
    page.metrics.button(2).click()
    assert page.metrics.button(2).isChecked() and page.plot.lanes == (2,)
    page.back.click()
    assert all(m.isChecked() for m in review.chart.metrics)
    review.chart.compare.click()
    assert page.pilots == ("Beta",) and page.lanes == (2,) and page.pin == BASE + 2


def test_metric_units_and_signed_energy():
    assert [_caption(lane, False) for lane in ALL_LANES] == [
        "输出 DPS",
        "承伤 DPS",
        "收修 HP/s",
        "给修 HP/s",
        "净电容 GJ/s",
        "毁电 GJ/s",
        "被毁电 GJ/s",
    ]
    assert [_caption(lane, True).split()[-1] for lane in ALL_LANES] == ["HP"] * 4 + ["GJ"] * 3
    assert [_reading(NET, n, False) for n in (12.5, 0, -30, None)] == ["+12.5", "0.0", "−30.0", "—"]
    assert _reading(NET, -3050, True) == "−3,050"
    assert _reading(6, 400, True) == "400"


def test_comparison_drilldown_limits_originals_and_returns_to_same_page(review):
    page = compare(review)
    page.roster.item(1).setCheckState(Qt.CheckState.Unchecked)
    page.select(BASE + 1, BASE + 2)
    page.details.click()
    lines = review.lines
    assert lines.scope == ("Alpha",)
    assert lines.model.rowCount() == 1 and lines.pilot.count() == 2
    assert "200 from" in lines.original.toPlainText()
    lines.locate.click()
    assert review.pages.currentWidget() is page and page.pin == BASE + 2
    assert page.start == BASE + 1 and page.pilots == ("Alpha",)
    page.all.click()
    page.plot.inspect.emit(BASE + 2)
    assert review.pages.currentWidget() is lines and lines.model.rowCount() == 2
    assert lines.start.dateTime() == lines.end.dateTime()
    lines.back.click()
    assert review.pages.currentWidget() is page and page.pilots == ("Alpha", "Beta")
    page.back.click()
    review.chart.open.click()
    assert not lines.scope and lines.model.rowCount() == 5
    lines.back.click()
    assert review.pages.currentWidget() is review.chart


def test_comparison_close_interrupts_worker(review, monkeypatch):
    started = Event()

    def slow(args, cancel):
        started.set()
        while not cancel():
            QTest.qSleep(1)
        raise ValueError("取消")

    monkeypatch.setattr("fleetscope.room_compare_view._build", slow)
    review.chart.compare.click()
    worker = review.comparison.job
    assert started.wait(2)
    review.reject()
    assert not worker.isRunning()


def test_room_viewer_launches_unknown_lines_without_curves(app, tmp_path):
    with recording(tmp_path, [UNKNOWN]) as source:
        viewer = RoomViewer(None, source)
        viewer.show()
        seen = []

        def inspect():
            dialog = viewer.findChild(RoomReview)
            if isinstance(dialog, RoomReview):
                dialog.job.wait(3000)
                app.processEvents()
                if dialog.lines and not dialog.chart:
                    seen.append(dialog.lines.original.toPlainText())
            if dialog:
                dialog.reject()

        QTimer.singleShot(0, inspect)
        viewer.review.click()
        assert seen == [UNKNOWN[2]]
        assert not viewer.timer.isActive() and viewer.isVisible()
        viewer.close()


def test_background_error_and_cancellation(app):
    class Failed:
        path = Path("unavailable.fsroom")
        log_gaps = 0

        def load_combat(self, cancel):
            raise OSError("无法读取文件")

    dialog = RoomReview(None, Failed())
    dialog.show()
    assert dialog.job.wait(3000)
    app.processEvents()
    assert "无法读取文件" in dialog.status.text()
    dialog.close()

    started = Event()

    class Slow(Failed):
        def load_combat(self, cancel):
            started.set()
            while not cancel():
                QTest.qSleep(1)
            raise ValueError("已取消")

    dialog = RoomReview(None, Slow())
    dialog.show()
    assert started.wait(2)
    dialog.reject()
    assert not dialog.job.isRunning() and not dialog.chart
