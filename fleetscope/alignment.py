"""Bounded coalescing of two local views of a combat event. No imputation or deduplication."""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import replace

from .events import REPAIRS_IN, REPAIRS_OUT
from .reader import Batch, Change

PAIRED = REPAIRS_IN | REPAIRS_OUT | {"hit_in", "hit_out"}
ALIGN_SECONDS = 0.25
PEER_ACTIVE = 120


class PairBuffer:
    """Worker-owned. Hold only an unmatched hit or repair directed at another local listener."""

    def __init__(self):
        self.active: dict[str, float] = {}
        self.waiting: dict[tuple, deque[tuple[float, Change]]] = defaultdict(deque)
        self.expired: dict[tuple, deque[float]] = defaultdict(deque)
        self.pairs = self.timeouts = 0

    def process(self, batch: Batch, monotonic: float) -> Batch:
        # Read errors and file rotation must remain ordered relative to pending records.
        reset = bool(batch.error) or any(
            c.error or c.gap or c.partial or c.discarded or not c.live for c in batch.changes
        )
        ready = []
        if reset:
            for queue in self.waiting.values():
                ready.extend(item for _, item in queue)
            self.waiting.clear()
            self.expired.clear()
        if batch.error:
            self.active.clear()
        for c in batch.changes:
            if c.error:
                self.active.pop(c.header.pilot, None)
            else:
                last = max((r.at for r in c.records), default=c.header.start)
                self.active[c.header.pilot] = max(self.active.get(c.header.pilot, 0), last)
        if reset:
            return replace(
                batch, changes=ready + batch.changes, aligned_pairs=self.pairs, aligned_timeouts=self.timeouts
            )
        for key, queue in list(self.expired.items()):
            while queue and monotonic >= queue[0]:
                queue.popleft()
            if not queue:
                del self.expired[key]
        for c in batch.changes:
            pilot = c.header.pilot
            direct = []
            for record in c.records:
                e = record.event
                if (
                    not e
                    or e.kind not in PAIRED
                    or e.peer == pilot
                    or batch.sampled - self.active.get(e.peer, -1e12) > PEER_ACTIVE
                    or abs(batch.sampled - e.at) > 5
                ):
                    direct.append(record)
                    continue
                kind, direction = e.kind.rsplit("_", 1)
                sender, receiver = (pilot, e.peer) if direction == "out" else (e.peer, pilot)
                signature = (e.at, sender, receiver, kind, e.amount)
                key = signature, direction
                other = signature, "in" if direction == "out" else "out"
                # A late second side of an already released row should never wait again.
                if self.expired.get(other):
                    self.expired[other].popleft()
                    direct.append(record)
                elif self.waiting.get(other):
                    _, first = self.waiting[other].popleft()
                    ready.append(first)
                    direct.append(record)
                    self.pairs += 1
                else:
                    held = replace(c, records=[record], observed=batch.sampled)
                    self.waiting[key].append((monotonic + ALIGN_SECONDS, held))
            if direct or not c.records:
                ready.append(replace(c, records=direct))
        for key, queue in list(self.waiting.items()):
            while queue and monotonic >= queue[0][0]:
                _, item = queue.popleft()
                ready.append(item)
                self.expired[key].append(monotonic + 5)
                self.timeouts += 1
            if not queue:
                del self.waiting[key]
        return replace(batch, changes=ready, aligned_pairs=self.pairs, aligned_timeouts=self.timeouts)
