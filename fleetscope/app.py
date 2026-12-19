"""Desktop entry point. No account, background service, hotkey hooks or network."""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import VERSION
from .style import configure
from .window import MainWindow


def default_config() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    return base / "FleetScope"


def arguments(argv=None):
    p = argparse.ArgumentParser(description="FleetScope | 多角色 Gamelogs 战斗监控")
    p.add_argument("--logs", type=Path, help="Gamelogs 目录")
    p.add_argument("--config-dir", type=Path, help="单独指定设置目录")
    p.add_argument("--review-only", action="store_true", help="直接进入战斗复盘，全程不启动实时监听")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="以三角色演示启动")
    mode.add_argument("--replay", nargs="+", type=Path, help="选择一个或多个日志文件回放")
    mode.add_argument("--self-test", action="store_true", help="使用临时模拟日志运行窗口自检后退出")
    mode.add_argument("--review-self-test", action="store_true", help="仅运行离线复盘自检")
    mode.add_argument("--rufa-self-test", action="store_true", help="使用本机 Rufa 与隔离配装验证同步后退出")
    p.add_argument("--version", action="version", version=VERSION)
    return p.parse_args(argv)


def main(argv=None):
    args = arguments(argv)
    offline = args.review_only
    if (
        args.self_test or args.review_self_test or args.rufa_self_test
    ) and "QT_QPA_PLATFORM" not in os.environ:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(["FleetScope"])
    app.setApplicationName("FleetScope")
    app.setApplicationVersion(VERSION)
    app.setOrganizationName("FleetScope")
    configure(app)
    if args.rufa_self_test:
        from .rufa_test import run

        return run(app, args.config_dir)
    if args.review_self_test or (args.self_test and offline):
        from .review_test import run

        return run(app, args.config_dir, offline_entry=offline)
    if args.self_test:
        from .selftest import run

        return run(app, args.config_dir)
    home = args.config_dir or default_config()
    try:
        home.mkdir(parents=True, exist_ok=True)
    except OSError:
        QMessageBox.warning(None, "FleetScope", "无法创建本机配置目录。请检查可写空间和目录权限。")
        return 2
    lock = QLockFile(str(home / "monitor.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(
            None,
            "FleetScope",
            "同一配置的窗口已经打开，或配置目录不可写。已打开的窗口可按 Ctrl+B 进入战斗复盘。",
        )
        return 2

    def record_failure(typ, exc, tb):
        # No raw log text, character names, exception messages or paths on disk.
        frames = [
            f"{Path(frame.filename).name} {frame.name} {frame.lineno}" for frame in traceback.extract_tb(tb)
        ]
        try:
            (home / "last-error.txt").write_text(
                "\n".join([time.strftime("%Y-%m-%d %H:%M:%S"), typ.__name__, *frames]), encoding="utf-8"
            )
        except OSError:
            pass
        if sys.stderr:
            sys.__excepthook__(typ, exc, tb)
        if window is not None:
            window.config_error = "程序出现异常，请检查本机配置目录中的 last-error.txt 并重新打开窗口。"

    window = None
    sys.excepthook = record_failure
    try:
        window = MainWindow(
            home / "settings.json", directory=args.logs, initial_demo=args.demo, review_only=offline
        )
        window.show()
        if args.replay:
            QTimer.singleShot(0, lambda: window.load_history(args.replay, review=offline))
        return app.exec()
    except Exception:
        record_failure(*sys.exc_info())
        QMessageBox.critical(None, "FleetScope", "启动失败。请查看本机配置目录下的 last-error.txt。")
        return 1
    finally:
        if window and not window.stopped:
            window.close()
        lock.unlock()
