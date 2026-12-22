from pathlib import Path

import pytest

from fleetscope import VERSION
from tools.release import ROOT, check_versions

LABELS = (
    "pyproject.toml",
    "licenses/NOTICE.txt",
    "docs/上手指南.md",
    "docs/战斗复盘.md",
    "docs/Rufa同步.md",
    "docs/联机测试.md",
    "assets/version.txt",
    "assets/version-replay.txt",
)


def test_release_labels_match_application():
    check_versions(ROOT)


@pytest.mark.parametrize("stale", LABELS)
def test_release_rejects_stale_labels(tmp_path: Path, stale: str):
    for name in LABELS:
        target = tmp_path / name
        target.parent.mkdir(exist_ok=True)
        text = (ROOT / name).read_text(encoding="utf-8")
        if name == stale:
            text = text.replace(VERSION, "0.9.0", 1)
        target.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        check_versions(tmp_path)
    assert Path(stale).name in str(error.value)
