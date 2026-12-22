"""Exercise the normal launch path with temporary settings and no game logs."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QLockFile
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from fleetscope.activation import ActivationServer, activate_window
from fleetscope.window import MainWindow


@pytest.fixture(scope="module")
def app():
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture
def owner(tmp_path, app):
    home = tmp_path / "shared config"
    home.mkdir()
    lock = QLockFile(str(home / "monitor.lock"))
    assert lock.tryLock(0)
    window = MainWindow(home / "settings.json", directory=tmp_path, watch=False)
    window.show()
    app.processEvents()
    try:
        yield window
    finally:
        window.close()
        app.processEvents()
        lock.unlock()


def launch_again(window, *args):
    home = window.config_path.parent
    return subprocess.run(
        [sys.executable, "-m", "fleetscope", "--config-dir", home, "--logs", home, *args],
        cwd=Path(__file__).resolve().parents[1],
        timeout=8,
        check=False,
    ).returncode


@pytest.mark.parametrize("offline", [False, True])
def test_duplicate_exits_and_restores_owner_without_changing_mode(owner, app, offline):
    server = ActivationServer()
    assert server.start(), server.errorString()
    try:
        if not offline:
            server.attach(owner)
        owner.showMaximized()
        owner.showMinimized()
        app.processEvents()
        assert owner.isMinimized()
        args = ["--review-only", "--replay", "ignored.txt"] if offline else []
        assert launch_again(owner, *args) == 0
        if offline:
            # The second launch arrived before the first finished constructing its window.
            app.processEvents()
            server.attach(owner)
        for _ in range(100):
            if not owner.isMinimized():
                break
            QTest.qWait(10)
        assert owner.isVisible() and not owner.isMinimized() and owner.isMaximized()
        assert not owner.reviewing and owner.replay is None and not owner.busy
        assert not owner.config_path.exists()
        assert (owner.config_path.parent / "monitor.lock").exists()
    finally:
        server.close()


def test_locked_older_version_without_listener_does_not_leave_a_dialog(owner):
    assert launch_again(owner) == 2
    assert owner.isVisible()


def test_activation_respects_modal_dialog(owner, app, monkeypatch):
    modal = QDialog(owner)
    modal.setModal(True)
    modal.show()
    app.processEvents()
    calls = []
    monkeypatch.setattr(modal, "activateWindow", lambda: calls.append("dialog"))
    monkeypatch.setattr(owner, "activateWindow", lambda: calls.append("main"))
    try:
        activate_window(owner)
        assert calls == ["dialog"]
    finally:
        modal.close()
