"""Exercise both offline entry paths. Failing fast on any attempt to start the listener."""

import csv
import json
import os

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QMimeData, QPoint, QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from fleetscope import window as shell
from fleetscope.damage_types import type_totals
from fleetscope.dialogs import Library
from fleetscope.events import TIME_FMT, utc
from fleetscope.profiles import Settings
from fleetscope.review_parts import Breakdown, DamagePeers, ModulePeers
from fleetscope.style import configure
from fleetscope.trends import ALL_LANES, CAP_LANES, IN_NEUT, NET, NEUT
from fleetscope.window import MainWindow

CLICK = Qt.MouseButton.LeftButton
CTRL = Qt.KeyboardModifier.ControlModifier


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    a = QApplication.instance() or QApplication([])
    a.setQuitOnLastWindowClosed(False)
    configure(a)
    return a


@pytest.fixture(autouse=True)
def no_watch(monkeypatch):
    def stop(*args, **kwargs):
        raise AssertionError("No watcher during offline replay")

    monkeypatch.setattr(shell, "Watcher", stop)


@pytest.fixture()
def offline(tmp_path, app):
    w = MainWindow(tmp_path / "settings.json", directory=tmp_path, review_only=True)
    w.resize(1260, 818)
    w.show()
    app.processEvents()
    yield w
    assert w.watcher is None and not w.workers and not w.watch_enabled
    w.close()
    app.processEvents()


def until(done):
    if done():
        return
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if done() else None)
    timer.start(7)
    QTimer.singleShot(3000, loop.quit)
    loop.exec()
    timer.stop()
    assert done()


def drag(widget, x1, x2):
    a, b = QPoint(round(x1), widget.height() // 2), QPoint(round(x2), widget.height() // 2)
    QTest.mousePress(widget, CLICK, pos=a)
    QTest.mouseMove(widget, QPoint((a.x() + b.x()) // 2, a.y()))
    QTest.mouseMove(widget, b)
    QTest.mouseRelease(widget, CLICK, pos=b)


def test_main_chart_mouse_minimap_selection_and_keyboard(offline, app):
    w = offline
    v = w.review
    assert w.reviewing and not w.dashboard.isVisible()
    assert w.windowOpacity() == 1
    assert v.view.duration == 241 and len(v.fights) == 7
    chart = v.chart
    overview = v.overview
    drag(chart, chart.pos_at(101), chart.pos_at(41))
    assert (v.view.start, v.view.end) == (41, 101)
    drag(overview, overview.edge(41), overview.edge(20))
    assert (v.view.start, v.view.end) == (20, 101)
    drag(overview, overview.edge(102), overview.edge(126))
    assert (v.view.start, v.view.end) == (20, 125)
    drag(overview, overview.edge(62), overview.edge(93))
    assert (v.view.start, v.view.end) == (51, 156)
    drag(overview, overview.edge(170), overview.edge(207))
    assert (v.view.start, v.view.end) == (170, 207)
    center = QPointF(chart.pos_at(180), chart.height() * 0.45)
    ev = QWheelEvent(
        center,
        center,
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    assert ev.type() == QEvent.Type.Wheel
    app.sendEvent(chart, ev)
    assert v.view.duration < 38 and v.view.start <= 180 <= v.view.end
    QTest.mouseClick(chart, Qt.MouseButton.RightButton, pos=center.toPoint())
    assert v.view is v.full
    QTest.mouseClick(chart, CLICK, pos=QPoint(round(chart.pos_at(80)), 110))
    assert v.pin == 80
    QTest.keyClick(w, Qt.Key.Key_Right)
    assert v.pin == 81 and v.chart.hover == 81
    QTest.keyClick(w, Qt.Key.Key_Left)
    assert v.pin == 80
    v.select(10, 16)
    QTest.keyClick(w, Qt.Key.Key_Escape)
    assert v.view.duration == 241
    assert not w.grab().isNull()


def test_drilldown_back_and_early_deferred_listening(offline, app):
    w = offline
    v = w.review
    v.pair.click()
    assert v.chart.visible == (1, 2)
    v.select(40, 220)
    pilot = v.series.fight.pilot
    base = v.series.fight.start
    QTest.mouseDClick(v.chart, CLICK, pos=QPoint(round(v.chart.pos_at(182)), 100))
    app.processEvents()
    assert not w.reviewing and w.choice == pilot and w.replay.now == base + 182
    assert not w.replay.playing and not w.playback.live.isVisible()
    assert w.playback.analysis.isVisible()
    w.second(-1)
    w.playback.analysis.click()
    assert w.reviewing and v.pin == 181 and v.view.start == 40 and v.chart.visible == (1, 2)
    QTest.keyClick(w, Qt.Key.Key_Space)
    assert not w.reviewing and w.replay.now == base + 181
    w.leave()
    assert w.reviewing and w.replay is not None
    w.start_watch()
    assert not w.watch_enabled and w.watcher is None
    assert not w.review.exit.isVisible()


def test_range_inputs_and_raw_smoothed_totals(offline, app):
    v = offline.review
    offline.set_width(5)
    assert v.view.window == 5 and v.same_window.isChecked()
    offline.set_width(10)
    assert v.view.window == 10
    v.start.setFocus()
    v.start.selectAll()
    QTest.keyClicks(v.start, "01:25")
    QTest.keyClick(v.start, Qt.Key.Key_Return)
    assert v.view.start == 85
    v.end.setValue(148)
    a = v.view.stats
    initial = v.view.curves[1]
    v.slider.setValue(28)
    offline.set_width(30)
    assert not v.same_window.isChecked()
    assert v.window.value() == v.view.window == 28
    assert a[1].total == v.view.stats[1].total and a[1].mean == v.view.stats[1].mean
    assert initial[0] != v.view.curves[1][0]
    assert v.view.curves[1] == v.full.curves[1][85:149]
    assert initial[35] != v.view.curves[1][35]
    v.raw.click()
    assert v.view.window == 1 and v.slider.value() == 1
    v.raw.click()
    assert v.view.window == 28
    v.same_window.click()
    assert v.view.window == v.cfg.window
    v.window.setValue(120)
    assert v.slider.value() == 120 and v.view.duration == 64
    v.start.setValue(190)
    assert v.view.duration == 1 and v.end.value() == 190
    v.end.setValue(2)
    assert v.view.duration == 1 and v.start.value() == 2
    v.pair.click()
    v.metrics[2].click()
    v.metrics[1].click()
    assert v.chart.visible == (1,)
    v.all_lines.click()
    assert v.chart.visible == ALL_LANES and len(v.metrics) == 7
    app.processEvents()
    assert not v.chart.grab().isNull()
    v.reset.click()
    assert v.view.duration == 241


def test_gap_filter_multicharacter_and_detail_peaks(offline, app):
    v = offline.review
    initial = [m.value.total for m in v.metrics]
    v.combined.click()
    assert len(v.series.members) == 3
    assert v.metrics[0].value.total > initial[0]
    assert v.metrics[1].value.total > initial[1]
    v.combined.click()
    assert v.metrics[1].value.total == initial[1]
    v.gap.setValue(180)
    assert len(v.fights) == 6
    v.gap.setValue(90)
    assert len(v.fights) == 7
    v.extend.click()
    v.pilots.setCurrentIndex(2)
    assert len(v.shown) == 1 and v.series.fight.kind == "后勤"
    v.kinds.setCurrentText("交火")
    assert v.series is None and v.pages.currentIndex() == 1
    v.pilots.setCurrentIndex(1)
    assert v.series and v.series.fight.kind == "交火" and v.pages.currentIndex() == 0
    v.select(37, 210)
    d = Breakdown(v.series, v.view, v)
    d.show()
    app.processEvents()
    assert d.combo.currentIndex() == 1 and d.grid.rowCount() == 5
    assert sum(int(d.grid.item(i, 2).text().replace(",", "")) for i in range(5)) == v.view.stats[1].total
    d.combo.setCurrentIndex(5)
    assert d.grid.rowCount() == 7
    d.event_selected(0, 1)
    assert d.locate == 78
    d.close()
    QTimer.singleShot(25, lambda: app.activeModalWidget().peak.click())
    v.details.click()
    assert v.pin == v.view.stats[1].peak_offset
    assert v.chart.hover == v.pin


def test_csv_inclusive_and_anonymous(offline, tmp_path, monkeypatch):
    v = offline.review
    target = tmp_path / "diagnostic.csv"
    v.directory = tmp_path / "Gamelogs"
    v.select(40, 55)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(target), "CSV"))
    v.export.click()
    data = target.read_text(encoding="utf-8-sig")
    assert all(k not in data for k in v.replay.tracks)
    rows = list(csv.DictReader(data.splitlines()))
    assert len(rows) == 16
    assert (rows[0]["offset_s"], rows[-1]["offset_s"]) == ("40", "55")
    assert sum(float(r["in_damage"]) for r in rows) == v.view.stats[1].total
    before = target.read_bytes()
    blocked = []
    v.directory = tmp_path
    monkeypatch.setattr("fleetscope.review.local_warning", lambda d, m: blocked.append(m))
    v.select(22, 32)
    v.export.click()
    assert blocked and target.read_bytes() == before


def test_damage_and_neutralizers_from_card_selection_and_peak(offline, app):
    v = offline.review
    v.list.setCurrentRow(
        next(i for i, f in enumerate(v.shown) if v.alias(f.pilot) == "玄石" and f.duration > 200)
    )
    v.offense.click()
    assert v.chart.visible == (0, NEUT) and v.overview.visible == v.chart.visible
    assert v.offense.isChecked() and not v.pair.isChecked() and not v.all_lines.isChecked()
    assert v.chart.cap_lanes == (NEUT,) and not v.chart.cap_only and not v.chart.cap_signed
    assert "无人机" in v.metrics[0].toolTip() and "炮台" in v.metrics[0].toolTip()
    assert "对外能量中和" in v.metrics[NEUT].toolTip()
    assert v.metrics[NEUT].efficiency == "87.04%"
    v.select(44, 139)
    v.chart.hover = 124
    assert not v.chart.grab().isNull()
    seen = []

    def inspect_damage():
        d = app.activeModalWidget()
        seen.append((d.combo.currentData(), d.grid.rowCount(), d.grid.columnCount()))
        for mode in ("weapon", "quality"):
            d.combo.setCurrentIndex(d.combo.findData(mode))
            seen.append((d.combo.currentData(), d.grid.rowCount(), d.grid.columnCount()))
        d.reject()

    QTimer.singleShot(30, inspect_damage)
    QTest.mouseClick(v.metrics[0].more, CLICK)
    assert seen == [("class", 2, 6), ("weapon", 2, 6), ("quality", 5, 6)]
    assert v.chart.visible == (0, NEUT) and (v.view.start, v.view.end) == (44, 139)
    d = Breakdown(v.series, v.view, v, "class")
    d.show()
    app.processEvents()
    assert d.mix.isVisible() and set(d.mix.curves) == {"炮台", "无人机"}
    assert not d.grab().isNull()
    d.combo.setCurrentText("命中质量")
    assert d.mix.isHidden()
    d.combo.setCurrentText("伤害分类")
    app.processEvents()
    pos = d.mix.area().center().toPoint()
    QTest.mouseMove(d.mix, pos)
    QTest.mouseDClick(d.mix, CLICK, pos=pos)
    assert d.result() and d.locate in (91, 92)
    v.metrics[0].click()
    assert v.chart.visible == (NEUT,) and v.chart.cap_only and not v.chart.cap_signed
    assert v.chart.boxes()[0] == v.chart.boxes()[1]
    v.metrics[NEUT].click()
    assert v.chart.visible == (NEUT,) and not v.chart.grab().isNull()
    v.pair.click()

    def inspect_neuts():
        d = app.activeModalWidget()
        seen.append((d.combo.currentData(), d.grid.rowCount(), d.grid.columnCount()))
        d.flip.click()
        seen.append((d.combo.currentData(), d.grid.rowCount(), d.grid.columnCount()))
        d.peak.click()

    QTimer.singleShot(30, inspect_neuts)
    QTest.mouseClick(v.metrics[NEUT].more, CLICK)
    assert seen[-2:] == [("module", 1, 6), (NEUT, 2, 6)]
    assert v.pin == v.view.stats[NEUT].peak_offset == v.chart.hover
    assert v.chart.visible == (1, 2, NEUT)
    v.all_lines.click()
    v.combined.click()
    assert v.chart.cap_lanes == (4, NEUT, IN_NEUT) and v.chart.cap_signed
    assert v.chart.visible == ALL_LANES and not v.chart.grab().isNull()
    v.offense.click()
    v.play.click()
    offline.playback.analysis.click()
    assert v.offense.isChecked() and v.chart.visible == (0, NEUT)


def test_incoming_card_direction_switch_and_nested_ship_table(offline, app):
    v = offline.review
    v.select(130, 230)
    v.locate(191)
    assert "无人机" in v.metrics[1].toolTip() and "导弹" in v.metrics[1].toolTip()
    opened = []

    def inspect_incoming():
        d = app.activeModalWidget()
        try:
            opened.append((d.combo.currentData(), d.lane, d.grid.rowCount(), d.mix.incoming))
        finally:
            d.reject()

    QTimer.singleShot(20, inspect_incoming)
    QTest.mouseClick(v.metrics[1].more, CLICK)
    assert opened == [("in_class", 1, 3, True)]
    d = Breakdown(v.series, v.view, v, "in_class")
    d.show()
    app.processEvents()
    assert set(d.mix.curves) == {"无人机", "导弹", "炮台"}
    assert d.grid.item(0, 0).text() == "无人机"
    seen = []

    def check_peers():
        dialog = app.activeModalWidget()
        if not isinstance(dialog, DamagePeers):
            return
        try:
            seen.append(
                (
                    dialog.name,
                    dialog.grid.horizontalHeaderItem(0).text(),
                    dialog.duration,
                    [
                        (dialog.grid.item(i, 1).text(), dialog.grid.item(i, 4).text())
                        for i in range(dialog.grid.rowCount())
                    ],
                )
            )
        finally:
            dialog.accept()

    def drill(col):
        app.processEvents()
        pos = d.grid.visualItemRect(d.grid.item(0, col)).center()
        QTest.mouseClick(d.grid.viewport(), CLICK, pos=pos)
        QTimer.singleShot(20, check_peers)
        QTest.mouseDClick(d.grid.viewport(), CLICK, pos=pos)
        assert d.isVisible() and d.locate is None

    drill(0)
    assert seen == [
        ("无人机", "攻击者", 101, [("Curse", "25,828"), ("Hurricane", "6,495"), ("Muninn", "6,194")])
    ]
    for mode in ("in_weapon", "in_quality", "class", "weapon", "quality"):
        d.combo.setCurrentIndex(d.combo.findData(mode))
        assert d.lane == int(mode.startswith("in_"))
        drill(3)
        assert seen[-1][0] == d.grid.item(0, 0).text()
        assert seen[-1][1] == ("攻击者" if d.lane else "目标角色")
        assert sum(int(n.replace(",", "")) for _, n in seen[-1][3]) == int(
            d.grid.item(0, 3).text().replace(",", "")
        )
    assert len(seen) == 6 and not d.mix.incoming
    d.combo.setCurrentIndex(d.combo.findData("in_class"))
    app.processEvents()
    assert d.mix.incoming and d.mix.isVisible()
    assert v.pin == 191 and (v.view.start, v.view.end) == (130, 230)
    d.peak.click()
    assert d.locate == v.view.stats[1].peak_offset


def test_type_histogram_card_selection_and_sources(offline, app):
    v = offline.review
    v.select(130, 230)
    card = v.metrics[1]
    expected = {"电磁": 11162.2, "热能": 9307.8, "动能": 7637, "爆炸": 38517, "混合": 6291, "未分类": 3227}
    assert card.types.isVisible() and "50.6%" in card.types.toolTip()
    assert "含估算 5,034.8 HP" in card.types.toolTip()
    assert type_totals(card.types.profiles) == expected
    v.set_smoothing(1)
    assert type_totals(card.types.profiles) == expected
    previous = v.chart.visible
    opened = []

    def read_dialog():
        d = app.activeModalWidget()
        if d:
            try:
                opened.append((d.combo.currentData(), d.type_chart.isVisible(), d.type_chart.amounts))
            finally:
                d.reject()

    QTimer.singleShot(30, read_dialog)
    QTest.mouseClick(card.types, CLICK)
    assert opened == [("in_type", True, expected)] and previous == v.chart.visible
    d = Breakdown(v.series, v.view, v, "in_type")
    d.show()
    app.processEvents()
    assert d.lane == 1 and d.grid.rowCount() == 8 and not d.grid.verticalScrollBar().isVisible()
    assert d.grid.item(0, 0).text() == "爆炸"
    assert sum(int(d.grid.item(i, 1).text()) for i in range(8)) == 51
    assert sum(int(d.grid.item(i, 3).text().replace(",", "")) for i in range(8)) == 76142
    assert not d.type_chart.grab().isNull()
    peer = d.peer_dialog(0)
    assert peer.by == "type" and peer.incoming and peer.grid.rowCount() == 3
    assert sum(int(peer.grid.item(i, 4).text().replace(",", "")) for i in range(3)) == 38517
    peer.close()
    d.resize(650, 370)
    app.processEvents()
    assert d.grid.geometry().bottom() < d.type_chart.y()
    assert d.type_chart.geometry().bottom() < d.note.y()
    d.switch_type.click()
    assert d.combo.currentData() == "in_class" and d.mix.isVisible() and not d.type_chart.isVisible()
    d.switch_type.click()
    assert d.type_chart.isVisible() and d.mix.isHidden()
    d.combo.setCurrentIndex(d.combo.findData("class"))
    assert d.switch_type.isHidden() and d.type_chart.isHidden()
    d.close()
    v.combined.click()
    assert card.types.profiles.total() == v.view.stats[1].total > sum(expected.values())
    v.combined.click()
    v.select(1, 1)
    assert not card.types.profiles and "无承伤" in card.types.toolTip()
    d = Breakdown(v.series, v.view, v, "in_type")
    assert d.grid.rowCount() == 0 and not d.type_chart.amounts and not d.peak.isEnabled()
    d.close()


def test_click_thermal_bar_preserves_hit_rows_and_separates_estimated_hp(offline, app, monkeypatch):
    v = offline.review
    v.select(130, 230)
    d = Breakdown(v.series, v.view, v, "in_type")
    d.show()
    app.processEvents()
    chart = d.type_chart
    assert chart.estimated == pytest.approx({"电磁": 3760.2, "热能": 5034.8, "动能": 3792})
    assert "激光炮" in chart.toolTip() and "混合炮" in chart.toolTip()
    assert "斜纹" in d.note.text()
    seen = []

    def capture(dialog):
        grid = dialog.grid
        seen.append(
            (
                dialog.by,
                dialog.name,
                dialog.info.text(),
                [
                    (grid.item(i, 0).text(), grid.item(i, 3).text(), grid.item(i, 4).text())
                    for i in range(grid.rowCount())
                ],
            )
        )
        return 0

    monkeypatch.setattr(DamagePeers, "exec", capture)
    left, step = chart.slots()
    heat = QPoint(round(left + step * 1.5), chart.height() - 32)
    QTest.mouseClick(chart, CLICK, pos=QPoint(heat.x(), 10))
    QTest.mouseClick(chart, Qt.MouseButton.RightButton, pos=heat)
    assert not seen
    # Offscreen QTest.mouseMove targets the first overlapping top-level window.
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(heat),
        QPointF(chart.mapToGlobal(heat)),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    app.sendEvent(chart, move)
    assert chart.hover == 1
    QTest.mouseClick(chart, CLICK, pos=heat)
    assert len(seen) == 1
    by, name, info, rows = seen[0]
    assert (by, name) == ("element", "热能") and "含估算 5,034.8 HP" in info
    assert rows == [
        ("Echo Arc", "0", "4,273"),
        ("Silver Wake", "2,528", "2,528"),
        ("Halo", "2,506.8", "2,506.8"),
    ]
    assert "9,307.8 HP" in info and "关联命中 13" in info
    laser = next(i for i in range(d.grid.rowCount()) if "激光炮" in d.grid.item(i, 0).text())
    direct = d.peer_dialog(laser)
    assert direct.by == "type" and direct.grid.item(0, 4).text() == "6,267"
    direct.close()
    d.close()
    v.combined.click()
    d = Breakdown(v.series, v.view, v, "in_type")
    combined = d.damage_dialog("element", "热能")
    assert combined.pilot.count() == 4
    combined.pilot.setCurrentText("白隼")
    assert combined.info.text() == info
    combined.pilot.setCurrentText("玄石")
    assert combined.grid.rowCount() == 0
    combined.close()
    d.close()


def test_combined_damage_peers_and_neutralizer_table(offline, app):
    v = offline.review
    v.combined.click()
    d = Breakdown(v.series, v.view, v, "class")
    row = next(i for i in range(d.grid.rowCount()) if d.grid.item(i, 0).text() == "无人机")
    peer = d.peer_dialog(row)
    assert peer.pilot.count() == 4 and peer.grid.rowCount() == 2
    peer.pilot.setCurrentText("青鸢")
    assert peer.grid.rowCount() == 0 and "没有" in peer.info.text()
    peer.pilot.setCurrentText("玄石")
    assert peer.grid.rowCount() == 1 and peer.grid.item(0, 1).text() == "Curse"
    peer.pilot.setCurrentIndex(0)
    assert peer.grid.rowCount() == 2
    peer.close()
    d.combo.setCurrentIndex(d.combo.findData(NEUT))
    assert d.grid.item(0, 5).text() == "88.43%" and d.grid.item(1, 5).text() == "85.65%"
    assert "87.04%" in d.info.text()
    d.combo.setCurrentIndex(d.combo.findData("module"))
    assert [d.grid.item(0, j).text() for j in (1, 2, 4, 5)] == ["18", "1,880", "2,160", "87.04%"]
    d.close()


@pytest.mark.parametrize(
    "lane, mode, ship, amount, pct",
    [
        (NEUT, "module", "Hurricane", "955", "88.43%"),
        (IN_NEUT, "in_module", "Hurricane", "4,032", "50.25%"),
        (2, "rep_in_module", "Basilisk", "112,805", None),
        (3, "rep_out_module", "Vagabond", "67,607", None),
        (NET, "cap_module", "Hurricane", "4,032", "50.25%"),
    ],
)
def test_card_double_click_module_then_reverse(offline, app, lane, mode, ship, amount, pct):
    v = offline.review
    if lane == NEUT:
        v.list.setCurrentRow(
            next(i for i, f in enumerate(v.shown) if v.alias(f.pilot) == "玄石" and f.duration == 241)
        )
    v.power.click()
    v.locate(115)
    assert v.chart.visible == CAP_LANES and v.chart.cap_only and v.overview.visible == CAP_LANES
    assert not v.chart.grab().isNull()
    seen = []

    def inspect_card():
        d = app.activeModalWidget()
        try:
            seen.append(d.combo.currentData())
        finally:
            d.reject()

    QTimer.singleShot(20, inspect_card)
    QTest.mouseClick(v.metrics[lane].more, CLICK)
    assert seen == [mode]
    d = Breakdown(v.series, v.view, v, mode)
    d.show()
    app.processEvents()

    def inspect_row():
        child = app.activeModalWidget()
        if not child:
            return
        try:
            if isinstance(child, ModulePeers):
                seen.append(
                    (
                        child.name,
                        child.grid.horizontalHeaderItem(0).text(),
                        [child.grid.item(0, j).text() for j in range(child.grid.columnCount())],
                        child.duration,
                    )
                )
        finally:
            child.accept()

    def double_click(col, row=0):
        app.processEvents()
        pos = d.grid.visualItemRect(d.grid.item(row, col)).center()
        QTest.mouseClick(d.grid.viewport(), CLICK, pos=pos)
        QTimer.singleShot(20, inspect_row)
        QTest.mouseDClick(d.grid.viewport(), CLICK, pos=pos)

    double_click(0)
    name, header, fields, duration = seen[1]
    assert name == d.grid.item(0, 0).text() and duration == v.view.duration
    assert header == ("目标角色" if lane in (3, NEUT) else "来源角色")
    assert fields[1] == ship and fields[4] == amount
    if pct:
        assert fields[7] == pct
    else:
        assert fields[7].endswith("%")
    assert d.isVisible() and d.locate is None
    d.flip.click()
    assert d.combo.currentData() == lane
    target_row = next(
        i for i in range(d.grid.rowCount()) if d.grid.item(i, 0).text() == fields[0] + " · " + fields[1]
    )
    double_click(1, target_row)
    assert seen[2][1] == "模块" and seen[2][2][0] == name
    d.flip.click()
    assert d.combo.currentData() == mode and d.grid.item(0, 0).text() == name
    assert v.pin == 115 and v.power.isChecked()
    d.reject()


def test_combined_incoming_module_and_ewar_scope(offline, app):
    v = offline.review
    v.combined.click()
    v.power.click()
    assert v.chart.cap_lanes == CAP_LANES
    assert v.metrics[IN_NEUT].efficiency == "52.58%"
    v.select(0, 115)
    d = Breakdown(v.series, v.view, v, "in_module")
    peer = d.peer_dialog(0)
    assert peer.grid.rowCount() == 1 and peer.grid.item(0, 1).text() == "Curse"
    assert peer.duration == 116
    peer.close()
    d.combo.setCurrentIndex(d.combo.findData("ew_module"))
    row = next(i for i in range(d.grid.rowCount()) if "ECM" in d.grid.item(i, 1).text())
    ew = d.peer_dialog(row)
    assert ew.grid.columnCount() == 4 and ew.grid.item(0, 1).text() == "Blackbird"
    assert "效率" not in ew.info.text() and ew.grid.horizontalHeaderItem(3).text() == "次数占比"
    ew.close()
    d.flip.click()
    assert d.combo.currentData() == "events" and d.grid.columnCount() == 4
    d.close()


def test_cap_filter_separates_effects_and_clears_on_mode_change(offline, app):
    v = offline.review
    v.combined.click()
    d = Breakdown(v.series, v.view, v, "cap_module")
    d.show()
    app.processEvents()
    assert d.cap_filter.isVisible() and d.grid.rowCount() == 6
    for kind, total in [
        ("transfer_out", 2560),
        ("transfer_in", 6900),
        ("drain_out", 249),
        ("drain_in", 204),
        ("neut_in", 7853),
        ("neut_out", 1880),
    ]:
        d.cap_filter.setCurrentIndex(d.cap_filter.findData(kind))
        assert d.grid.rowCount() == 1 and d.module_groups[0].first.kind == kind
        assert d.grid.item(0, 2).text() == f"{total:,}" and f"{total:,}" in d.info.text()
        child = d.peer_dialog(0)
        assert child.incoming == kind.endswith("_in") and not child.net
        child.close()
        d.flip.click()
        assert not d.by_module and sum(g.use.actual for g in d.module_groups) == total
        reverse = d.peer_dialog(0)
        assert reverse.grid.item(0, 0).text() == d.module_groups[0].first.module
        reverse.close()
    d.combo.setCurrentIndex(d.combo.findData(NET))
    assert d.cap_filter.isHidden() and d.net_only and d.cap_kind is None
    assert sum(g.net for g in d.module_groups) == v.view.stats[NET].total
    d.flip.click()
    assert d.by_module and d.grid.rowCount() == 6 and not d.net_only
    d.close()


def test_incoming_only_zero_and_mixed_pilot_filter(offline, app, tmp_path):
    paths = []
    for owner, n in (("Alpha", 100), ("Beta", 25)):
        path = tmp_path / (owner + ".txt")
        path.write_text(
            f"Listener: {owner}\nSession Started: 2026.01.01 00:00:00\n"
            "[ 2026.01.01 00:00:00 ] (combat) <color=0xffe57f7f>0 GJ</color> energy neutralized Z - Mod\n"
            f"[ 2026.01.01 00:00:01 ] (combat) <color=0xffe57f7f>{n} GJ</color> energy neutralized Z - Mod\n",
            encoding="utf-8",
        )
        paths.append(path)
    offline.load_history(paths, review=True)
    until(lambda: not offline.busy)
    v = offline.review
    v.combined.click()
    v.select(0, 0)
    d = Breakdown(v.series, v.view, v)
    assert d.lane == IN_NEUT and d.grid.item(0, 5).text() == "待标定" and not d.peak.isEnabled()
    d.close()
    v.whole()
    d = Breakdown(v.series, v.view, v, "in_module")
    peer = d.peer_dialog(0)
    assert peer.grid.item(0, 1).text() == "未记录" and peer.grid.item(0, 7).text() == "50.00%"
    assert peer.grid.item(0, 4).text() == "125"
    peer.pilot.setCurrentText("Beta")
    assert peer.grid.item(0, 4).text() == "25" and peer.grid.item(0, 6).text() == "50"
    peer.close()
    d.close()


def test_empty_and_miss_only_damage_and_neut_details(offline, app, tmp_path):
    path = tmp_path / "misses.txt"
    path.write_text(
        "Listener: Example\nSession Started: 2026.01.01 00:00:00\n"
        "[ 2026.01.01 00:00:00 ] (combat) Your Warrior II misses Beta completely\n"
        "[ 2026.01.01 00:00:02 ] (combat) <color=0xff7fffff>100 GJ</color> energy neutralized Beta - Test\n",
        encoding="utf-8",
    )
    offline.load_history([path], review=True)
    until(lambda: not offline.busy)
    v = offline.review
    d = Breakdown(v.series, v.view, v)
    assert d.combo.currentData() == NEUT and d.grid.item(0, 2).text() == "100"
    d.combo.setCurrentIndex(d.combo.findData("class"))
    assert d.grid.rowCount() == 1 and d.grid.item(0, 2).text() == "1"
    assert d.grid.item(0, 5).text() == "—" and not d.peak.isEnabled()
    peer = d.peer_dialog(0)
    assert [peer.grid.item(0, i).text() for i in (0, 1, 3, 4, 6)] == ["Beta", "未记录", "1", "0", "—"]
    peer.close()
    d.close()
    v.offense.click()
    v.select(1, 1)
    d = Breakdown(v.series, v.view, v, "class")
    assert d.grid.rowCount() == 0 and not d.peak.isEnabled()
    d.combo.setCurrentIndex(d.combo.findData(NEUT))
    assert d.grid.rowCount() == 0 and not d.peak.isEnabled()
    d.close()
    assert not v.chart.grab().isNull()


def fixture_txt(path):
    t = 1796964720
    rows = [
        (0, "combat", "80 from X - Hits"),
        (1, "combat", "225 remote armor repaired by Tester - Rep"),
        (3, "None", "Jumping from System A to System B"),
        (5, "combat", "200 to Y - Hits"),
    ]
    text = f"Listener: Test Pilot\nSession Started: {utc(t - 20, TIME_FMT)}\n"
    text += "".join(f"[ {utc(t + offset, TIME_FMT)} ] ({channel}) {body}\n" for offset, channel, body in rows)
    path.write_text(text, encoding="utf-8")


def test_load_snapshot_switch_library_and_return(offline, tmp_path, app):
    w = offline
    p = tmp_path / "synthetic.txt"
    fixture_txt(p)
    original = p.read_bytes()
    w.load_history([p], review=True)
    until(lambda: not w.busy)
    assert w.reviewing and not w.demo
    v = w.review
    assert len(v.shown) == 2 and v.series.fight.pilot == "Test Pilot"
    assert v.series.fight.system == "System A"
    assert v.metrics[2].value.mean is None and v.metrics[2].value.total == 225
    assert not v.combined.isVisible()
    v.list.setCurrentRow(0)
    assert v.view.duration == 1
    assert not v.chart.grab().isNull()
    v.play.click()
    assert w.now == 1796964725 and not w.reviewing
    w.playback.analysis.click()
    assert w.review.series.fight.system == "System B"
    d = Library(tmp_path)
    d.show()
    until(lambda: len(d.catalog) == 1)
    assert d.classic.isEnabled() and d.ok.isEnabled()
    d.classic.click()
    assert d.paths == [p] and not d.review
    d.close()
    w.load_history([p], review=False)
    until(lambda: not w.busy)
    assert not w.reviewing and w.replay is not None
    assert p.read_bytes() == original


def test_legacy_opacity_migration_preview_cancel_and_reopen(app, tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"version": 1, "opacity": 81}), encoding="utf8")
    cfg = Settings.read(path)
    assert (cfg.opacity, cfg.compact_opacity) == (81, 81)
    w = MainWindow(path, directory=tmp_path, watch=False, initial_demo=True)
    w.show()
    app.processEvents()
    preview = []

    def apply():
        dlg = app.activeModalWidget()
        dlg.opacity.setValue(94)
        dlg.compact_opacity.setValue(61)
        preview.append(w.windowOpacity())
        dlg.ok.click()

    QTimer.singleShot(20, apply)
    w.preferences()
    assert preview[0] == pytest.approx(0.94, abs=0.005)
    assert (w.cfg.opacity, w.cfg.compact_opacity) == (94, 61)
    w.bar.compact.click()
    assert w.windowOpacity() == pytest.approx(0.61, abs=0.005)

    def cancel():
        dlg = app.activeModalWidget()
        dlg.compact_opacity.setValue(52)
        preview.append(w.windowOpacity())
        dlg.reject()

    QTimer.singleShot(20, cancel)
    w.preferences()
    assert preview[1] == pytest.approx(0.52, abs=0.005)
    assert w.windowOpacity() == pytest.approx(0.61, abs=0.005)
    w.show_review()
    assert w.windowOpacity() == 1
    w.review.drill_down()
    assert w.windowOpacity() == pytest.approx(0.61, abs=0.005)
    w.close()
    w = MainWindow(path, directory=tmp_path, watch=False, initial_demo=True)
    assert w.cfg.compact and w.windowOpacity() == pytest.approx(0.61, abs=0.005)
    w.set_compact(False)
    assert w.windowOpacity() == pytest.approx(0.94, abs=0.005)
    w.close()
    assert Settings.read(path).compact_opacity == 61


def test_review_settings_persist_separately_from_monitor_layout(offline, tmp_path):
    w = offline
    v = w.review
    v.slider.setValue(37)
    v.gap.setValue(155)
    v.extend.setChecked(True)
    w.close()
    read = Settings.read(tmp_path / "settings.json")
    assert (read.window, read.smooth, read.battle_gap, read.repair_extends) == (10, 37, 155, True)
    assert read.geometry == [] and read.compact_geometry == [] and not read.pilots


def test_loop_and_pause_keep_cursor_in_the_selected_span(offline, app):
    w = offline
    v = w.review
    v.select(24, 29)
    v.speed.setCurrentText("60×")
    v.preview.click()
    assert v.pulse.isActive() and v.pin == 24
    until(lambda: not v.pulse.isActive())
    assert v.pin == 29
    QTest.keyClick(w, Qt.Key.Key_L)
    QTest.keyClick(w, Qt.Key.Key_P)
    assert v.loop.isChecked() and v.pulse.isActive() and v.pin == 24
    QTest.qWait(215)
    assert 24 <= v.pin <= 29 and v.pulse.isActive()
    v.select(123, 123)
    assert v.pin == 123 and not v.pulse.isActive() and not v.preview.isEnabled()
    v.whole()
    v.preview.click()
    v.play.click()
    assert not w.reviewing and not v.pulse.isActive()


def test_local_txt_drag_drop_loads_review_and_ignores_foreign_urls(offline, tmp_path):
    w = offline
    data = QMimeData()
    pos = QPoint(60, 80)
    for url in (QUrl("https://example.invalid/sample.txt"), QUrl.fromLocalFile(str(tmp_path / "demo.png"))):
        data.setUrls([url])
        ev = QDragEnterEvent(pos, Qt.DropAction.CopyAction, data, CLICK, Qt.KeyboardModifier.NoModifier)
        w.dragEnterEvent(ev)
        assert not ev.isAccepted()
    path = tmp_path / "临时日志.txt"
    fixture_txt(path)
    data.setUrls([QUrl.fromLocalFile(str(path))])
    ev = QDragEnterEvent(pos, Qt.DropAction.CopyAction, data, CLICK, Qt.KeyboardModifier.NoModifier)
    w.dragEnterEvent(ev)
    assert ev.isAccepted()
    drop = QDropEvent(QPointF(pos), Qt.DropAction.CopyAction, data, CLICK, Qt.KeyboardModifier.NoModifier)
    w.dropEvent(drop)
    until(lambda: not w.busy)
    assert drop.isAccepted() and w.reviewing and len(w.review.shown) == 2 and not w.demo


def test_review_preferences_and_existing_hidden_character(offline, app, tmp_path):
    w = offline
    v = w.review
    v.select(6, 25)
    assert not v.heading.entire and "04:52:06" in v.heading.subtitle
    assert v.heading.subtitle.endswith("04:52:25 UTC")
    seen = []

    def apply():
        dialog = app.activeModalWidget()
        dialog.opacity.setValue(88)
        dialog.compact_opacity.setValue(62)
        seen.append(w.windowOpacity())
        dialog.ok.click()

    QTimer.singleShot(30, apply)
    v.settings.click()
    assert seen == [1.0] and w.windowOpacity() == 1
    path = tmp_path / "example.txt"
    fixture_txt(path)
    w.cfg.remember("Test Pilot").hidden = True
    w.load_history([path], review=True)
    until(lambda: not w.busy)
    v.play.click()
    assert w.board.rows[0].pilot == "Test Pilot" and w.cfg.pilots["Test Pilot"].hidden
    assert w.windowOpacity() == pytest.approx(0.88, abs=0.005)
    w.set_compact(True)
    assert w.windowOpacity() == pytest.approx(0.62, abs=0.005)
    w.playback.analysis.click()
    assert w.windowOpacity() == 1 and w.reviewing
    w.close()
    reloaded = MainWindow(tmp_path / "settings.json", directory=tmp_path, review_only=True)
    reloaded.show()
    app.processEvents()
    assert reloaded.reviewing and reloaded.cfg.compact and reloaded.windowOpacity() == 1
    reloaded.review.drill_down()
    assert reloaded.windowOpacity() == pytest.approx(0.62, abs=0.005)
    reloaded.close()


def test_leaving_review_releases_history_objects(app, tmp_path):
    w = MainWindow(tmp_path / "settings.json", directory=tmp_path, watch=False, initial_demo=True)
    w.show()
    app.processEvents()
    w.playback.analysis.click()
    assert w.reviewing and w.review.replay and w.review.fights
    w.leave()
    assert w.replay is None and w.review.replay is None and w.review.series is None
    assert w.review.chart.series is None and not w.review.fights
    w.start_demo()
    w.playback.analysis.click()
    assert w.reviewing and w.review.series and w.review.fights
    w.close()
