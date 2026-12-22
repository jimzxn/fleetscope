"""Qt integration tests use synthetic data and an isolated configuration directory."""

import json
import os
import time

import pytest
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from fleetscope import details
from fleetscope.board import TYPE_COL
from fleetscope.damage_types import TYPE_BARS, type_totals
from fleetscope.dialogs import Library, Roster, TimeJump
from fleetscope.engine import snapshot
from fleetscope.events import TIME_FMT, utc
from fleetscope.fitting import FitDialog
from fleetscope.profiles import Fit, Pilot, Settings
from fleetscope.replay import demo_replay, load_files
from fleetscope.rufa_dialog import RufaDialog
from fleetscope.style import configure
from fleetscope.window import MainWindow


@pytest.fixture(scope="session")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    q = QApplication.instance() or QApplication([])
    q.setQuitOnLastWindowClosed(False)
    configure(q)
    return q


@pytest.fixture()
def window(app, tmp_path):
    logs = tmp_path / "Gamelogs"
    logs.mkdir()
    w = MainWindow(tmp_path / "settings.json", directory=logs, watch=False, initial_demo=True)
    w.resize(1180, 760)
    w.show()
    app.processEvents()
    yield w
    w.close()
    app.processEvents()


def spin_until(check, timeout=4000):
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if check() else None)
    timer.start(15)
    stop = QTimer()
    stop.setSingleShot(True)
    stop.timeout.connect(loop.quit)
    stop.start(timeout)
    if not check():
        loop.exec()
    timer.stop()
    stop.stop()
    assert check()


def write_log(path, pilot, t, body):
    msg = f"Listener: {pilot}\r\nSession Started: {utc(t - 80, TIME_FMT)}\r\n[ {utc(t, TIME_FMT)} ] (combat) {body}\r\n"
    path.write_bytes(msg.encode())


@pytest.mark.parametrize("index, header", [(1, "目标角色"), (5, "目标角色"), (6, "攻击者"), (7, "攻击者")])
def test_damage_double_click_pauses_and_matches_inspector(window, app, index, header):
    window.choose(window.order[2])
    ins = window.inspector
    ins.tabs.button(3).click()
    ins.damage.setCurrentIndex(index)
    app.processEvents()
    clicked = ins.table.model().index(0, 0)
    pos = ins.table.visualRect(clicked).center()
    seen = []

    def read_modal():
        dialog = app.activeModalWidget()
        if dialog:
            try:
                seen.append(
                    (
                        dialog.grid.horizontalHeaderItem(0).text(),
                        dialog.name,
                        dialog.duration,
                        sum(
                            int(dialog.grid.item(i, 4).text().replace(",", ""))
                            for i in range(dialog.grid.rowCount())
                        ),
                    )
                )
            finally:
                dialog.reject()

    expected = (
        header,
        clicked.data(),
        ins.sample.width,
        int(ins.table.model().index(0, 1).data().replace(",", "")),
    )
    window.replay.playing = True
    QTest.mouseClick(ins.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    QTimer.singleShot(20, read_modal)
    QTest.mouseDClick(ins.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert seen == [expected] and not window.replay.playing


@pytest.mark.parametrize(
    "pilot,tab,kind,hull",
    [
        ("玄石", 0, "neut_out", "Curse"),
        ("白隼", 0, "neut_in", "Curse"),
        ("白隼", 0, "transfer_in", "Guardian"),
        ("青鸢", 0, "transfer_out", "Guardian"),
        ("玄石", 0, "drain_in", "Curse"),
        ("玄石", 0, "drain_out", "Hurricane"),
        ("白隼", 2, "armor_out", "Vagabond"),
        ("白隼", 2, "shield_in", "Basilisk"),
        ("白隼", 1, "ecm_in", "Blackbird"),
    ],
)
def test_inspector_module_click_is_snapshot_scoped(window, app, pilot, tab, kind, hull):
    window.open_review_demo()
    v = window.review
    key = next(k for k in window.replay.tracks if v.alias(k) == pilot)
    window.inspect_moment(key, v.series.fight.start + 115)
    window.set_width(30)
    ins = window.inspector
    ins.tabs.button(tab).click()
    if tab == 2:
        assert ins.rep_direction.isVisible()
        ins.rep_direction.setCurrentIndex(int(kind.endswith("_in")))
    app.processEvents()
    row = next(i for i, (action, _) in ins.plot.data.module_rows.items() if action == kind)
    clicked = ins.table.model().index(row, 2)
    ins.table.scrollTo(clicked)
    app.processEvents()
    seen = []

    def check():
        d = app.activeModalWidget()
        if d:
            try:
                seen.append((d.duration, d.grid.item(0, 1).text(), d.group.first.kind, d.grid.columnCount()))
            finally:
                d.reject()

    window.replay.playing = True
    pos = ins.table.visualRect(clicked).center()
    QTest.mouseClick(ins.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    QTimer.singleShot(20, check)
    QTest.mouseDClick(ins.table.viewport(), Qt.MouseButton.LeftButton, pos=pos)
    assert seen == [(300 if tab == 1 else 30, hull, kind, 4 if tab == 1 else 8)]
    assert not window.replay.playing


def test_all_panels_and_controls(window, app):
    w = window
    assert len(w.board.rows) == 3
    assert not w.playback.isHidden() and w.inspector.isVisible()
    assert w.board.rows[0].efficiency == pytest.approx(100 / 3)
    for i in range(5):
        w.inspector.tabs.button(i).click()
        app.processEvents()
        assert w.cfg.panel == i and not w.grab().isNull()
        assert w.inspector.table.rowCount() > 0
    assert w.inspector.export.isVisible()
    w.inspector.tabs.button(1).click()
    w.choose(w.order[1])
    before = w.inspector.table.rowCount()
    w.inspector.seen.click()
    assert w.inspector.table.rowCount() > before
    w.inspector.tabs.button(3).click()
    w.choose(w.order[2])
    for i in range(w.inspector.damage.count()):
        w.inspector.damage.setCurrentIndex(i)
        assert w.inspector.table.rowCount() > 0
    assert w.inspector.damage.currentText() == "承伤 · 伤害类型"
    assert w.inspector.type_chart.isVisible() and not w.inspector.plot.isVisible()
    w.inspector.damage.setCurrentText("承伤 · 伤害分类")
    assert w.inspector.plot.isVisible() and not w.inspector.type_chart.isVisible()
    assert "攻击者" in w.inspector.note.toolTip()
    w.inspector.damage.setCurrentText("输出 · 伤害分类")
    assert w.inspector.table.rowCount() == 2 and "对外毁电" in w.inspector.note.toolTip()
    w.bar.periods.button(5).click()
    assert all(s.width == 5 for s in w.board.rows)
    w.bar.periods.button(30).click()
    assert w.cfg.window == 30
    w.bar.compact.click()
    app.processEvents()
    assert w.cfg.compact and not w.inspector.isVisible()
    w.bar.pin.click()
    assert w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    w.bar.pin.click()
    w.bar.compact.click()
    app.processEvents()
    assert w.inspector.isVisible()
    w.detail_visible(False)
    w.footer.show_details.click()
    assert w.cfg.details and w.inspector.isVisible()


@pytest.mark.parametrize("mini,width", [(True, 704), (False, 892)])
def test_type_column_opens_matching_pilot_and_updates_histogram(window, app, mini, width):
    w = window
    w.set_compact(mini)
    w.resize(width, w.height())
    app.processEvents()
    board, ins = w.board, w.inspector
    x, width = board.spans()[TYPE_COL]
    assert width >= 11 * len(TYPE_BARS)
    assert board.total_types.total() == sum(row.sums["hit_in"] for row in board.rows)
    pos = QPoint(x + width // 2, board.head + board.row_height * 3 // 2)
    QTest.mouseDClick(board, Qt.MouseButton.LeftButton, pos=pos)
    app.processEvents()
    assert w.choice == w.order[1] and not w.cfg.compact
    assert ins.type_chart.isVisible() and ins.damage.currentText() == "承伤 · 伤害类型"
    for seconds in (5, 10, 30):
        w.set_width(seconds)
        assert ins.type_chart.seconds == seconds
        assert ins.type_chart.amounts == type_totals(board.rows[1].damage_types)
        assert ins.type_chart.amounts.total() == board.rows[1].sums["hit_in"]
    w.choose(w.order[0])
    assert ins.type_chart.amounts == type_totals(board.rows[0].damage_types)
    assert "DPS" in ins.type_chart.toolTip() and not ins.type_chart.grab().isNull()
    removed = board.rows[2].damage_types.total()
    before = board.total_types.total()
    w.hide_pilot(w.order[2])
    assert board.total_types.total() == before - removed
    ins.select_tab(0)
    assert ins.plot.isVisible() and not ins.type_chart.isVisible()


def test_live_incoming_types_use_only_new_listener_hits(app, tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    w = MainWindow(tmp_path / "settings.json", directory=logs)
    try:
        w.show()
        spin_until(lambda: bool(w.fleet.last_batch.sampled))
        t = int(time.time())
        log = logs / "one.txt"
        write_log(log, "Pilot A", t, "80 from Hostile - Scourge Heavy Missile - Hits")
        spin_until(lambda: bool(w.board.rows) and w.board.total_types["动能"] == 80)
        w.show_damage_types("Pilot A")
        with log.open("ab") as stream:
            for body in (
                "20 from Hostile - Nova Torpedo - Hits",
                "40 to Hostile - Hammerhead II - Hits",
                "Hostile misses you completely - Acolyte II",
            ):
                stream.write(f"[ {utc(t, TIME_FMT)} ] (combat) {body}\n".encode())
        spin_until(lambda: w.inspector.type_chart.amounts.total() == 100)
        assert w.board.total_types == w.inspector.type_chart.amounts == {"动能": 80, "爆炸": 20}
        assert w.inspector.table.rowCount() == 3  # Misses only affect the attempt counts.
        with log.open("ab") as stream:
            for body in (
                "100 from Laser Pilot - Mega Pulse Laser II - Hits",
                "200 from Rail Pilot - 250mm Railgun II - Hits",
                "120 from Beam Pilot - Imperial Navy Multifrequency L - Hits",
                "110 from Laser Pilot - Scorch M - Hits",
                "100 to Another - 425mm Railgun II - Hits",
            ):
                stream.write(f"[ {utc(t, TIME_FMT)} ] (combat) {body}\n".encode())
        chart = w.inspector.type_chart
        spin_until(lambda: chart.total == 630)
        assert (
            chart.amounts
            == type_totals(w.board.total_types)
            == {"电磁": 220, "热能": 190, "动能": 200, "爆炸": 20}
        )
        assert chart.estimated == {"电磁": 220, "热能": 190, "动能": 120}
        assert "斜纹" in chart.toolTip() and "电磁60%" in chart.toolTip()
        seen = []
        w.inspector.damage_selected.disconnect(w.damage_peers)
        w.inspector.damage_selected.connect(lambda *args: seen.append(args))
        left, step = chart.slots()
        QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=QPoint(round(left + step * 1.5), 74))
        QTest.mouseClick(chart, Qt.MouseButton.LeftButton, pos=QPoint(round(left + step * 5.5), 74))
        assert seen == [("热能", True, "element")]
    finally:
        w.close()


def test_selection_reorder_hide_and_demo_isolation(window, app):
    w = window
    first, second, third = w.order
    QTest.mouseClick(
        w.board, Qt.MouseButton.LeftButton, pos=QPoint(20, w.board.head + w.board.row_height + 20)
    )
    assert w.choice == second
    w.reorder(first, third)
    assert w.order == [second, third, first]
    w.hide_pilot(second)
    assert len(w.board.rows) == 2 and w.choice == third
    w.choose(first)
    w.set_fit(1)
    assert w.profiles[first].selected == 1
    w.set_mode(2)
    assert w.profiles[first].mode == 2
    w.leave()
    assert not w.profiles and not w.board.rows
    w.save()
    assert not Settings.read(w.config_path).pilots
    w.start_demo()
    assert w.order == [first, second, third]


def test_playback_seek_and_time_jump(window, app):
    w = window
    start = w.now
    w.playback.speed.setCurrentText("5×")
    w.playback.play.click()
    assert w.replay.playing and w.replay.speed == 5
    w.last_tick -= 1.01
    w.tick()
    assert w.now >= start + 5
    w.playback.prev.click()
    assert not w.replay.playing
    w.playback.track.setValue(0)
    assert w.replay.now == w.replay.start
    dialog = TimeJump(w.replay, w)
    dialog.time.setText("04:53:39")
    dialog.submit()
    assert w.replay.now == start
    with pytest.raises(ValueError):
        w.replay.goto("00:00:01")
    with pytest.raises(ValueError):
        w.replay.goto("not a time")
    w.second(-1)
    assert w.now == start - 1
    w.playback.live.click()
    assert w.replay is None and not w.playback.isVisible()


def test_export_private_report(window, monkeypatch, tmp_path):
    w = window
    w.inspector.select_tab(4)
    path = tmp_path / "summary.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(path), ""))
    w.inspector.export.click()
    txt = path.read_text(encoding="utf-8")
    for token in (
        *w.order,
        "Ion Lance",
        "Vera Beam",
        "Guardian",
        "demo.txt",
        "Test II",
        "Remote Armor Repairer",
        "[ 2026.",
        str(tmp_path),
    ):
        assert token not in txt
    parsed = json.loads(txt)
    assert parsed["window"]["outgoing_efficiency_pct"] == 33.3333
    assert parsed["window"]["outgoing_zero"] == 2
    assert "outgoing_delta_hp_s" not in parsed["window"]
    assert parsed["window"]["outgoing_hp_s"] == 801 / 4
    assert parsed["window"]["received_hp_s"] == 600 / 21
    assert parsed["window"]["in_neut_gj_s"] == 31
    assert "log_timestamp_to_detection_seconds" not in parsed


def test_fitting_edit_duplicate_and_cancel(app):
    saved = Pilot(fits=[Fit("Alpha", weapon_dps=250)], selected=0)
    d = FitDialog("Pilot A", saved)
    d.show()
    d.boxes["capacity"].setText("2,500")
    d.boxes["recharge"].setText("125")
    d.boxes["regular"].setText("30")
    d.boxes["drone_dps"].setText("75")
    d.add_group()
    for n, item in enumerate(("2", "250", "5", "30"), 1):
        d.repairs.cellWidget(0, n).setText(item)
    d.copy_btn.click()
    assert d.current == 1
    d.boxes["name"].setText("Bravo")
    d.save_btn.click()
    assert d.pilot.selected == 1 and d.pilot.fit.paper == 325 and d.pilot.fit.peak_rate == 50
    assert d.pilot.fit.repairs[0].rate == 100 and d.pilot.fit.repairs[0].cost == 12
    assert saved.fit.capacity is None and saved.selected == 0 and len(saved.fits) == 1
    d2 = FitDialog("Pilot A", d.pilot)
    d2.del_btn.click()
    d2.reject()
    assert len(d.pilot.fits) == 2


def test_rufa_file_reload_manual_override_and_cancel(app, tmp_path):
    path = tmp_path / "本机配装.txt"
    text = "舰队 (茶隼级)\nDPS: 54.2 (武器: 54.2, 无人机: 0, 单轮伤害: 611)\n电容: 412 GJ"
    path.write_text(text, encoding="utf-8")
    d = RufaDialog("Demo", None)
    d.show()
    d.file.setText(str(path))
    d.read.click()
    spin_until(lambda: d.job is None)
    assert d.apply_btn.isEnabled() and "ship_dps" in d.selected()
    d.apply_btn.click()
    fit = d.result_fit
    assert fit.paper == 54.2 and fit.capacity == 412
    edit = FitDialog("Demo", Pilot(fits=[fit], selected=0))
    edit.show()
    edit.boxes["capacity"].setText("777")
    edit.save_btn.click()
    revised = edit.pilot.fit
    assert revised.rufa and "capacity" not in revised.rufa.synced
    assert fit.capacity == 412
    path.write_text(text.replace("54.2", "68.8"), encoding="utf-8")
    d2 = RufaDialog("Demo", revised)
    d2.show()
    assert d2.updating and d2.file.text() == str(path)
    d2.read.click()
    spin_until(lambda: d2.job is None)
    assert "文件有更新" in d2.status.text() and "capacity" not in d2.selected()
    d2.apply_btn.click()
    assert d2.result_fit.paper == 68.8 and d2.result_fit.capacity == 777
    edit = FitDialog("Demo", Pilot(fits=[d2.result_fit], selected=0))
    edit.show()
    edit.copy_btn.click()
    assert edit.pilot.fits[1].rufa is None
    edit.list.setCurrentRow(0)
    assert edit.unlink_btn.isVisible()
    edit.unlink_btn.click()
    assert edit.pilot.fits[0].rufa is None and edit.pilot.fits[0].paper == 68.8
    edit.reject()
    assert d2.result_fit.rufa
    failed = RufaDialog("Demo", fit)
    failed.show()
    failed.mode.setCurrentIndex(1)
    failed.pasted.setPlainText("unknown")
    failed.read.click()
    spin_until(lambda: failed.job is None)
    assert "已保留" in failed.status.text() and not failed.apply_btn.isEnabled()
    failed.reject()
    assert failed.result_fit is None


def test_rufa_controls_in_both_layouts(window, app):
    w = window
    assert w.inspector.rufa.isVisible() and not w.footer.rufa.isVisible()
    owner = w.choice
    count = len(w.profiles[owner].fits)

    def fill():
        d = app.activeModalWidget()
        assert isinstance(d, RufaDialog)
        d.mode.setCurrentIndex(1)
        d.pasted.setPlainText("Fleet (Kestrel)\nDPS: 54.2 (Weapons: 54.2, Drones: 0, Volley: 611)")
        d.read.click()
        d.job.finished.connect(lambda: QTimer.singleShot(10, d.apply_btn.click))

    QTimer.singleShot(10, fill)
    w.inspector.rufa.click()
    assert w.profiles[owner].fit.paper == 54.2 and len(w.profiles[owner].fits) == count + 1
    w.set_compact(True)
    assert w.footer.rufa.isVisible()
    QTimer.singleShot(10, lambda: app.activeModalWidget().reject())
    w.footer.rufa.click()
    assert len(w.profiles[owner].fits) == count + 1


def test_rufa_cancel_in_progress(app, monkeypatch):
    def work(source, cancelled):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not cancelled():
            time.sleep(0.01)
        return None

    monkeypatch.setattr("fleetscope.rufa_dialog.preview_source", work)
    dialog = RufaDialog("Tester", None)
    dialog.show()
    dialog.read.click()
    dialog.close()
    spin_until(lambda: dialog.job is None)
    assert dialog.isHidden() and dialog.result_fit is None


def test_roster_and_search(app, tmp_path):
    now = int(time.time()) - 10
    write_log(tmp_path / "one.txt", "Test 1", now, "154 remote armor repaired to Test 2 - Medium Repairer")
    write_log(
        tmp_path / "two.txt", "Test 2", now + 1, "154 remote armor repaired by Test 1 - Medium Repairer"
    )
    write_log(tmp_path / "three.txt", "Test 3", now - 450, "20 from NPC - Hits")
    d = Library(tmp_path)
    d.show()
    spin_until(lambda: len(d.catalog) == 3)
    d.category.setCurrentText("含给修")
    assert len(d.selection()) == 1 and d.selection()[0].pilot == "Test 1"
    d.join.click()
    assert {s.pilot for s in d.selection()} == {"Test 1", "Test 2"}
    d.submit()
    r = load_files(d.paths)
    assert len(r.tracks) == 2
    roster = Roster([], {}, "", tmp_path)
    roster.show()
    spin_until(lambda: len(roster.keys) == 3)
    roster.alias.setText("医疗")
    roster.group.setText("支援")
    roster.pin.click()
    pilot = roster.current
    roster.move_item(1)
    roster.submit()
    assert roster.keys[1] == pilot and roster.profiles[pilot].alias == "医疗"
    assert roster.profiles[pilot].pinned and roster.profiles[pilot].group == "支援"


def test_real_thread_and_background_return(app, tmp_path):
    path = tmp_path / "Gamelogs"
    path.mkdir()
    w = MainWindow(tmp_path / "userdata" / "settings.json", directory=path)
    try:
        w.show()
        spin_until(lambda: bool(w.fleet.last_batch.sampled))
        assert w.idle.isVisible()
        t = int(time.time())
        write_log(path / "one.txt", "Pilot A", t, "Warp scramble attempt from Hostile to you!")
        spin_until(lambda: len(w.board.rows) == 1)
        assert w.board.rows[0].alert == "受电子战"
        w.start_demo()
        with (path / "one.txt").open("ab") as f:
            f.write(f"[ {utc(t, TIME_FMT)} ] (combat) 100 remote armor repaired to Test - Armor\n".encode())
        spin_until(lambda: w.fleet.sessions["Pilot A"].combat == 2)
        assert all(not s.alert for s in w.board.rows)
        w.leave()
        assert len(w.board.rows) == 1 and w.board.rows[0].rep_out is None
        assert w.board.rows[0].repair_use.actual == 100
        assert len(w.fleet.sessions["Pilot A"].read_delays) >= 2
        w.profiles["Pilot A"].fits.append(Fit("Beta", ship_dps=100))
        w.set_fit(0)
        assert w.board.rows[0].efficiency is None and w.board.rows[0].apply is None
        assert w.board.rows[0].rep_out == 0 and w.board.rows[0].last_ew
        w.load_history([path / "one.txt"])
        spin_until(lambda: w.replay is not None)
        assert w.board.rows[0].rep_out is None and not w.board.rows[0].alert
        assert w.board.rows[0].repair_use.actual == 100
        w.leave()
    finally:
        w.close()
    assert not w.watcher.isRunning()
    assert Settings.read(w.config_path).pilots["Pilot A"].fit.name == "Beta"


def test_merge_damage_name_without_hull():
    r = demo_replay()
    key = list(r.tracks)[2]
    s = snapshot(key, r.at(key), r.demo[key], r.now, 10, live=False)
    panel = details.damage(s, r.demo[key], 0)
    same = [row for row in panel.rows if row[0].startswith("Red Shift")]
    assert len(same) == 1 and same[0][4] == "1" and same[0][5] != "100.0%"


def test_scroll_header_and_keyboard(window, app):
    w = window
    w.leave()
    for i in range(10):
        w.cfg.remember(f"Role {i}").pinned = True
    w.resize(930, 620)
    w.refresh()
    app.processEvents()
    w.choose("Role 9")
    app.processEvents()
    assert w.scroller.verticalScrollBar().value() > 0
    assert w.board.heading.mapTo(w.scroller.viewport(), QPoint(0, 0)).y() == 0
    assert w.board.index(w.board.heading.y() + 6) == -1
    w.choose("Role 0")
    assert w.scroller.verticalScrollBar().value() == 0
    w.activateWindow()
    w.setFocus()
    app.processEvents()
    QTest.keyClick(w, Qt.Key.Key_M, Qt.KeyboardModifier.ControlModifier)
    assert w.cfg.compact
    QTest.keyClick(w, Qt.Key.Key_3, Qt.KeyboardModifier.ControlModifier)
    assert w.cfg.window == 30


def test_folded_local_metrics_geometry_and_replay(window, app):
    w = window
    initial = w.geometry()
    w.bar.fold.click()
    app.processEvents()
    assert w.fold.horizontal and w.height() <= 55 and not w.inspector.isVisible()
    assert w.fold.column == 8 and w.fold.strip.entries[0].value == "339.0"
    assert w.fold_play.isVisible() and not w.playback.isVisible()
    w.fold_play.click()
    assert w.replay.playing
    w.fold_play.click()
    assert not w.replay.playing
    for action in w.fold.metrics.actions():
        action.trigger()
        assert w.cfg.local_layout.metric == action.data()
        assert not w.fold.strip.grab().isNull()
    w.fold.select_metric("types")
    assert w.fold.strip.entries[0].types == w.board.rows[0].damage_types
    w.fold.pin.click()
    assert w.cfg.top and w.fold.pin.isChecked() and w.bar.pin.isChecked()
    w.fold.direction.click()
    w.columns.incoming.trigger()
    app.processEvents()
    assert w.fold.vertical and w.scroller.isVisible()
    assert w.width() <= 320 and w.width() >= w.minimumSizeHint().width()
    assert w.board.columns == [0, 8]
    w.fold.direction.click()
    assert w.fold.column == 8 and w.height() <= 55
    w.fold.expand.click()
    app.processEvents()
    assert w.geometry() == initial and w.inspector.isVisible() and w.playback.isVisible()
    w.set_compact(True)
    w.bar.fold.click()
    w.fold.expand.click()
    assert w.cfg.compact and not w.inspector.isVisible()
    w.bar.fold.click()
    w.show_review()
    assert not w.fold.folded and w.reviewing and w.height() >= 610


def test_column_menu_drag_persists_while_folded(window, app):
    w = window
    w.bar.columns.click()
    assert w.columns.isVisible()
    w.columns.checks["types"].click()
    assert w.columns.isVisible() and TYPE_COL not in w.board.columns
    w.columns.close()
    board = w.board
    start = QPoint(board.spans()[8][0] + 10, 10)
    end = QPoint(board.spans()[1][0] + 10, 10)
    QTest.mousePress(board, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(board, end)
    QTest.mouseRelease(board, Qt.MouseButton.LeftButton, pos=end)
    assert board.columns[:3] == [0, 8, 1]
    w.refresh()
    initial = w.geometry()
    w.bar.fold.click()
    w.fold.select_metric("rep_in")
    w.close()
    saved = Settings.read(w.config_path)
    assert saved.geometry == list(initial.getRect())
    assert saved.local_layout.metric == "rep_in" and not saved.room_layout.hidden
    restored = MainWindow(w.config_path, initial_demo=True, watch=False)
    try:
        restored.show()
        app.processEvents()
        assert restored.board.columns == board.columns
        assert not restored.fold.folded and not restored.columns.checks["types"].isChecked()
        restored.columns.reset.trigger()
        assert restored.board.columns == list(range(11))
    finally:
        restored.close()


def test_corrupt_column_preferences_keep_a_usable_monitor(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"version": 1}), encoding="utf-8")
    assert Settings.read(path) == Settings()
    prefs = {"order": ["dps", [], "pilot", "dps", "obsolete"], "metric": {}, "hidden": ["pilot", "dps"]}
    other = {"hidden": Settings().room_layout.order, "order": "invalid"}
    path.write_text(json.dumps({"version": 1, "local_layout": prefs, "room_layout": other}), encoding="utf-8")
    cfg = Settings.read(path)
    assert cfg.local_layout.order[:2] == ["pilot", "dps"] and len(cfg.local_layout.order) == 11
    assert cfg.local_layout.metric == "incoming" and cfg.local_layout.hidden == ["dps"]
    assert [k for k in cfg.room_layout.order if k not in cfg.room_layout.hidden] == ["pilot", "incoming"]


def test_preferences_reload_and_bad_file_preservation(tmp_path, app):
    path = tmp_path / "settings.json"
    path.write_bytes(b"bad config")
    w = MainWindow(path, watch=False, directory=tmp_path)
    try:
        assert w.config_path.name == "recovery.json"
        w.cfg.remember("Test Pilot").alias = "备用"
        w.set_width(30)
        w.show()
        app.processEvents()
    finally:
        w.close()
    assert path.read_bytes() == b"bad config"
    second = MainWindow(path, watch=False, directory=tmp_path)
    try:
        assert second.cfg.window == 30
        assert second.cfg.pilot("Test Pilot").alias == "备用"
    finally:
        second.close()
