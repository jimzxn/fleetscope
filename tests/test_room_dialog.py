"""Qt-only coverage. Real QUIC rooms run in test_room_integration.py."""

import os
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from fleetscope import room_dialog
from fleetscope.engine import Session
from fleetscope.events import Event, Header, Record
from fleetscope.profiles import Settings
from fleetscope.room_metrics import sample_rows
from fleetscope.room_recording import RoomRecording
from fleetscope.style import configure, rate
from fleetscope.window import MainWindow


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


def member(name, age=0, route="直连 22 ms"):
    return dict(id=name, name=name, age=age, route=route, rows=sample_rows(name, int(time.time())))


class StubRoom:
    def __init__(self, name, invite="", *, lan=False):
        self.lan = lan
        self.ticket = invite
        self.status = dict(
            active=False,
            ready=True,
            locked=False,
            me=name,
            invite="FS2-P.mock",
            status="已连接",
            conflict="",
            pending=[],
            members=[member(name, route="本机")],
        )
        self.commands = []
        self.published = []

    def start(self):
        self.status["active"] = True

    def stop(self):
        self.status["active"] = False
        self.published = []

    def state(self):
        return self.status

    def command(self, action, value=None):
        self.commands.append((action, value))

    def publish(self, rows):
        self.published = rows

    def drain_logs(self):
        return [], 0


@pytest.fixture
def dialog(app, tmp_path, monkeypatch):
    monkeypatch.setattr(room_dialog, "RoomClient", StubRoom)
    main = MainWindow(tmp_path / "settings.json", watch=False)
    main.show()
    main.bar.room.click()
    app.processEvents()
    room = main.room_dialog
    assert room.isVisible() and room.client is None and not room.timer.isActive()
    room.name.setText("房主")
    yield room
    main.close()
    app.processEvents()


def pilot(name):
    now = int(time.time())
    session = Session(Header(name, now - 120), Path("hidden-log"))
    session.append(Record(now, "combat", Event(now, "hit_out", 1234, peer="secret-target")))
    return session


@pytest.mark.parametrize("finished", [True, False])
def test_exit_drains_authorised_tail_and_marks_timeout(dialog, finished):
    dialog.host.click()
    client = dialog.client
    line = "[ 2026.12.19 17:14:13 ] (combat) 500 to Training Dummy - Laser - Hits"
    queue = [("peer", "Bravo", line)]

    def drain():
        result = queue.copy()
        queue.clear()
        return result, 0

    def wait_stopped(timeout):
        assert not client.state()["active"] and timeout <= 1
        queue.append(("peer", "Alpha", line))
        return finished

    client.status.update(log_supported=True, log_pilots=[])
    client.drain_logs = drain
    client.wait_stopped = wait_stopped
    dialog.record.click()
    dialog.shutdown()
    with RoomRecording(dialog.last_path) as recording:
        # Bravo was received before this recording started.
        assert [name for _, name, _ in recording.load_combat().lines] == ["Alpha"]
        assert recording.log_gaps == int(not finished)


def test_opt_in_new_pilots_sample_and_main_window_replay(dialog):
    d = dialog
    d.main.fleet.sessions["A"] = pilot("A")
    d.join.click()
    assert d.client is None and d.feedback.text()
    d.lan.setChecked(True)
    d.host.click()
    client = d.client
    assert client.lan and not client.published and not d.selected
    d.checks["A"].click()
    assert [row["pilot"] for row in client.published] == ["A"]
    assert "共享中" in d.main.bar.room.text()
    d.main.fleet.sessions["B"] = pilot("B")
    d.refresh()
    assert d.checks["A"].isChecked() and not d.checks["B"].isChecked()
    assert d.selected == {"A"} and "secret-target" not in str(client.published)
    d.sample.click()
    assert not d.selected and not d.pilots.isEnabled() and not d.checks["A"].isChecked()
    assert client.published[0]["pilot"].startswith("演示-") and "测试中" in d.main.bar.room.text()
    d.stop.click()
    assert not client.published and not d.sample.isChecked() and d.pilots.isEnabled()
    d.checks["B"].click()
    d.main.start_demo()
    assert not d.isVisible() and not client.state()["active"] and not d.timer.isActive()
    assert not d.main.bar.room.isVisible() and not d.selected and d.table.rowCount() == 0
    d.main.open_room()
    assert not d.isVisible()
    d.main.leave()
    d.main.open_room()
    d.host.click()
    assert not d.selected and not d.client.published and d.main.bar.room.isVisible()


def test_real_characters_exclude_connectivity_samples_from_totals(dialog):
    d = dialog
    d.host.click()
    guest = member("guest")
    guest["rows"][0].pop("sample")
    guest["rows"][0]["pilot"] = "Alpha"
    d.client.status["members"].append(guest)
    d.refresh()
    assert d.table.item(2, 1).text() == "1 / 2 有效"
    assert d.table.item(0, 2).text() == "模拟 · 不计入"
    assert d.table.item(2, 3).text() == d.table.item(1, 3).text()


def test_actions_and_guest_end(dialog, app):
    d = dialog
    d.host.click()
    client = d.client
    client.status["members"].append(member("后勤", route="中继 200 ms"))
    client.status["pending"] = [dict(id="abc", name="队友")]
    d.refresh()
    assert "中继" in d.routes["后勤"].text()
    buttons = {b.text(): b for b in d.people.findChildren(QPushButton)}
    for text in ("允许", "拒绝", "移除"):
        buttons[text].click()
    d.renew.click()
    d.lock.click()
    assert client.commands == [
        ("approve", "abc"),
        ("deny", "abc"),
        ("kick", "后勤"),
        ("invite", None),
        ("lock", True),
    ]
    if app.platformName() == "offscreen":
        d.copy.click()
        assert app.clipboard().text() == client.status["invite"]
    client.status["locked"] = True
    d.refresh()
    assert not d.copy.isEnabled() and not d.renew.isEnabled()
    d.leave.click()
    assert not client.state()["active"] and d.lobby.isVisible()
    d.invitation.setText("FS2-P.mock")
    d.join.click()
    assert d.client.ticket == "FS2-P.mock" and not d.invitation.text() and not d.copy.isVisible()
    d.client.status.update(active=False, status="房主已关闭房间")
    d.refresh()
    assert "已关闭" in d.feedback.text() and d.client is None and not d.timer.isActive()


@pytest.mark.parametrize("offset", [-3600, -30, -11, -4, 4, 11, 30, 3600])
def test_fresh_remote_snapshot_survives_wall_clock_skew(dialog, offset):
    d = dialog
    d.host.click()
    guest = member("队友", age=0.1)
    guest["rows"] = sample_rows("队友", int(time.time()) + offset)
    members = d.client.status["members"]
    members.append(guest)
    d.refresh()
    t = d.table
    assert "直连 22 ms" in d.routes["队友"].text()
    assert t.item(1, 3).text() == rate(guest["rows"][0]["windows"]["10"]["dps"])
    assert t.item(2, 1).text() == "2 / 2 有效"
    assert t.item(2, 3).text() == rate(sum(m["rows"][0]["windows"]["10"]["dps"] for m in members))
    if abs(offset) >= 30:
        assert "采样时间" in t.item(1, 2).toolTip()


@pytest.mark.parametrize("age", [3, 6, 9.99, 10, 15])
def test_recent_delayed_snapshot_stays_in_totals_until_offline(dialog, age):
    d = dialog
    d.host.click()
    members = d.client.status["members"]
    guest = member("队友", age=age)
    members.append(guest)
    d.refresh()
    expected = "延迟" if age < 10 else "离线"
    info = d.routes["队友"].text()
    assert "直连 22 ms" in info and expected in info and "1 角色" in info
    assert expected in d.table.item(1, 2).text()
    if age < 10:
        assert d.table.item(1, 3).text() == rate(guest["rows"][0]["windows"]["10"]["dps"])
        assert d.table.item(2, 1).text() == "2 / 2 有效"
        assert d.table.item(2, 3).text() == rate(sum(m["rows"][0]["windows"]["10"]["dps"] for m in members))
    else:
        assert d.table.item(1, 3).text() == "—"
        assert d.table.item(2, 1).text() == "1 / 2 有效"
        assert d.table.item(2, 3).text() == d.table.item(0, 3).text()


def test_same_sample_with_fresh_heartbeats_ages_and_recovers(dialog, monkeypatch):
    d = dialog
    clock = 1000.0
    monkeypatch.setattr(room_dialog, "monotonic", lambda: clock)
    d.host.click()
    members = d.client.status["members"]
    members[0]["rows"] = []
    guest = member("队友", age=0.1)
    members.append(guest)
    row = guest["rows"][0]
    row["windows"]["10"].update(cap=row["at"], alert=True)
    d.refresh()
    table = d.table
    assert "电容不足" in table.item(0, 2).text()
    alarm_color = table.item(0, 2).background().color()
    previous_dps = table.item(0, 3).text()
    assert previous_dps == rate(row["windows"]["10"]["dps"])

    clock += 3
    d.refresh()
    assert "延迟" in table.item(0, 2).text()
    assert table.item(0, 2).background().color() != alarm_color
    assert table.item(0, 3).text() == previous_dps
    assert table.item(1, 1).text() == "1 / 1 有效"
    assert table.item(1, 3).text() == previous_dps

    clock += 7
    d.refresh()
    assert "离线" in table.item(0, 2).text() and table.item(0, 3).text() == "—"
    assert table.item(1, 1).text() == "0 / 1 有效"

    guest["rows"] = sample_rows("队友", row["at"] + 1)
    d.refresh()
    assert "离线" not in table.item(0, 2).text() and "延迟" not in table.item(0, 2).text()
    assert table.item(0, 3).text() == rate(guest["rows"][0]["windows"]["10"]["dps"])
    assert table.item(1, 1).text() == "1 / 1 有效"


def test_disconnected_member_is_not_relabelled_as_delayed(dialog):
    d = dialog
    d.host.click()
    guest = member("队友", age=4, route="离线")
    d.client.status["members"].append(guest)
    d.refresh()
    assert "离线" in d.table.item(1, 2).text() and d.table.item(1, 3).text() == "—"
    assert d.table.item(2, 1).text() == "1 / 2 有效"
    guest["rows"] = []
    d.refresh()
    info = d.routes["队友"].text()
    assert "离线" in info and "延迟" not in info and "0 角色" in info


def test_late_duplicate_from_older_host_does_not_count_twice(dialog):
    d = dialog
    d.host.click()
    members = d.client.status["members"]
    guest = member("队友", age=4)
    guest["rows"][0]["pilot"] = members[0]["rows"][0]["pilot"]
    members.append(guest)
    d.refresh()
    assert "重复" in d.table.item(1, 2).text()
    assert d.table.item(2, 1).text() == "1 / 2 有效"
    assert d.table.item(2, 3).text() == d.table.item(0, 3).text()
    members[0]["rows"].clear()
    d.refresh()
    assert "延迟" in d.table.item(0, 2).text()
    assert d.table.item(1, 1).text() == "1 / 1 有效"


def test_live_and_recorded_duplicate_prefers_fresh_pilot_over_frozen_heartbeat(dialog, monkeypatch):
    d = dialog
    tick = 1000
    monkeypatch.setattr(room_dialog, "monotonic", lambda: tick)
    d.host.click()
    members = d.client.status["members"]
    members[0]["age"] = 0.1
    tick += 11
    guest = member("后勤", 0.2)
    guest["rows"][0]["pilot"] = members[0]["rows"][0]["pilot"]
    members.append(guest)
    d.refresh()
    assert "离线" in d.table.item(0, 2).text()
    assert "1 / 2" in d.table.item(2, 1).text()
    assert d.table.item(2, 3).text() == rate(guest["rows"][0]["windows"]["10"]["dps"])
    d.record.click()
    d.record.click()
    with RoomRecording(d.last_path) as recording:
        table = room_dialog.RoomTable()
        assert table.display(recording.frame_at(0), 10, playback=True) == (1, 2)
        assert "离线" in table.item(0, 2).text()
        table.close()
    first = members[0]["rows"][0]
    first.update(at=first["at"] + 1, reason="日志静默", windows={})
    d.refresh()
    assert "1 / 2" in d.table.item(2, 1).text()


def test_recording_opt_in_reconnect_withdraw_and_end(dialog, monkeypatch):
    d = dialog
    d.auto_record.click()
    d.close()
    d.main.open_room()
    assert not d.auto_record.isChecked()
    d.host.click()
    assert not d.recorder and not d.main.recording_dir.exists()
    d.leave.click()
    tick = 10.0
    monkeypatch.setattr(time, "monotonic", lambda: tick)
    d.auto_record.click()
    d.host.click()
    assert d.recorder and d.record.isChecked() and not d.auto_record.isChecked()
    state = d.client.status
    original = state["members"]
    guest = member("后勤", 0.1)
    original.append(guest)
    guest["rows"] = sample_rows("后勤", int(time.time()) - 3600)
    tick += 0.5
    d.collapse.click()
    d.refresh()
    assert d.quick_record.isVisible()
    d.stop_sharing()
    tick += 0.5
    state.update(ready=False, members=[])
    d.refresh()
    assert d.recorder and d.record.isEnabled()
    tick += 0.5
    guest["rows"] = []
    state.update(ready=True, members=original)
    d.refresh()
    tick += 0.5
    state.update(active=False, status="已解散")
    d.refresh()
    assert not d.recorder and d.last_file.isVisible() and not d.timer.isActive()
    with RoomRecording(d.last_path) as recording:
        assert not recording.recovered and recording.duration_ms == 2000
        assert len(recording.frame_at(450)) == 1
        assert recording.frame_at(500)[1]["rows"][0]["age"] == 0.1
        assert not recording.frame_at(1000)
        assert not recording.frame_at(1500)[1]["rows"]
        assert len(recording.frame_at(500)[1]["rows"]) == 1
    assert "后勤" not in d.main.cfg.pilots
    d.host.click()
    assert d.recorder is None


@pytest.mark.parametrize("end", ["close", "demo", "leave", "fold"])
def test_end_recording_on_every_exit(dialog, end):
    d = dialog
    d.host.click()
    d.record.click()
    recorder = d.recorder
    d.collapse.click()
    if end == "close":
        d.main.close()
    elif end == "demo":
        d.main.start_demo()
    elif end == "leave":
        d.leave.click()
    else:
        d.quick_record.click()
        assert d.client and d.timer.isActive() and d.fold.folded
    assert d.recorder is None and not d.record.isChecked()
    with RoomRecording(recorder.path) as recording:
        assert not recording.recovered and len(recording.frame_at(0)) == 1
    recorder.path.rename(recorder.path.with_suffix(".closed"))


def test_disk_problem_does_not_stop_the_room(dialog, monkeypatch):
    d = dialog
    d.host.click()
    d.record.click()
    recorder = d.recorder

    def fail(*_):
        raise OSError("disk full")

    monkeypatch.setattr(recorder, "append", fail)
    d.refresh()
    assert d.client and d.timer.isActive() and not d.recorder
    assert "录制已停止" in d.notice.text()
    with RoomRecording(recorder.path) as recording:
        assert recording.recovered and recording.frame_at(0)
    d.record.click()
    assert d.recorder and d.recorder.path != recorder.path


def test_room_table_periods_age_totals_compact_and_pinning(dialog, app):
    d = dialog
    d.host.click()
    others = [member("后勤"), member("离线用户", 11), member("延迟用户", 3), member("时钟异常")]
    others[-1]["rows"] = sample_rows("时钟异常", int(time.time()) - 30)
    members = d.client.status["members"]
    members.extend(others)
    d.resize(1190, 620)
    d.refresh()
    app.processEvents()
    t = d.table
    assert t.rowCount() == 6 and t.item(5, 1).text() == "4 / 5 有效"
    assert "离线" in t.item(2, 2).text() and "延迟" in t.item(3, 2).text()
    assert t.item(3, 3).text() == rate(members[3]["rows"][0]["windows"]["10"]["dps"])
    assert "承伤类型" in t.item(5, 5).toolTip() and not d.grab().isNull()
    for seconds in (5, 10, 30):
        d.periods.button(seconds).click()
        expected = sum(members[i]["rows"][0]["windows"][str(seconds)]["dps"] for i in (0, 1, 3, 4))
        assert t.item(5, 3).text() == rate(expected)
    assert d.main.cfg.window == 10 and "后勤" not in d.main.cfg.pilots
    t.cellDoubleClicked.emit(1, 1)
    assert t.item(0, 1).text().startswith("★")
    t.cellDoubleClicked.emit(0, 0)
    assert t.item(1, 2).text() == "小计" and t.item(5, 1).text() == "4 / 5 有效"
    d.compact.click()
    assert not d.setup.isVisible() and d.stop.isVisible()
    d.pin.click()
    assert d.isVisible() and d.client is not None
    d.reject()
    assert d.client is None and not d.timer.isActive()


def test_independent_strips_keep_room_live_and_allow_withdrawal(dialog, app):
    d, main = dialog, dialog.main
    main.fleet.sessions["本机"] = pilot("本机")
    main.refresh()
    d.host.click()
    d.checks["本机"].click()
    client = d.client
    guest = member("队友", age=4)
    client.status["members"].append(guest)
    client.status["pending"].append(dict(id="other", name="待审"))
    d.refresh()
    app.processEvents()
    original = d.geometry()
    local = main.geometry()
    d.collapse.click()
    app.processEvents()
    assert main.geometry() == local and not main.fold.folded
    assert d.fold.horizontal and d.height() <= 55 and not d.table.isVisible()
    assert d.fold.expand.text() == "1" and d.quick_stop.isVisible()
    assert d.fold.strip.entries[1].value == rate(guest["rows"][0]["windows"]["10"]["incoming"])
    assert d.fold.strip.entries[1].warning and d.fold.strip.entries[-1].total
    assert d.fold.strip.entries[1].name == guest["rows"][0]["pilot"]
    assert "延迟" in d.fold.strip.entries[1].tip
    assert client.published and d.selected == {"本机"}
    main.bar.fold.click()
    app.processEvents()
    assert main.fold.horizontal and d.fold.horizontal
    assert main.height() <= 55 and main.fold.strip.entries[0].name == "本机"
    d.fold.period.menu().actions()[0].trigger()
    assert d.periods.checkedId() == 5 and main.cfg.window == 10
    assert d.fold.strip.entries[1].value == rate(guest["rows"][0]["windows"]["5"]["incoming"])
    guest["age"] = 10
    d.refresh()
    assert d.fold.strip.entries[1].value == "离线"
    assert d.fold.strip.entries[-1].value == d.table.item(0, 4).text()
    d.quick_stop.click()
    assert not client.published and not d.selected and not d.quick_stop.isVisible()
    assert d.timer.isActive() and d.client is client
    d.fold.expand.click()
    app.processEvents()
    assert d.geometry() == original and main.fold.horizontal
    main.fold.expand.click()
    app.processEvents()
    assert main.geometry() == local and d.setup.isVisible()


def test_room_choices_narrow_table_restore_and_reconnect(dialog, app):
    d, main = dialog, dialog.main
    d.host.click()
    d.compact.click()
    app.processEvents()
    d.choose_columns.click()
    assert d.columns.isVisible()
    d.columns.checks["player"].click()
    assert d.columns.isVisible() and d.table.isColumnHidden(0)
    d.columns.close()
    d.columns.incoming.trigger()
    assert d.table.columns == [1, 4] and not d.columns.checks["incoming"].isEnabled()
    assert len(main.board.columns) == 11
    d.collapse.click()
    d.fold.direction.click()
    app.processEvents()
    assert d.fold.vertical and d.width() <= 320 and d.table.isVisible()
    assert not d.table.horizontalScrollBar().isVisible()
    d.table.horizontalHeader().moveSection(1, 0)
    d.refresh()
    assert d.table.columns == [4, 1]
    d.fold.direction.click()
    app.processEvents()
    assert d.height() == d.maximumHeight() == 50
    d.fold.select_metric("dps")
    d.fold.direction.click()
    d.columns.checks["types"].click()
    app.processEvents()
    d.columns.checks["types"].click()
    d.fold.direction.click()
    app.processEvents()
    assert d.height() == 50 and d.fold.column == 3
    for action in d.fold.metrics.actions():
        action.trigger()
        assert d.fold.strip.entries and not d.fold.strip.grab().isNull()
    d.fold.select_metric("types")
    assert d.fold.strip.entries[0].types
    d.fold.expand.click()
    assert d.compact.isChecked() and not d.setup.isVisible()
    d.collapse.click()
    d.client.status.update(active=False, status="断线")
    d.refresh()
    assert not d.fold.folded and not d.fold.strip.entries
    assert d.lobby.isVisible() and d.height() > 200
    main.save()
    cfg = Settings.read(main.config_path)
    assert cfg.room_layout.metric == "types"
    assert [k for k in cfg.room_layout.order if k not in cfg.room_layout.hidden] == ["incoming", "pilot"]
    assert not cfg.local_layout.hidden and not cfg.pilots
    d.host.click()
    assert d.table.columns == [4, 1] and not d.selected
    d.columns.reset.trigger()
    assert d.table.columns == list(range(12)) and d.columns.checks["incoming"].isEnabled()
