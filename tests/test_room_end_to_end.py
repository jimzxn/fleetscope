"""From two isolated Gamelogs through a real QUIC room to an observer's offline player."""

import os
import time

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from fleetscope import room_dialog
from fleetscope.events import TIME_FMT, utc
from fleetscope.room import RoomClient
from fleetscope.room_recording import RoomRecording
from fleetscope.room_viewer import RoomViewer
from fleetscope.style import configure
from fleetscope.window import MainWindow


def test_live_files_three_peers_observer_records_withdrawal_and_reopens_offline(tmp_path, monkeypatch):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    configure(app)
    monkeypatch.setattr(room_dialog, "RoomClient", lambda *args, **kw: RoomClient(*args, local=True, **kw))
    windows, clients = [], []

    def wait(condition):
        deadline = time.monotonic() + 12
        while not condition():
            assert time.monotonic() < deadline, [c.state()["status"] for c in clients]
            app.processEvents()
            time.sleep(0.015)

    def start(name, host=None):
        home = tmp_path / name
        logs = home / "Gamelogs"
        logs.mkdir(parents=True)
        main = MainWindow(home / "settings.json", directory=logs)
        windows.append(main)
        main.open_room()
        dialog = main.room_dialog
        dialog.name.setText(name)
        dialog.auto_record.setChecked(name == "观察员")
        if host is None:
            dialog.host.click()
        else:
            wait(lambda: host.client.state()["invite"])
            dialog.invitation.setText(host.client.state()["invite"])
            dialog.join.click()
            wait(lambda: host.client.state()["pending"])
            host.client.command("approve", host.client.state()["pending"][0]["id"])
        clients.append(dialog.client)
        wait(lambda: dialog.state.get("ready"))
        return dialog

    def publish(dialog, name, damage):
        now = int(time.time())
        body = (
            f"Listener: {name}\nSession Started: {utc(now - 30, TIME_FMT)}\n"
            f"[ {utc(now, TIME_FMT)} ] (combat) {damage} from Private Target - Warrior II - Hits\n"
        )
        (dialog.main.directory / "pilot.txt").write_bytes(body.encode())
        wait(lambda: name in dialog.checks)
        assert not dialog.log_checks[name].isEnabled()
        dialog.checks[name].click()
        assert not dialog.log_checks[name].isChecked()

    def shoot(dialog, damage):
        stamp = utc(int(time.time()), TIME_FMT)
        raw = f"[ {stamp} ] (combat) {damage} to Private Target - Warrior II - Hits"
        with (dialog.main.directory / "pilot.txt").open("ab") as stream:
            stream.write(
                (f"[ {stamp} ] (chat) private\n{raw}\n{raw}\n[ {stamp} ] (notify) private\n").encode()
            )
        return raw

    try:
        host = start("指挥")
        guest = start("队员", host)
        host.renew.click()
        observer = start("观察员", host)
        assert observer.recorder and not host.recorder and not guest.recorder
        observer.collapse.click()
        publish(host, "Alpha", 150)
        publish(guest, "Bravo", 250)
        wait(lambda: observer.table.rowCount() == 3 and observer.table.item(2, 4).text() == "40.0")
        assert observer.fold.strip.entries[-1].value == "40.0"
        assert not observer.recorder.log_count
        host.log_checks["Alpha"].click()
        guest.log_checks["Bravo"].click()
        wait(lambda: set(observer.state.get("log_pilots", [])) == {"Alpha", "Bravo"})
        expected = {"Alpha": shoot(host, 123), "Bravo": shoot(guest, 234)}
        wait(lambda: observer.recorder.log_count == 4)
        guest.log_checks["Bravo"].click()
        wait(lambda: observer.state.get("log_pilots") == ["Alpha"])
        shoot(guest, 789)
        wait(lambda: any(e.amount == 789 for e in guest.main.fleet.sessions["Bravo"].events))
        guest.stop.click()
        wait(lambda: observer.table.rowCount() == 2 and observer.table.item(1, 4).text() == "15.0")
        host.leave.click()
        wait(lambda: not observer.client and not guest.client)
        wait(lambda: all(not c._thread.is_alive() for c in clients))
        assert not observer.main.cfg.pilots and observer.last_path
        with RoomRecording(observer.last_path) as log:
            assert not log.recovered
            combat = log.load_combat()
            assert not log.log_gaps
            assert len(combat.lines) == 4 and set(combat.replay.tracks) == set(expected)
            for name, raw in expected.items():
                assert [line for _, pilot, line in combat.lines if pilot == name] == [raw, raw]
                assert len(combat.replay.tracks[name][0].events) == 2
            assert list(tmp_path.rglob("*.fsroom")) == [observer.last_path]
            both = next(
                ms
                for ms in range(0, log.duration_ms, 100)
                if sum(len(m["rows"]) for m in log.frame_at(ms)) == 2
            )
            assert [len(m["rows"]) for m in log.frame_at(log.duration_ms)] == [1, 0, 0]
        offline = MainWindow(tmp_path / "offline.json", directory=tmp_path, review_only=True)
        windows.append(offline)
        observed = []

        def inspect():
            viewer = app.activeModalWidget()
            try:
                if isinstance(viewer, RoomViewer):
                    viewer.track.setValue(both)
                    observed.append((viewer.table.item(2, 1).text(), viewer.table.item(2, 4).text()))
            finally:
                if viewer:
                    viewer.close()

        QTimer.singleShot(50, inspect)
        offline.load_history([observer.last_path], review=True)
        assert observed == [("2 / 2 有效", "40.0")]
        assert offline.room_dialog is None and not offline.watcher and not offline.cfg.pilots
    finally:
        for main in reversed(windows):
            main.close()
        for client in clients:
            client.stop()
            client._thread.join(5)
        app.processEvents()
