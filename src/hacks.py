"""Recent exploit contagion feed powered by DeFiLlama /hacks."""

from __future__ import annotations

import time
from typing import Any

import requests

from src.config import DEFILLAMA_HACKS_URL, HACKS_LOOKBACK_DAYS, HTTP_HEADERS, HTTP_TIMEOUT


def _normalize_timestamp(raw_ts: Any) -> int | None:
    if raw_ts is None:
        return None
    try:
        ts = float(raw_ts)
    except (TypeError, ValueError):
        return None
    if ts > 1e12:
        ts /= 1000.0
    return int(ts)


def fetch_recent_hacks(state: dict[str, Any], now: int | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Poll DeFiLlama /hacks for exploits in the last 14 days.

    Returns:
        (new_hacks, all_recent_hacks)
    """
    now_ts = now or int(time.time())
    cutoff_ts = now_ts - (HACKS_LOOKBACK_DAYS * 86400)

    resp = requests.get(DEFILLAMA_HACKS_URL, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, list):
        return [], []

    seen_hacks: set[str] = set(state.get("seen_hacks", []))
    new_hacks: list[dict[str, Any]] = []
    recent_hacks: list[dict[str, Any]] = []

    for item in payload:
        if not isinstance(item, dict):
            continue
        hack_ts = _normalize_timestamp(item.get("date"))
        if hack_ts is None or hack_ts < cutoff_ts:
            continue

        name = str(item.get("name") or "Unknown Protocol").strip()
        amount = item.get("amount")
        try:
            amount_usd = float(amount) if amount is not None else 0.0
        except (TypeError, ValueError):
            amount_usd = 0.0

        chains = item.get("chains") or item.get("chain") or []
        if isinstance(chains, str):
            chains = [chains]
        elif not isinstance(chains, list):
            chains = []

        technique = str(item.get("technique") or "Unknown").strip()
        classification = str(item.get("classification") or "Unknown").strip()
        source_url = str(item.get("source") or "").strip()
        hack_id = f"{name.lower()}:{hack_ts}"

        record = {
            "id": hack_id,
            "name": name,
            "date": hack_ts,
            "amount_usd": amount_usd,
            "chains": [str(c) for c in chains if c],
            "technique": technique,
            "classification": classification,
            "source_url": source_url,
            "target_type": str(item.get("targetType") or "").strip(),
        }
        recent_hacks.append(record)

        if hack_id not in seen_hacks:
            new_hacks.append(record)
            seen_hacks.add(hack_id)
            state.setdefault("seen_hacks", []).append(hack_id)

    recent_hacks.sort(key=lambda x: x["date"], reverse=True)
    new_hacks.sort(key=lambda x: x["date"], reverse=True)
    return new_hacks, recent_hacks


def format_hacks_context(recent_hacks: list[dict[str, Any]], limit: int = 8) -> str:
    """Compact summary of recent hacks for AI contagion pattern matching."""
    if not recent_hacks:
        return "No exploits reported in the last 14 days."
    lines = []
    for h in recent_hacks[:limit]:
        chains = ", ".join(h["chains"]) if h["chains"] else "Multi/Unknown"
        amt = f"${h['amount_usd']:,.0f}" if h["amount_usd"] > 0 else "Undisclosed"
        lines.append(
            f"- {h['name']} ({chains}, {amt}): {h['classification']} / {h['technique']}"
        )
    return "\n".join(lines)
