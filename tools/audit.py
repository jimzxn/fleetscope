"""Local aggregate-only corpus regression. Never copies log text or names into the report."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from fleetscope.engine import matched_repairs, snapshot
from fleetscope.events import REPAIRS_IN, REPAIRS_OUT, parse_header, timestamp
from fleetscope.profiles import Pilot, save_json
from fleetscope.reader import HEADER_SIZE, default_logs
from fleetscope.replay import read_session


def summarize(items):
    groups = Counter()
    issues = Counter()
    overlaps = defaultdict(set)
    zero = 0
    example = None
    at = timestamp("2026.12.11 04:53:39")
    combat = 0
    for s in items:
        issues.update(s.issues)
        combat += s.combat
        for e in s.events:
            groups[e.kind] += 1
            if e.kind != "cap_low":
                overlaps[e.at].add(s.pilot)
            if e.kind in REPAIRS_IN | REPAIRS_OUT and not e.amount:
                zero += 1
        if s.header.start <= at <= s.last:
            snap = snapshot(s.pilot, s, Pilot(), at, 10, live=False)
            # Preserve the historic ten-second baseline independently of the round display.
            sent = sum(snap.sums[k] for k in REPAIRS_OUT) / snap.width
            received = sum(snap.sums[k] for k in REPAIRS_IN) / snap.width
            if sent == 80.1 and received == 73.4:
                example = [sent, round(snap.efficiency, 2), received]
    matched = matched_repairs(items)
    return {
        "files_with_combat": sum(s.combat > 0 for s in items),
        "pilots_in_combat": len({s.pilot for s in items if s.combat}),
        "max_pilots_same_second": max(map(len, overlaps.values()), default=0),
        "combat": combat,
        "classified_combat": sum(groups.values()) - groups["cap_low"],
        "counts": dict(sorted(groups.items())),
        "issues": dict(issues),
        "rep_out": sum(groups[k] for k in REPAIRS_OUT),
        "rep_in": sum(groups[k] for k in REPAIRS_IN),
        "rep_zero": zero,
        "pairs_at_0": matched[0],
        "pairs_at_1": matched[-1] + matched[1],
        "neut": groups["neut_in"] + groups["neut_out"],
        "drain": groups["drain_in"] + groups["drain_out"],
        "received_cap": groups["transfer_in"],
        **{"warp_" + d: groups["scram_" + d] + groups["point_" + d] for d in ("seen", "out", "in")},
        "historical_10s_sent_hp_s_efficiency_pct_received_hp_s": example,
    }


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--logs", type=Path, default=default_logs())
    parser.add_argument("--result", type=Path, default=Path(".build/qa/audit.json"))
    parser.add_argument("--expect-baseline", action="store_true")
    args = parser.parse_args()
    files = sorted(p for p in args.logs.glob("*.txt") if p.is_file() and not p.is_symlink())
    sessions = []
    raw_count = 0
    for path in files:
        with path.open("rb") as f:
            h = parse_header(f.read(HEADER_SIZE))
            f.seek(0)
            raw_count += sum(1 for ln in f if b"(combat)" in ln[:50] and ln.endswith(b"\n"))
        if h:
            sessions.append(read_session(path))
    result = {
        "files": len(files),
        "listener_files": len(sessions),
        "raw_combat": raw_count,
        "original": summarize([s for s in sessions if s.path.name[:8] <= "20261217"]),
        "all": summarize(sessions),
    }
    expected = {
        "files_with_combat": 118,
        "pilots_in_combat": 10,
        "combat": 72907,
        "classified_combat": 72907,
        "rep_out": 5501,
        "rep_in": 4257,
        "rep_zero": 4145,
        "pairs_at_0": 253,
        "pairs_at_1": 15,
        "neut": 1234,
        "drain": 916,
        "received_cap": 36,
        "warp_seen": 5758,
        "warp_out": 153,
        "warp_in": 171,
        "historical_10s_sent_hp_s_efficiency_pct_received_hp_s": [80.1, 9.73, 73.4],
    }
    result["baseline_mismatch"] = [k for k, v in expected.items() if result["original"][k] != v]
    print(json.dumps(result, indent=2, ensure_ascii=False))
    save_json(args.result, result)
    return int(
        bool(result["baseline_mismatch"] and args.expect_baseline)
        or raw_count != result["all"]["classified_combat"]
    )


if __name__ == "__main__":
    raise SystemExit(run())
