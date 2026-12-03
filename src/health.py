"""Scan-range gap tracking, heartbeat checks, and rate-limited degraded alerts."""

from __future__ import annotations

import time
from typing import Any


def record_scanned_range(
    state: dict[str, Any],
    chain_id: int,
    from_block: int,
    to_block: int,
    max_intervals: int = 200,
) -> None:
    """Record [from_block, to_block] into state['scanned_ranges'][str(chain_id)] and merge overlaps."""
    if from_block > to_block:
        return
    ranges_map: dict[str, list[list[int]]] = state.setdefault("scanned_ranges", {})
    key = str(chain_id)
    intervals = list(ranges_map.get(key) or [])
    intervals.append([int(from_block), int(to_block)])
    intervals.sort(key=lambda pair: (pair[0], pair[1]))

    merged: list[list[int]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1] + 1:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    if len(merged) > max_intervals:
        merged = merged[-max_intervals:]
    ranges_map[key] = merged


def find_gaps(state: dict[str, Any], chain_id: int) -> list[tuple[int, int]]:
    """Return any missing block gaps (gap_start, gap_end) between recorded scanned ranges."""
    ranges = (state.get("scanned_ranges") or {}).get(str(chain_id)) or []
    if len(ranges) <= 1:
        return []
    gaps: list[tuple[int, int]] = []
    for i in range(1, len(ranges)):
        prev_end = ranges[i - 1][1]
        cur_start = ranges[i][0]
        if cur_start > prev_end + 1:
            gaps.append((prev_end + 1, cur_start - 1))
    return gaps


def should_send_degraded(
    state: dict[str, Any],
    error_key: str,
    now: int | None = None,
    cooldown_sec: int = 6 * 3600,
) -> bool:
    """Rate-limit degraded alerts to once per 6 hours per distinct error key."""
    now_ts = now or int(time.time())
    sent_map: dict[str, int] = state.setdefault("degraded_alert_ts", {})
    last_ts = int(sent_map.get(error_key, 0) or 0)
    if now_ts - last_ts < cooldown_sec:
        return False
    sent_map[error_key] = now_ts
    return True
