"""Measure flushed synthetic log records to the end of the corresponding Qt paint."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from fleetscope.board import Board
from fleetscope.events import TIME_FMT, utc
from fleetscope.profiles import Settings, save_json
from fleetscope.style import configure
from fleetscope.window import MainWindow


def run():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=100, help="bursts per pilot")
    ap.add_argument("--interval", type=float, default=0.153)
    ap.add_argument("--pilots", type=int, default=10)
    ap.add_argument("--background", type=int, default=1105)
    ap.add_argument("--compact", action="store_true")
    ap.add_argument(
        "--damage-types", action="store_true", help="Include mixed incoming damage and the type chart"
    )
    ap.add_argument(
        "--ewar", action="store_true", help="Stress the five-minute EWAR history, including third parties"
    )
    ap.add_argument("--result", type=Path, default=Path(".build/qa/benchmark.json"))
    ap.add_argument("--native", action="store_true")
    opt = ap.parse_args()
    if not opt.native:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(["FleetScope-Benchmark"])
    configure(app)
    stats = {
        "backend": app.platformName(),
        "compact": opt.compact,
        "pilots": opt.pilots,
        "bursts": opt.count,
        "interval_ms": opt.interval * 1000,
        "cold_files": opt.background,
    }
    temp = tempfile.TemporaryDirectory(prefix="fleet-bench-")
    base = Path(temp.name)
    folder = base / "Gamelogs"
    folder.mkdir()
    for i in range(opt.background):
        path = folder / f"20250101_000000_{1000000 + i}.txt"
        path.write_bytes(b"  Gamelog\n  Session Started: 2025.01.01 00:00:00\n")
        os.utime(path, (1700000000, 1700000000))
    settings = base / "settings.json"
    Settings(compact=opt.compact).save(settings)
    pilots = [f"Test {i:02d}" for i in range(opt.pilots)]
    cases = [
        "{n} to Hostile [ABC](Loki) - Heavy Beam Laser II - Hits",
        "{n} from Hostile [ABC](Loki) - Scourge Heavy Missile - Hits",
        "<color=0xffe57f7f><b>{n} GJ</b> energy neutralized Hunter - Neutralizer",
        "{n} remote armor repaired to Test - Armor II",
        "{n} remote shield boosted by Test - Shield II",
        "Warp disruption attempt from Observer to Other",
        "Warp scramble attempt from Hunter to you!",
        "{n} remote armor repaired to Test - Armor II",
    ]
    if opt.damage_types:
        cases.extend(
            [
                "{n} from One [ABC](Zealot) - Heavy Beam Laser II - Hits",
                "{n} from Two [ABC](Eagle) - 250mm Railgun II - Hits",
                "{n} from Three [ABC](Thorax) - 'Augmented' Hammerhead - Hits",
                "{n} from Four [ABC](Hurricane) - 425mm AutoCannon II - Hits",
            ]
        )
        stats["damage_types"] = True
    cases_count = len(cases)
    sent = {p: [] for p in pilots}
    seen = {p: [] for p in pilots}
    present = {}
    failure = []
    cancel = threading.Event()
    original_set = Board.set_rows
    original_paint = Board.paintEvent

    def observe_rows(self, rows, *args):
        original_set(self, rows, *args)
        present.clear()
        for j, row in enumerate(rows):
            if row.enabled:
                present[row.pilot] = (j, row.session.combat // cases_count)

    def observe_paint(self, event):
        original_paint(self, event)
        stamp = time.perf_counter()
        for key, (j, count) in present.items():
            center = self.head + j * self.row_height + self.row_height // 2
            if not event.rect().contains(self.width() // 2, center):
                continue
            if count > len(seen[key]):
                seen[key].extend([stamp] * (count - len(seen[key])))

    Board.set_rows = observe_rows
    Board.paintEvent = observe_paint
    w = MainWindow(settings, directory=folder)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    w.resize(930 if opt.compact else 1290, 1220)
    if opt.ewar:
        w.inspector.select_tab(1)
        w.inspector.seen.setChecked(True)
    elif opt.damage_types:
        w.inspector.show_damage_types()
    stats["ewar_history"] = opt.ewar
    w.show()
    proc = psutil.Process()
    began = None
    cpu0 = time.process_time()
    peak = 0
    poll_ms = []
    done = False

    def writer():
        streams = {}
        try:
            for i in range(opt.count):
                if cancel.is_set():
                    break
                start = time.perf_counter()
                t = int(time.time())
                for j, pilot in enumerate(pilots):
                    if i == 0:
                        streams[pilot] = (folder / f"new_{j}.txt").open("wb")
                        streams[pilot].write(
                            f"  Listener: {pilot}\n  Session Started: {utc(t - 75, TIME_FMT)}\n".encode()
                        )
                    record = f"[ {utc(t, TIME_FMT)} ] (combat) "
                    data = "".join(record + body.format(n=i + j + 1) + "\r\n" for body in cases).encode()
                    if i % 9 == 8:
                        streams[pilot].write(data[:-10])
                        streams[pilot].flush()
                        streams[pilot].write(data[-10:])
                    else:
                        streams[pilot].write(data)
                    streams[pilot].flush()
                    sent[pilot].append(time.perf_counter())
                cancel.wait(max(0.002, opt.interval - (time.perf_counter() - start)))
        except Exception as e:
            failure.append(type(e).__name__)
        finally:
            for f in streams.values():
                f.close()

    worker = threading.Thread(target=writer, daemon=True)
    timer = QTimer()
    launch = time.perf_counter()
    last = 0

    def check():
        nonlocal began, peak, done, last
        now = time.perf_counter()
        peak = max(peak, proc.memory_info().rss)
        batch = w.fleet.last_batch
        if batch.sampled != last:
            poll_ms.append(batch.elapsed * 1000)
            last = batch.sampled
        if not began and batch.sampled:
            began = now
            worker.start()
        if all(len(samples) >= opt.count for samples in seen.values()):
            done = True
        if done or failure or now - launch > opt.count * opt.interval + 10:
            timer.stop()
            cancel.set()
            w.close()
            app.quit()

    def hook(typ, exc, tb):
        sys.__excepthook__(typ, exc, tb)
        failure.append(typ.__name__)

    sys.excepthook = hook
    timer.timeout.connect(check)
    timer.start(20)
    app.exec()
    if worker.is_alive():
        worker.join(timeout=2)
    elapsed = time.perf_counter() - launch
    delays = [(b - a) * 1000 for p in pilots for a, b in zip(sent[p], seen[p], strict=False)]

    def metrics(series):
        if not series:
            return {}
        v = sorted(series)
        return {
            k: round(v[math.ceil(len(v) * q) - 1], 2)
            for k, q in {"p50": 0.5, "p95": 0.95, "p99": 0.99, "max": 1.0}.items()
        }

    counts = [s.combat for s in w.fleet.sessions.values()]
    total = opt.pilots * opt.count * cases_count
    stats.update(
        {
            "expected_lines": total,
            "received_lines": sum(counts),
            "paint_samples": len(delays),
            "ms_write_to_paint": metrics(delays),
            "poll_cpu_and_io_ms": metrics(poll_ms),
            "peak_working_set_MiB": round(peak / 1048576, 1),
            "elapsed_s": round(elapsed, 2),
            "process_core_percent": round(100 * (time.process_time() - cpu0) / elapsed, 2),
            "failures": failure,
            "paints": w.board.paints,
            "samples_by_pilot": [len(seen[k]) for k in pilots],
        }
    )
    stats["passed"] = bool(
        done
        and not failure
        and len(delays) == opt.pilots * opt.count
        and all(n == opt.count * cases_count for n in counts)
        and sum(counts) == total
        and min(delays) >= 0
        and metrics(delays)["p95"] < 1000
    )
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    save_json(opt.result, stats)
    temp.cleanup()
    return 0 if stats["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(run())
