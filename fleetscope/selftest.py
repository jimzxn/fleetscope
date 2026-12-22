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
                    if j == 1:
                        head = f"收听者: Pilot {j}\n进程开始: {utc(now - 40, TIME_FMT)}\n"
                        repair = f"{150 + j}远程装甲维修量至Test - 远程装甲维修器 II"
                        shot = f'{100 + j} 来自 Other - <localized hint="Warrior II">武士 II* - 命中'
                    else:
                        head = f"Listener: Pilot {j}\nSession Started: {utc(now - 40, TIME_FMT)}\n"
                        repair = f"{150 + j} remote armor repaired to Test - Armor II"
                        shot = f"{100 + j} from Other - Warrior II - Hits"
                    line = f"[ {utc(now, TIME_FMT)} ] (combat) {repair}\n"
                    previous = line.replace(utc(now, TIME_FMT), utc(now - 6, TIME_FMT))
                    hit = f"[ {utc(now, TIME_FMT)} ] (combat) {shot}\n"
                    (logs / f"{j}.txt").write_bytes((head + previous + previous + line + hit).encode())
                mode = 1
            elif mode == 1 and len(w.board.rows) == 3:
                expected = {f"Pilot {i}": (150 + i) * 2 / 6 for i in range(3)}
                if any(row.rep_out != expected[row.pilot] for row in w.board.rows):
                    done("live totals")
                    return
                data["live_pilots"] = 3
                data["mixed_client_languages"] = True
                if w.board.total_types != {"爆炸": 303}:
                    done("live incoming types")
                    return
                data["live_incoming_hp"] = w.board.total_types.total()
                w.start_demo()
                mode = 2
            elif mode == 2:
                first = w.board.rows[0]
                if (
                    round(first.efficiency or 0, 1) != 33.3
                    or first.rep_out != 801 / 4
                    or first.rep_in != 600 / 21
                    or first.neut_in != 31
                    or first.alert
                ):
                    done("demo totals")
                    return
                data["demo"] = [first.rep_out, round(first.efficiency, 1), first.rep_in]
                if destination and not w.grab().save(str(destination / "demo.png")):
                    done("demo preview")
                    return
                w.show_damage_types(first.pilot)
                chart = w.inspector.type_chart
                if not chart.isVisible() or chart.amounts.total() != 3390 or chart.amounts["爆炸"] != 992:
                    done("demo incoming types")
                    return
                if (
                    chart.estimated != {"电磁": 576, "热能": 655.2, "动能": 406.8}
                    or chart.amounts["热能"] != 1019.2
                ):
                    done("demo incoming ratio")
                    return
                data["estimated_hp"] = dict(chart.estimated)
                if destination and not w.grab().save(str(destination / "incoming-types.png")):
                    done("types preview")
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
                w.columns.only_incoming()
                w.bar.fold.click()
                mode = 4
            elif mode == 4:
                entries = w.fold.strip.entries
                if w.height() > 55 or len(entries) != 3 or entries[0].value != "339.0":
                    done("folded incoming DPS")
                    return
                data["strip_dps"] = [e.value for e in entries]
                if destination and not w.grab().save(str(destination / "strip.png")):
                    done("strip preview")
                    return
                w.fold.direction.click()
                mode = 5
            elif mode == 5:
                if w.board.columns != [0, 8] or w.width() > 350 or not w.scroller.isVisible():
                    done("incoming columns")
                    return
                if destination and not w.grab().save(str(destination / "vertical.png")):
                    done("vertical preview")
                    return
                w.fold.expand.click()
                w.columns.restore()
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
