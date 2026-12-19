"""I/O threads. Immutable batches move from workers to the GUI's sole state owner."""

from __future__ import annotations

import time
from threading import Event

from PySide6.QtCore import QThread, Signal

from .alignment import PairBuffer
from .reader import IDLE_POLL_MS, POLL_MS, Batch, LiveReader


class Watcher(QThread):
    batch = Signal(object)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.reader = LiveReader(path)
        self.buffer = PairBuffer()
        self.halt = Event()

    def run(self):
        fast_until = 0.0
        while not self.halt.is_set():
            started = time.perf_counter()
            try:
                batch = self.reader.poll()
            except Exception as err:
                batch = Batch(error=f"日志读取异常 ({type(err).__name__})", sampled=time.time())
                self.reader.outage = True
                for cursor in self.reader.active.values():
                    cursor.stalled = True
            if any(r.event and r.at >= batch.sampled - 15 for c in batch.changes for r in c.records):
                fast_until = started + 20
            self.batch.emit(self.buffer.process(batch, started))
            period = POLL_MS if started < fast_until or self.buffer.waiting else IDLE_POLL_MS
            self.halt.wait(max(0.01, period / 1000 - (time.perf_counter() - started)))

    def stop(self):
        self.halt.set()


class Job(QThread):
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, arg, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.arg = arg

    def run(self):
        try:
            data = self.fn(self.arg, self.isInterruptionRequested)
            if not self.isInterruptionRequested():
                self.result.emit(data)
        except Exception as err:
            if not self.isInterruptionRequested():
                self.failed.emit(str(err))
