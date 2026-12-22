"""Bundle the reviewed onedir executable and an explicit allowlist of non-personal files."""

from __future__ import annotations

import hashlib
import re
import shutil
import tomllib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from fleetscope import VERSION
from fleetscope.profiles import Fit
from fleetscope.replay import demo_replay

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"
APP = OUT / f"FleetScope-{VERSION}"
EXE = APP / "FleetScope.exe"
REPLAY = APP / "FleetScopeReplay.exe"
ZIP = OUT / f"FleetScope-{VERSION}-Windows-x64.zip"


def digest(path: Path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_versions(root: Path):
    """Catch stale version labels before changing any distribution files."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    if project["version"] != VERSION:
        raise ValueError(f"Expected version {VERSION} in pyproject.toml")
    for filename in ("上手指南.md", "战斗复盘.md", "Rufa同步.md", "联机测试.md"):
        title = (root / "docs" / filename).read_text(encoding="utf-8-sig").partition("\n")[0]
        if not title.startswith(f"# FleetScope {VERSION} "):
            raise ValueError(f"Expected version {VERSION} in {filename}")
    title = (root / "licenses" / "NOTICE.txt").read_text(encoding="utf-8-sig").partition("\n")[0]
    if title != f"FleetScope {VERSION}":
        raise ValueError(f"Expected version {VERSION} in NOTICE.txt")
    for filename in ("version.txt", "version-replay.txt"):
        resource = (root / "assets" / filename).read_text(encoding="utf-8")
        for key in ("FileVersion", "ProductVersion"):
            if f"StringStruct('{key}', '{VERSION}')" not in resource:
                raise ValueError(f"Expected {key} {VERSION} in {filename}")


def check_executable(path: Path):
    """Read the compiled Windows resources too, in case the build directory was reused."""
    from PyInstaller.utils.win32.versioninfo import read_version_info_from_executable

    info = read_version_info_from_executable(str(path))
    labels = {field.name: field.val for field in info.kids[0].kids[0].kids}
    if labels.get("OriginalFilename") != path.name or any(
        labels.get(key) != VERSION for key in ("FileVersion", "ProductVersion")
    ):
        raise ValueError(f"Unexpected executable or version in {path.name}")
    numeric = tuple(map(int, re.findall(r"\d+", VERSION)))
    if len(numeric) == 3:
        numeric += (0,)
    for name in ("fileVersion", "productVersion"):
        ms, ls = getattr(info.ffi, name + "MS"), getattr(info.ffi, name + "LS")
        if (ms >> 16, ms & 65535, ls >> 16, ls & 65535) != numeric:
            raise ValueError(f"Unexpected numeric {name} in {path.name}")


def package():
    if not EXE.exists() or not REPLAY.exists():
        raise FileNotFoundError("Build FleetScope.spec first")
    check_versions(ROOT)
    for path in (EXE, REPLAY):
        check_executable(path)
    if not (APP / "_internal" / "iroh" / "iroh_ffi.dll").is_file():
        raise FileNotFoundError("Missing iroh network runtime")
    included = [EXE, REPLAY]
    for file in (APP / "_internal").rglob("*"):
        if not file.is_file():
            continue
        if file.suffix.lower() not in (".dll", ".pyd", ".qm", ".zip") or file.is_symlink():
            raise ValueError("Unexpected file in runtime")
        included.append(file)
    notice = APP / "使用说明.txt"
    guide = (ROOT / "docs" / "上手指南.md").read_text(encoding="utf-8")
    notice.write_text(guide.replace("**", "").replace("## ", "").replace("# ", ""), encoding="utf-8-sig")
    included.append(notice)
    room = APP / "联机测试说明.txt"
    room.write_text(
        (ROOT / "docs" / "联机测试.md").read_text(encoding="utf-8").replace("**", "").replace("#", ""),
        encoding="utf-8-sig",
    )
    included.append(room)
    guide = (ROOT / "docs" / "战斗复盘.md").read_text(encoding="utf-8")
    note = APP / "先看这里-战斗复盘.txt"
    note.write_text(guide.replace("**", "").replace("## ", "").replace("# ", ""), encoding="utf-8-sig")
    included.append(note)
    rufa_guide = (ROOT / "docs" / "Rufa同步.md").read_text(encoding="utf-8")
    manual = APP / "Rufa同步.txt"
    manual.write_text(rufa_guide.replace("**", "").replace("## ", "").replace("# ", ""), encoding="utf-8-sig")
    included.append(manual)
    for example in ("茶隼级.eft", "茶隼级-统计.txt", "皇冠蜥级-盾修.json", "多米尼克斯级-甲修.json"):
        dest = APP / "Rufa示例" / example
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / "docs" / "Rufa示例" / example, dest)
        included.append(dest)
    for f in (ROOT / "licenses").iterdir():
        if f.is_file() and f.name.startswith(("LICENSE.", "COPYING.", "NOTICE.")):
            target = APP / "licenses" / f.name
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(f, target)
            included.append(target)
    demo = demo_replay()
    for profile in demo.demo.values():
        fit = profile.fit
        path = APP / "示例配装" / f"{fit.hull}-示例.json"
        fit.export(path)
        if Fit.read(path) != fit:
            raise ValueError("Fit export round trip failed")
        included.append(path)
    with ZipFile(ZIP, "w", ZIP_DEFLATED, compresslevel=7) as archive:
        for file in sorted(included):
            if not file.resolve().is_relative_to(APP.resolve()) or file.is_symlink():
                raise ValueError("Unexpected path")
            archive.write(file, file.relative_to(OUT).as_posix())
    with ZipFile(ZIP) as archive:
        if archive.testzip() or len(archive.namelist()) != len(included):
            raise ValueError("Archive verification failed")
    sums = OUT / f"SHA256SUMS-{VERSION}.txt"
    sums.write_text(
        "".join(f"{digest(f)}  {f.relative_to(OUT).as_posix()}\n" for f in (ZIP, EXE, REPLAY)),
        encoding="ascii",
    )
    print(f"{len(included)} files, {ZIP.stat().st_size:,} compressed bytes")
    print(sums.read_text(encoding="ascii"))


if __name__ == "__main__":
    package()
