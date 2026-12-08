"""Persistent JSON state management with deterministic serialization and bounded maps."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.config import STATE_FILE

DEFAULT_STATE: dict[str, Any] = {
    "cursors": {},
    "scanned_ranges": {},
    "watched_proxies": {},
    "seen_upgrades_map": {},
    "pending_sources": {},
    "expired_unverified": [],
    "metamorphic_watchlist": {},
    "timelock_ops": {},
    "seen_hacks": [],
    "seen_slugs": [],
    "seen_verified_contracts": [],
    "seen_source_hashes": [],
    "sourcify_match_cursors": {},
    "tvl_surge_last_alert": {},
    "outbox": [],
    "degraded_alert_ts": {},
    "last_success_ts": 0,
    "last_digest_ts": 0,
    "last_stale_scan_ts": 0,
    "code_hashes": {},
    "stale_marked": {},
}


def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    """Load persisted recon state or initialize a clean default structure."""
    if not path.exists():
        return {k: (dict(v) if isinstance(v, dict) else (list(v) if isinstance(v, list) else v)) for k, v in DEFAULT_STATE.items()}

    try:
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, json.JSONDecodeError):
        raw = {}

    state: dict[str, Any] = {}
    for key, default_val in DEFAULT_STATE.items():
        val = raw.get(key)
        if isinstance(default_val, dict):
            state[key] = dict(val) if isinstance(val, dict) else {}
        elif isinstance(default_val, list):
            state[key] = list(val) if isinstance(val, list) else []
        else:
            state[key] = int(val) if isinstance(val, (int, float)) else default_val
    return state


def _cap_dict(d: dict[str, Any], limit: int) -> dict[str, Any]:
    if len(d) <= limit:
        return d
    keys = list(d.keys())[-limit:]
    return {k: d[k] for k in keys}


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    """Persist recon state with deterministic formatting for clean git diffs."""
    path.parent.mkdir(parents=True, exist_ok=True)

    # Bound collections deterministically
    for list_key, limit in (
        ("seen_hacks", 1000),
        ("seen_verified_contracts", 5000),
        ("seen_source_hashes", 5000),
        ("expired_unverified", 500),
    ):
        lst = state.get(list_key)
        if isinstance(lst, list) and len(lst) > limit:
            state[list_key] = lst[-limit:]

    for dict_key, limit in (
        ("seen_upgrades_map", 10000),
        ("watched_proxies", 2000),
        ("timelock_ops", 2000),
        ("metamorphic_watchlist", 1000),
        ("code_hashes", 5000),
        ("stale_marked", 2000),
    ):
        d = state.get(dict_key)
        if isinstance(d, dict):
            state[dict_key] = _cap_dict(d, limit)

    with path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
