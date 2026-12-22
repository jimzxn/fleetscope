"""A local connection asks the owner of monitor.lock to raise its window."""

from __future__ import annotations

import os
import time

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QWidget


def _address(pid: int) -> str:
    # The lock selects the owner even if the config directory has several aliases.
    return f"FleetScope-activate-{pid}"


def request_activation(lock: QLockFile) -> bool:
    """Exit promptly even if the lock belongs to an old version or a closing process."""
    deadline = time.monotonic() + 0.6
    while True:
        pid, _, _ = lock.getLockInfo()
        if 0 < pid < 0xFFFFFFFF:
            if os.name == "nt":
                import ctypes

                # A launch from Explorer can pass its foreground permission to the owner.
                ctypes.windll.user32.AllowSetForegroundWindow(pid)
            client = QLocalSocket()
            client.connectToServer(_address(pid))
            if client.waitForConnected(100):
                client.disconnectFromServer()
                return True
        # A simultaneous launch can see the lock before the listener is ready.
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.04)


def activate_window(window: QWidget):
    if window.isMinimized():
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)
    window.show()
    target = QApplication.activeModalWidget() or window
    target.raise_()
    target.activateWindow()


class ActivationServer(QLocalServer):
    """Only a wake-up signal. No filenames, commands or application data are read."""

    def start(self) -> bool:
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        return self.listen(_address(os.getpid()))

    def attach(self, window):
        self.setParent(window)
        self.newConnection.connect(self._wake)
        if self.hasPendingConnections():
            self._wake()

    def _wake(self):
        while self.hasPendingConnections():
            client = self.nextPendingConnection()
            client.close()
            client.deleteLater()
        window = self.parent()
        if not window.stopped:
            activate_window(window)
