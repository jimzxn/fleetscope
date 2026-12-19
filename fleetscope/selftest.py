"""Offline executable smoke test. Never accesses a real game folder or normal preferences."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer

from . import VERSION
from .events import TIME_FMT, utc
from .profiles import save_json
from .window import MainWindow


def run(app, destination: Path | None) -> int:
    started = time.perf_counter()
    if destination:
        destination.mkdir(parents=True, exist_ok=True)
    data = {"version": VERSION, "ok": False, "qt_platform": app.platformName()}
    with tempfile.TemporaryDirectory(prefix="fleetscope-check-", dir=destination) as temp:
        root = Path(temp)
        logs = root / "Gamelogs"
        logs.mkdir()
        target = root / "settings.json"
        w = MainWindow(target, directory=logs)
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.resize(1160, 748)
        w.show()
        mode = 0
        timer = QTimer()

        def done(error=""):
            timer.stop()
            if error:
                data["error"] = error
            data["ok"] = not error
            data["elapsed_ms"] = round((time.perf_counter() - started) * 1000)
            w.close()
            app.quit()

        def fail(typ, exc, tb):
            if sys.stderr:
                sys.__excepthook__(typ, exc, tb)
            done(typ.__name__)

        sys.excepthook = fail

        def tick():
            nonlocal mode
            if time.perf_counter() - started > 12:
                done("Timeout at stage " + str(mode))
                return
            if mode == 0 and w.fleet.last_batch.sampled:
                now = int(time.time())
                for j in range(3):
                    head = f"Listener: Pilot {j}\nSession Started: {utc(now - 40, TIME_FMT)}\n"
                    line = f"[ {utc(now, TIME_FMT)} ] (combat) {150 + j} remote armor repaired to Test - Armor II\n"
                    (logs / f"{j}.txt").write_bytes((head + line + line).encode())
                mode = 1
            elif mode == 1 and len(w.board.rows) == 3:
                expected = {f"Pilot {i}": (150 + i) / 5 for i in range(3)}
                if any(row.rep_out != expected[row.pilot] for row in w.board.rows):
                    done("live totals")
                    return
                data["live_pilots"] = 3
                w.start_demo()
                mode = 2
            elif mode == 2:
                first = w.board.rows[0]
                if (
                    round(first.efficiency or 0, 1) != 33.3
                    or first.rep_out != 80.1
                    or first.rep_in != 73.4
                    or first.alert
                ):
                    done("demo totals")
                    return
                data["demo"] = [first.rep_out, round(first.efficiency, 1), first.rep_in]
                if destination and not w.grab().save(str(destination / "demo.png")):
                    done("demo preview")
                    return
                for i in range(5):
                    w.inspector.select_tab(i)
                    if w.grab().isNull():
                        done("render")
                        return
                w.set_compact(True)
                mode = 3
            elif mode == 3:
                if w.inspector.isVisible() or w.grab().isNull():
                    done("compact")
                    return
                if destination and not w.grab().save(str(destination / "compact.png")):
                    done("compact preview")
                    return
                w.set_compact(False)
                w.leave()
                if len(w.board.rows) != 3 or w.replay:
                    done("live return")
                    return
                data["paint_count"] = w.board.paints
                done()

        timer.timeout.connect(tick)
        timer.start(50)
        app.exec()
        if destination:
            save_json(destination / "self-test.json", data)
        if sys.stdout:
            print(data)
        return 0 if data["ok"] else 1
