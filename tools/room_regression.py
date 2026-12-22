"""Exercise local room logging with the three anonymized combat traces in the repository."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from fleetscope import VERSION
from fleetscope.battles import battles_for
from fleetscope.engine import LiveFleet
from fleetscope.events import timestamp
from fleetscope.profiles import WINDOWS
from fleetscope.replay import Replay, read_session
from fleetscope.room_dialog import RoomTable
from fleetscope.room_lines import validate_line
from fleetscope.room_metrics import build_rows
from fleetscope.room_recording import RoomRecorder, RoomRecording
from fleetscope.room_viewer import RoomViewer
from fleetscope.style import configure
from fleetscope.trends import Series

SAMPLE = Path(__file__).resolve().parents[1] / "docs/验证数据/三开回放-1.4.0"
START = timestamp("2026.12.19 17:13:23")


def cells(table):
    return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


def verify(output: Path):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance() or QApplication([])
    configure(app)
    table = RoomTable()
    fleets = []
    original = []
    stream = {}
    for name in ("承伤角色", "火力角色", "后勤角色"):
        fleet = LiveFleet()
        path = SAMPLE / f"{name}.txt"
        fleet.sessions[name] = read_session(path)
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith("[ "):
                at = validate_line(line).at
                original.append((at, name, line))
                stream.setdefault(at, []).append((str(len(fleets)), name, line))
        fleets.append(fleet)
    local = Replay([s for f in fleets for s in f.sessions.values()])
    reference = {}
    # Render all three windows at exactly the same simulated receipt time.
    with (
        patch("fleetscope.room_recording.time", wraps=time) as clock,
        patch("fleetscope.room_dialog.monotonic", clock.monotonic),
    ):
        clock.time.return_value = START
        clock.monotonic.return_value = 0
        with RoomRecorder(output) as writer:
            for second in range(181):
                clock.monotonic.return_value = second
                members = []
                for i, fleet in enumerate(fleets):
                    rows = build_rows(fleet, set(fleet.sessions), START + second, {})
                    members.append(
                        dict(
                            id=str(i),
                            name=("前排", "火力", "后勤")[i],
                            route=("本机", "直连 172 ms", "中继 236 ms")[i],
                            age=i / 10,
                            rows=rows,
                        )
                    )
                members.append(dict(id="3", name="观察员", route="直连 58 ms", age=0.1, rows=[]))
                for width in WINDOWS:
                    table.display(members, width)
                    reference[second, width] = cells(table)
                writer.append(members, table.row_ages)
                writer.append_logs(stream.get(START + second, []))
    table.close()
    with RoomRecording(writer.path) as recording:
        assert recording.duration_ms == 180_000 and not recording.recovered
        combat = recording.load_combat()
        assert not recording.log_gaps and combat.lines == sorted(original, key=lambda row: row[0])
        assert len(combat.lines) == 210 and combat.replay is not None
        for name, tracks in local.tracks.items():
            assert combat.replay.tracks[name][0].events == tracks[0].events
        checks = 0
        for ref, actual in zip(battles_for(local), battles_for(combat.replay), strict=True):
            assert ref == actual
            for combined in (False, True):
                a, b = Series(local, ref, combined), Series(combat.replay, actual, combined)
                for width in WINDOWS:
                    assert a.select(window=width) == b.select(window=width)
                    checks += 1
        assert checks == 18
        viewer = RoomViewer(None, recording)
        viewer.resize(1240, 436)
        viewer.show()
        for second in reversed(range(181)):
            viewer.track.setValue(second * 1000)
            for width in WINDOWS:
                viewer.periods.button(width).click()
                assert cells(viewer.table) == reference[second, width], (second, width)
            assert "观察员" in viewer.people.text()
        viewer.periods.button(10).click()
        viewer.track.setValue(50000)
        app.processEvents()
        assert viewer.grab().save(str(output / "room-replay.png"))
        viewer.close()
    report = {
        "version": VERSION,
        "input": SAMPLE.name,
        "members": 4,
        "pilots": 3,
        "spectators": 1,
        "simulated_routes": True,
        "frames": 181,
        "windows": WINDOWS,
        "matched_combat_lines": len(combat.lines),
        "matched_individual_and_combined_intervals": checks,
        "matched_tables": len(reference),
        "matched_cells": sum(len(row) for frame in reference.values() for row in frame),
        "file": writer.path.name,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    (output / "room-regression.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    verify(parser.parse_args().output)
