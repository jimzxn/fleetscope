"""Create a multi-resolution Windows icon from the same original vector mark as the toolbar."""

import os
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtWidgets import QApplication

from fleetscope.style import AQUA, pixmap

if __name__ == "__main__":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(["FleetScope-Icon"])
    sizes = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
    blob = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    offset = 6 + 16 * len(sizes)
    images = []
    for size in sizes:
        stream = QBuffer()
        stream.open(QIODevice.OpenModeFlag.WriteOnly)
        mark = pixmap("brand", AQUA, size)
        if not mark.save(stream, "PNG"):
            raise RuntimeError("PNG encoder unavailable")
        stream.close()
        img = bytes(stream.data())
        blob += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(img), offset)
        offset += len(img)
        images.append(img)
    root = Path("assets")
    root.mkdir(exist_ok=True)
    (root / "FleetScope.ico").write_bytes(blob + b"".join(images))
