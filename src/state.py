"""Persistent JSON state management for zero-duplicate alerting."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.config import STATE_FILE

DEFAULT_STATE: dict[str, Any] = {
    "last_scanned_blocks": {},
    "proxy_implementations": {},
    "seen_hacks": [],
    "seen_slugs": [],
    "seen_upgrades": [],
    "seen_verified_contracts": [],
    "seen_source_hashes": [],
    "tvl_snapshots": {},
    "tvl_surge_last_alert": {},
}


def load_state(path: Path = STATE_FILE) -> dict[str, Any]:
    """Load persisted recon state or initialize a clean default structure."""
    if not path.exists():
        return {k: (dict(v) if isinstance(v, dict) else list(v)) for k, v in DEFAULT_STATE.items()}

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
        else:
            state[key] = list(val) if isinstance(val, list) else []
    return state


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> None:
    """Persist recon state with deterministic formatting for clean git commits."""
    path.parent.mkdir(parents=True, exist_ok=True)

    # Bound unbounded event logs while keeping protocol slugs & hacks intact
    if len(state.get("seen_upgrades", [])) > 5000:
        state["seen_upgrades"] = state["seen_upgrades"][-5000:]
    if len(state.get("seen_hacks", [])) > 1000:
        state["seen_hacks"] = state["seen_hacks"][-1000:]
    if len(state.get("seen_verified_contracts", [])) > 5000:
        state["seen_verified_contracts"] = state["seen_verified_contracts"][-5000:]
    if len(state.get("seen_source_hashes", [])) > 5000:
        state["seen_source_hashes"] = state["seen_source_hashes"][-5000:]

    proxy_impls = state.get("proxy_implementations")
    if isinstance(proxy_impls, dict) and len(proxy_impls) > 10000:
        trimmed_keys = list(proxy_impls.keys())[-10000:]
        state["proxy_implementations"] = {k: proxy_impls[k] for k in trimmed_keys}

    with path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
