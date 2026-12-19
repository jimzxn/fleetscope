"""Opt-in integration smoke test. Only the bundled Rufa example and an isolated scratch fit."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QTimer

from . import VERSION
from .profiles import Fit, Pilot, Settings, save_json
from .rufa import Source, preview_source
from .rufa_client import discover
from .rufa_dialog import RufaDialog


def run(app, destination: Path | None):
    report = {"version": VERSION, "platform": app.platformName(), "ok": False}
    if destination:
        destination.mkdir(exist_ok=True, parents=True)
    app.setQuitOnLastWindowClosed(False)
    exe, db = discover()
    sample = Path(exe).parent / "examples" / "kestrel-zh-cn.eft"

    def read(dialog: RufaDialog):
        dialog.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        dialog.show()
        loop = QEventLoop()
        dialog.load()
        dialog.job.finished.connect(loop.quit)
        limit = QTimer()
        limit.setSingleShot(True)
        limit.timeout.connect(dialog.reject)
        limit.start(30000)
        loop.exec()
        limit.stop()
        app.processEvents()
        assert dialog.preview and dialog.apply_btn.isEnabled(), dialog.notes.text()

    try:
        if not exe or not db or not sample.is_file():
            raise ValueError("需要本机 Rufa 中文版、数据库和茶隼示例。")
        with tempfile.TemporaryDirectory(prefix="fs-rufa-", dir=destination) as folder:
            root = Path(folder).resolve()
            source = root / "样例.eft"
            raw = sample.read_bytes()
            source.write_bytes(raw)
            d = RufaDialog("Pilot 03", None)
            d.file.setText(str(source))
            read(d)
            # An anonymous source label keeps temporary user paths out of preview images.
            if destination:
                d.file.blockSignals(True)
                d.file.setText("示例配装  /  茶隼级.eft")
                assert d.grab().save(str(destination / "rufa-preview.png"))
                d.file.setText(str(source))
                d.file.blockSignals(False)
            d.apply_btn.click()
            fit = d.result_fit
            assert fit.rufa and abs(fit.paper - 54.22072588093208) < 1e-7
            assert abs(fit.volley - 610.56875) < 1e-7 and fit.capacity == 412
            assert source.read_bytes() == raw
            fit.peak = 12.5
            config = root / "settings.json"
            Settings(pilots={"X": Pilot(fits=[fit], selected=0)}).save(config)
            fit = Settings.read(config).pilot("X").fit
            source.write_bytes(raw.replace(fit.name.encode(), b"Fleet test"))
            second = RufaDialog("Pilot 03", fit)
            read(second)
            assert second.updating
            second.apply_btn.click()
            updated = second.result_fit
            assert updated.rufa.digest != fit.rufa.digest and updated.name == "Fleet test"
            assert updated.peak == 12.5 and updated.paper == fit.paper
            updated.export(root / "brief.json")
            assert Fit.read(root / "brief.json").rufa is None
            report.update(
                approx_paper_dps=round(updated.paper, 6),
                volley_hp=updated.volley,
                capacity_gj=updated.capacity,
                level=5,
                factor_reload=False,
                resync=True,
                manual_field_preserved=True,
                source_unchanged=True,
            )
            for sid, types, field in [
                (11985, [3608, 12102], "shield_hp_s"),
                (645, [11359, 11359], "armor_hp_s"),
            ]:
                candidate = {
                    "ship_type_id": sid,
                    "modules": [{"type_id": n, "state": "active", "charge_type_id": None} for n in types],
                }
                result = preview_source(Source(text=json.dumps(candidate), exe=exe, db=db))
                assert "ship_dps" not in result.fields
                report[field] = round(result.fields[field], 6)
            assert report["shield_hp_s"] == 85 and report["armor_hp_s"] == 130.666667
            report["ok"] = True
    except Exception as exc:
        report["error"] = type(exc).__name__
        if sys.stderr:
            sys.__excepthook__(*sys.exc_info())
    if destination:
        save_json(destination / "rufa-self-test.json", report)
    if sys.stdout:
        print(report)
    return 0 if report["ok"] else 1
