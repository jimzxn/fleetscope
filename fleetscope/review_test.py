"""Packaged offline smoke path. All reads and writes stay in an isolated example."""

from __future__ import annotations

import csv
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent

from . import VERSION
from .damage import CLASS_FIELDS, IN_CLASS_FIELDS
from .dialogs import Preferences
from .profiles import Settings, save_json
from .review_parts import Breakdown
from .trends import ALL_LANES, CAP_LANES, IN_NEUT, NEUT
from .window import MainWindow


def run(app, destination: Path | None, *, offline_entry=False) -> int:
    if destination:
        destination.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    data = {"version": VERSION, "ok": False, "qt": app.platformName(), "offline_entry": offline_entry}
    caught = []
    old_hook = sys.excepthook

    def failed(typ, exc, tb):
        caught.append(typ.__name__)
        if sys.stderr:
            old_hook(typ, exc, tb)

    def capture(widget, name):
        app.processEvents()
        image = widget.grab()
        assert not image.isNull()
        if destination:
            assert image.save(str(destination / (name + ".png")))

    def invisible(widget):
        widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        widget.show()
        app.processEvents()

    sys.excepthook = failed
    with tempfile.TemporaryDirectory(dir=destination, prefix="replay-check-") as temp:
        root = Path(temp)
        target = root / "settings.json"
        logs = root / "Gamelogs"
        logs.mkdir()
        save_json(target, {"version": 1, "opacity": 83})
        w = None
        try:
            data["stage"] = "desktop"
            w = MainWindow(target, directory=logs, review_only=True)
            assert w.watch_enabled is False and w.reviewing and not w.watcher and not w.workers
            assert w.cfg.opacity == w.cfg.compact_opacity == 83 and w.windowOpacity() == 1
            w.resize(1320, 820)
            invisible(w)
            v = w.review
            assert len(v.fights) == 7 and v.view.duration == 241
            assert v.view.stats[1].total == 155168 and v.view.stats[2].total == 112805
            assert v.metrics[1].more.isVisible()
            v.open.clearFocus()
            w.setFocus()
            capture(w, "whole-fight")
            data["demo_segments"] = len(v.fights)
            data["stage"] = "incoming-neutralizers"
            assert v.view.stats[IN_NEUT].total == 7853 and v.metrics[IN_NEUT].efficiency == "52.58%"
            data["in_neut_gj"] = v.view.stats[IN_NEUT].total
            data["in_neut_efficiency_pct"] = round(v.view.in_neut_use.percent, 2)
            dlg = Breakdown(v.series, v.view, v, "in_module")
            invisible(dlg)
            assert dlg.grid.rowCount() == 1 and dlg.lane == IN_NEUT
            capture(dlg, "incoming-neutralizers")
            peers = dlg.peer_dialog(0)
            invisible(peers)
            assert peers.grid.rowCount() == 2 and peers.grid.item(0, 1).text() == "Hurricane"
            assert peers.grid.item(1, 4).text() == "3,821" and peers.grid.item(1, 7).text() == "55.28%"
            capture(peers, "incoming-neutralizer-ships")
            data["incoming_neut_sources"] = peers.grid.rowCount()
            peers.close()
            dlg.flip.click()
            assert dlg.combo.currentData() == IN_NEUT and dlg.grid.rowCount() == 2
            dlg.combo.setCurrentText("收修模块")
            repairs = dlg.peer_dialog(0)
            invisible(repairs)
            assert (
                repairs.grid.item(0, 1).text() == "Basilisk" and repairs.grid.item(0, 4).text() == "112,805"
            )
            capture(repairs, "remote-repair-ships")
            repairs.close()
            dlg.close()
            v.combined.click()
            v.power.click()
            assert v.chart.visible == CAP_LANES and v.chart.cap_only and v.power.isChecked()
            v.chart.hover = 191
            capture(w, "capacitor")
            dlg = Breakdown(v.series, v.view, v, "cap_module")
            invisible(dlg)
            assert dlg.grid.rowCount() == 6
            data["cap_module_groups"] = dlg.grid.rowCount()
            capture(dlg, "capacitor-modules")
            dlg.cap_filter.setCurrentText("对外传电")
            dlg.flip.click()
            assert (
                dlg.grid.item(0, 0).text() == "Vera Night · Guardian"
                and dlg.grid.item(0, 2).text() == "2,560"
            )
            dlg.close()
            v.combined.click()
            v.all_lines.click()
            data["stage"] = "selection"
            v.select(130, 230)
            v.pair.click()
            v.slider.setValue(14)
            v.locate(191)
            v.chart.hover = 191
            capture(w, "overlap")
            assert v.view.duration == 101 and v.chart.visible == (1, 2) and v.view.window == 14
            data["selected_seconds"] = v.view.duration
            stats = [metric.value.total for metric in v.metrics]
            data["selection_totals"] = stats
            v.raw.click()
            assert v.view.window == 1 and stats == [metric.value.total for metric in v.metrics]
            v.raw.click()
            assert v.view.window == 14
            v.preview.click()
            assert v.pulse.isActive()
            v.preview.click()
            assert not v.pulse.isActive()
            v.combined.click()
            assert len(v.series.members) == 3 and v.view.stats[1].total > stats[1]
            v.combined.click()
            assert v.view.stats[1].total == stats[1]
            data["stage"] = "details"
            dlg = Breakdown(v.series, v.view, v)
            invisible(dlg)
            capture(dlg, "details")
            assert dlg.grid.rowCount() >= 2
            dlg.combo.setCurrentIndex(dlg.combo.findData("in_class"))
            assert dlg.lane == 1 and set(dlg.mix.curves) == {"导弹", "炮台", "无人机"}
            dlg.mix.hover = 61
            capture(dlg, "incoming-classes")
            drone = next(i for i in range(dlg.grid.rowCount()) if dlg.grid.item(i, 0).text() == "无人机")
            peers = dlg.peer_dialog(drone)
            invisible(peers)
            assert peers.grid.rowCount() == 3 and peers.grid.horizontalHeaderItem(0).text() == "攻击者"
            capture(peers, "incoming-ships")
            data["incoming_sources"] = peers.grid.rowCount()
            peers.close()
            dlg.switch_type.click()
            assert dlg.combo.currentData() == "in_type" and dlg.type_chart.isVisible()
            assert dlg.type_chart.amounts.total() == stats[1] and dlg.type_chart.amounts["爆炸"] == 38517
            assert v.metrics[1].types.profiles == v.view.damage_types
            data["incoming_types_hp"] = dict(dlg.type_chart.amounts)
            capture(dlg, "incoming-types")
            chart = dlg.type_chart
            assert chart.amounts["热能"] == 9307.8 and chart.estimated["热能"] == 5034.8
            data["estimated_hp"] = dict(chart.estimated)
            left, step = chart.slots()
            pos = QPointF(left + step * 1.5, chart.height() - 32)
            # Exercise the Qt handlers without touching the desktop pointer.
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                pos,
                chart.mapToGlobal(pos),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            app.sendEvent(chart, move)
            assert chart.hover == 1
            peers = dlg.damage_dialog("element", "热能")
            invisible(peers)
            assert peers.grid.rowCount() == 3 and "含估算 5,034.8 HP" in peers.info.text()
            capture(peers, "incoming-thermal")
            peers.close()
            dlg.close()
            v.series.write_csv(root / "snapshot.csv", v.view)
            with (root / "snapshot.csv").open(encoding="utf-8-sig") as src:
                rows = list(csv.DictReader(src))
            assert len(rows) == 101 and sum(float(r["in_damage"]) for r in rows) == stats[1]
            assert all(
                sum(float(row[n]) for n in IN_CLASS_FIELDS.values()) == float(row["in_damage"])
                for row in rows
            )
            data["csv_columns"] = len(rows[0])
            assert len(rows[0]) == 66 and sum(float(r["in_neut_gj"]) for r in rows) == stats[IN_NEUT]
            data["csv_rows"] = len(rows)
            data["stage"] = "transport"
            v.locate(191)
            t = v.series.fight.start + 191
            v.play.click()
            app.processEvents()
            assert w.now == t and not w.reviewing and not w.playback.live.isVisible()
            w.cfg.opacity = 94
            w.cfg.compact_opacity = 61
            w.appearance()
            assert abs(w.windowOpacity() - 0.94) < 0.005
            w.set_compact(True)
            assert abs(w.windowOpacity() - 0.61) < 0.005
            w.set_compact(False)
            assert abs(w.windowOpacity() - 0.94) < 0.005
            settings = Preferences(
                w.cfg, Path("C:/Example/EVE/logs/Gamelogs"), Path("FleetScope/settings.json"), w
            )
            invisible(settings)
            capture(settings, "opacity")
            settings.reject()
            w.playback.analysis.click()
            assert w.reviewing and v.pin == 191 and v.view.duration == 101 and w.windowOpacity() == 1
            data["opacity"] = [w.cfg.opacity, w.cfg.compact_opacity]
            data["stage"] = "small"
            w.resize(982, 626)
            v.all_lines.click()
            assert v.chart.visible == ALL_LANES and len(v.metrics) == 7
            v.chart.hover = None
            capture(w, "small-window")
            assert v.chart.width() >= 500 and v.overview.height() >= 40
            data["stage"] = "damage-and-neutralizers"
            w.resize(1320, 820)
            v.list.setCurrentRow(
                next(i for i, f in enumerate(v.shown) if v.alias(f.pilot) == "玄石" and f.duration == 241)
            )
            v.offense.click()
            v.set_smoothing(10)
            assert v.chart.visible == (0, NEUT) and v.metrics[0].more.isVisible()
            assert v.metrics[NEUT].more.isVisible() and v.view.stats[NEUT].total == 1880
            assert v.view.neut_use.possible == 2160 and v.metrics[NEUT].efficiency == "87.04%"
            v.locate(124)
            v.chart.hover = v.pin
            capture(w, "output-neutralizers")
            dlg = Breakdown(v.series, v.view, v, "class")
            invisible(dlg)
            assert dlg.grid.rowCount() == 2 and set(dlg.mix.curves) == {"炮台", "无人机"}
            dlg.mix.hover = 124
            capture(dlg, "damage-classes")
            peers = dlg.peer_dialog(0)
            invisible(peers)
            assert peers.grid.rowCount() == 2 and peers.grid.horizontalHeaderItem(0).text() == "目标角色"
            capture(peers, "outgoing-ships")
            data["outgoing_targets"] = peers.grid.rowCount()
            peers.close()
            dlg.combo.setCurrentText("毁电目标")
            assert dlg.grid.rowCount() == 2 and dlg.lane == NEUT and dlg.mix.isHidden()
            capture(dlg, "neutralizer-targets")
            dlg.combo.setCurrentText("毁电模块")
            assert dlg.grid.rowCount() == 1 and dlg.grid.item(0, 5).text() == "87.04%"
            data["neut_efficiency_pct"] = round(v.view.neut_use.percent, 2)
            peers = dlg.peer_dialog(0)
            invisible(peers)
            assert peers.grid.rowCount() == 2 and peers.grid.item(0, 7).text() == "88.43%"
            assert peers.grid.item(1, 1).text() == "Curse" and peers.grid.item(1, 7).text() == "85.65%"
            data["outgoing_neut_targets"] = peers.grid.rowCount()
            capture(peers, "neutralizer-ships")
            peers.close()
            dlg.close()
            v.series.write_csv(root / "fire.csv", v.view)
            with (root / "fire.csv").open(encoding="utf-8-sig") as src:
                shots = list(csv.DictReader(src))
            assert all(
                sum(float(row[n]) for n in CLASS_FIELDS.values()) == float(row["out_damage"]) for row in shots
            )
            assert sum(float(row["out_neut_gj"]) for row in shots) == 1880
            assert any(row["window_neut_efficiency_pct"] for row in shots)
            data["out_neut_gj"] = v.view.stats[NEUT].total
            data["out_damage_hp"] = v.view.stats[0].total
            data["class_chart"] = True
            v.set_smoothing(14)
            data["stage"] = "files"
            sample = logs / "合成 记录.txt"
            sample.write_text(
                "Listener: Example\nSession Started: 2026.01.01 00:00:00\n"
                "[ 2026.01.01 00:00:03 ] (combat) 420 from Test - Hits\n"
                "[ 2026.01.01 00:00:05 ] (combat) 212 remote shield boosted by Ally - Module\n"
                "[ 2026.01.01 00:00:06 ] (None) Jumping from New Orbit to Vesper\n"
                "[ 2026.01.01 00:00:10 ] (combat) 500 to Test - Hits\n"
                "[ 2026.01.01 00:02:01 ] (combat) 400 to Test - Hits\n",
                encoding="utf-8-sig",
            )
            original = sample.read_bytes()
            w.load_history([sample], review=True)
            assert w.job.wait(5000)
            app.processEvents()
            assert not w.busy and not w.demo and w.reviewing and len(v.fights) == 3
            assert v.series.fight.cause == "跳门" and v.view.stats[2].total == 212
            assert v.fights[1].cause == "空档"
            assert sample.read_bytes() == original
            assert w.watcher is None and not w.workers
            data["listener_started"] = False
            data["snapshot_segments"] = len(v.fights)
            w.close()
            cfg = Settings.read(target)
            assert cfg.compact_opacity == 61 and cfg.opacity == 94 and cfg.smooth == 14
            assert not caught
            data["stage"] = "complete"
            data["ok"] = True
        except Exception as exc:
            if sys.stderr:
                sys.__excepthook__(*sys.exc_info())
            data["error"] = type(exc).__name__
            data["callbacks"] = caught
        finally:
            if w and not w.stopped:
                w.close()
            sys.excepthook = old_hook
    data["elapsed_ms"] = round(1000 * (time.perf_counter() - started))
    if destination:
        save_json(destination / "review-self-test.json", data)
    if sys.stdout:
        print(data)
    return 0 if data["ok"] else 1
