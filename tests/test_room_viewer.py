"""Room playback is independent of the local clock and of monitor preferences."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fleetscope.room_dialog import RoomTable
from fleetscope.room_metrics import sample_rows
from fleetscope.room_recording import RoomRecorder, RoomRecording
from fleetscope.room_viewer import RoomViewer
from fleetscope.style import configure, rate


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    return app


class Recording:
    path = Path("测试.fsroom")
    has_logs = False
    log_gaps = 0
    started = 1_700_000_000
    recovered = True
    duration_ms = 3_605_800

    def __init__(self):
        self.first = [
            dict(id="1", name="指挥", route="本机", age=0, rows=[]),
            dict(id="2", name="队员", route="中继 172 ms", age=0, rows=sample_rows("a", self.started - 3600)),
            dict(id="3", name="后勤", route="离线", age=0, rows=[]),
        ]
        self.first[1]["rows"][0]["age"] = 4

    def frame_at(self, ms):
        if ms < 1000:
            return self.first
        if ms < 2000:
            return self.first[:1]
        if ms < 3000:
            raise ValueError("corrupted frame")
        return []


@pytest.fixture
def viewer(app):
    dialog = RoomViewer(None, Recording())
    dialog.show()
    app.processEvents()
    yield dialog
    dialog.close()
    app.processEvents()


def test_replay_table_age_roster_windows_and_layout(viewer):
    d = viewer
    assert not d.timer.isActive()
    assert not d.review.isEnabled() and "无原文" in d.review.text()
    assert d.table.rowCount() == 2
    assert "房主" in d.people.text() and "本机" in d.people.text() and "旁观" in d.people.text()
    assert "离线" in d.people.text() and "后勤" in d.people.text()
    assert "恢复" in d.recovery.text() and "中继 172 ms" in d.people.toolTip()
    for width in (5, 30, 10):
        d.periods.button(width).click()
        row = d.recording.first[1]["rows"][0]
        assert d.table.item(1, 4).text() == rate(row["windows"][str(width)]["incoming"])
        assert "延迟" in d.table.item(0, 2).text() and "4 秒" in d.table.item(0, 2).text()
    d.columns.only_incoming()
    assert "延迟" in d.table.item(0, 1).text()
    d.columns.restore()
    d.table.cellDoubleClicked.emit(0, 0)
    assert "延迟" in d.table.item(0, 2).text()
    assert "1 / 1" in d.table.item(1, 1).text()


def test_seek_pause_errors_and_recovery(viewer, app):
    d = viewer
    d.resize(660, 380)
    app.processEvents()
    assert d.width() == 660 and d.height() == 380 and d.track.isVisible()
    d.play.click()
    assert d.timer.isActive()
    d.track.setValue(1000)
    assert not d.timer.isActive() and d.table.rowCount() == 0 and "没有成员共享" in d.empty.text()
    d.track.setValue(2000)
    assert d.empty.isVisible() and "无法读取" in d.empty.text() and not d.people.text()
    d.track.setValue(3100)
    assert d.empty.isVisible() and "没有房间数据" in d.empty.text()
    d.track.setValue(0)
    assert d.table.isVisible() and d.table.rowCount() == 2 and not d.empty.isVisible()
    QTest.mouseClick(d.track, Qt.MouseButton.LeftButton, pos=QPoint(d.track.width() // 2, 7))
    assert abs(d.track.value() - d.recording.duration_ms // 2) < 20_000


def test_shortcuts_speed_end_restart_and_close(viewer, app):
    d = viewer
    key = Qt.Key
    QTest.keyClick(d, key.Key_Right)
    assert d.track.value() == 1000
    QTest.keyClick(d, key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
    assert d.track.value() == 31_000
    QTest.keyClick(d, key.Key_End)
    assert d.track.value() == d.recording.duration_ms and "1:00:05" in d.position.text()
    d.track.setValue(d.recording.duration_ms - 5000)
    d.speed.setCurrentText("60×")
    QTest.keyClick(d, key.Key_Space)
    assert d.timer.isActive()
    QTest.qWait(180)
    assert not d.timer.isActive() and d.track.value() == d.recording.duration_ms
    d.play.click()
    assert d.timer.isActive() and d.track.value() == 0
    d.close()
    app.processEvents()
    assert not d.timer.isActive()


def test_single_frame_recovery_does_not_start_timer(app):
    recording = Recording()
    recording.duration_ms = 0
    dialog = RoomViewer(None, recording)
    dialog.play.click()
    assert not dialog.timer.isActive() and dialog.table.rowCount() == 2
    dialog.close()


def test_recorded_room_matches_live_table_after_reconnect_and_rewind(app, tmp_path, monkeypatch):
    now = 0
    monkeypatch.setattr(RoomRecorder, "elapsed_ms", property(lambda self: now))
    live = RoomTable()
    members = Recording().first
    guest = members[1]
    del guest["rows"][0]["age"]
    guest["age"] = 4
    members[0]["rows"] = sample_rows("host", Recording.started)

    def cells(table):
        return [
            [table.item(i, j).text() for j in range(table.columnCount())] for i in range(table.rowCount())
        ]

    with RoomRecorder(tmp_path) as writer:
        live.display(members, 10)
        first = cells(live)
        writer.append(members, live.row_ages)
        now = 500
        writer.append([], {})
        now = 1000
        guest["age"] = 0
        guest["rows"] = sample_rows("a", Recording.started - 3599)
        live.display(members, 10)
        last = cells(live)
        writer.append(members, live.row_ages)
        now = 1500
    live.close()

    with RoomRecording(writer.path) as recording:
        dialog = RoomViewer(None, recording)
        assert cells(dialog.table) == first
        dialog.track.setValue(500)
        assert not cells(dialog.table) and "没有房间数据" in dialog.empty.text()
        dialog.track.setValue(1000)
        assert cells(dialog.table) == last and first != last
        dialog.track.setValue(0)
        assert cells(dialog.table) == first
        dialog.close()
