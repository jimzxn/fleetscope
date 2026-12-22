"""Opt-in, name-free troubleshooting snapshot for field calibration."""

from __future__ import annotations

from collections import Counter, defaultdict
from math import ceil

from . import VERSION
from .engine import Snapshot
from .events import CAP_WEIGHTS, REPAIRS_IN, REPAIRS_OUT, TIME_FMT, utc


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    return round(ordered[ceil(fraction * len(ordered)) - 1], 3)


def field_report(state: Snapshot, live: bool) -> dict:
    """Explicit allowlist. No raw text, directory, filename, role, ship or fit identifiers."""
    session = state.session
    report = {
        "format": "fleetscope-diagnostics-v2",
        "version": VERSION,
        "mode": "live" if live else "replay",
        "utc": utc(state.now, TIME_FMT),
        "window_seconds": state.width,
        "covered_seconds": min(state.coverage, state.width * 2),
        "valid": state.enabled,
        "state": state.reason,
    }
    if not session:
        return report
    report.update(
        {
            "lines_in_loaded_session": session.lines,
            "combat_in_loaded_session": session.combat,
            "partial_history": session.partial,
            "issues_in_loaded_session": dict(session.issues),
        }
    )
    if live:
        delays = session.read_delays
        report["log_timestamp_to_detection_seconds"] = {
            "samples": len(delays),
            "p50": percentile(delays, 0.5),
            "p95": percentile(delays, 0.95),
            "note": "One newest timestamp per live read. Includes client buffering, integer-second rounding, local clock offset and reader polling.",
        }
    if not state.enabled:
        return report
    report["rate_basis"] = {"repairs": "last_completed_round", "neutralizers": "last_completed_round"}
    report["window"] = {
        "net_gj_s": state.net,
        "out_neut_gj_s": state.neut_out,
        "out_neut_count": state.neut_use.attempts,
        "out_neut_zero": state.neut_use.zeros,
        "out_neut_reference_gj": state.neut_use.possible if state.neut_use.percent is not None else None,
        "out_neut_efficiency_pct": round(state.neut_use.percent, 4)
        if state.neut_use.percent is not None
        else None,
        "in_neut_gj_s": state.neut_in,
        "in_neut_count": state.in_neut_use.attempts,
        "in_neut_zero": state.in_neut_use.zeros,
        "in_neut_reference_gj": state.in_neut_use.possible if state.in_neut_use.percent is not None else None,
        "in_neut_efficiency_pct": round(state.in_neut_use.percent, 4)
        if state.in_neut_use.percent is not None
        else None,
        "outgoing_hp_s": state.rep_out,
        "outgoing_efficiency_pct": round(state.efficiency, 4) if state.efficiency is not None else None,
        "outgoing_attempts": state.repair_use.attempts,
        "outgoing_zero": state.repair_use.zeros,
        "outgoing_uncalibrated": state.repair_use.uncalibrated,
        "outgoing_reference_hp": state.repair_use.possible if not state.repair_use.uncalibrated else None,
        "received_hp_s": state.rep_in,
        "outgoing_dps": state.dps,
        "received_dps": state.incoming,
        "counts": dict(Counter(e.kind for e in state.events)),
    }
    by_second = defaultdict(Counter)
    for event in state.history(60):
        if event.at < state.lower:
            continue
        bucket = by_second[event.at - state.now]
        bucket["records"] += 1
        if event.kind in REPAIRS_OUT:
            bucket["outgoing_hp"] += event.amount
            if not event.amount:
                bucket["zero_repairs"] += 1
        elif event.kind in REPAIRS_IN:
            bucket["received_hp"] += event.amount
        elif event.kind == "hit_out":
            bucket["damage_out"] += event.amount
        elif event.kind == "hit_in":
            bucket["damage_in"] += event.amount
        elif event.kind == "neut_out":
            bucket["out_neut_gj"] += event.amount
        elif event.kind in CAP_WEIGHTS:
            bucket["net_gj"] += event.amount * CAP_WEIGHTS[event.kind]
            if event.kind == "neut_in":
                bucket["in_neut_gj"] += event.amount
    report["active_seconds"] = [{"offset": off, **counts} for off, counts in sorted(by_second.items())]
    return report
