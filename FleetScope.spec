# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from runpy import run_path
from PyInstaller.utils.hooks import collect_dynamic_libs

here = Path(SPECPATH)
version = run_path(str(here / "fleetscope" / "__init__.py"))["VERSION"]
a = Analysis(
    [str(here / "launch.py")],
    pathex=[str(here)],
    binaries=collect_dynamic_libs("iroh"),
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["PyQt5", "PyQt6", "PySide2", "tkinter", "pytest", "psutil", "numpy"],
    noarchive=False,
    optimize=0,
)

def wanted(dest):
    file = dest.replace("\\", "/").lower()
    if "/plugins/platforms/" in file:
        return file.endswith(("qwindows.dll", "qoffscreen.dll"))
    if "/plugins/imageformats/" in file:
        return file.endswith(("qico.dll","qjpeg.dll","qsvg.dll"))
    if file.endswith(("qt6pdf.dll","opengl32sw.dll")):
        return False
    if "/translations/" in file:
        return file.endswith(("_zh_cn.qm","_en.qm"))
    return True

a.binaries = [x for x in a.binaries if wanted(x[0])]
a.datas = [x for x in a.datas if wanted(x[0])]
pyz = PYZ(a.pure)

def desktop(name, scripts, resource):
    return EXE(
        pyz, scripts, [], exclude_binaries=True, name=name, debug=False,
        bootloader_ignore_signals=False, strip=False, upx=False, console=False,
        icon=str(here / "assets" / "FleetScope.ico"),
        version=str(here / "assets" / resource),
    )

# Share the same Qt hooks/runtime. A different entry script makes offline mode
# independent of the launcher's file name, even when a user renames the EXE.
assert a.scripts[-1][0] == "launch" and a.scripts[-1][2] == "PYSOURCE"
review_scripts = [*a.scripts[:-1], ("launch_replay", str(here / "launch_replay.py"), "PYSOURCE")]
monitor = desktop("FleetScope", a.scripts, "version.txt")
replay = desktop("FleetScopeReplay", review_scripts, "version-replay.txt")
coll = COLLECT(monitor, replay, a.binaries, a.datas, strip=False, upx=False, name="FleetScope-" + version)
