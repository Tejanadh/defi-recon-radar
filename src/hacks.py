"""Recent exploit contagion feed powered by DeFiLlama /hacks."""

from __future__ import annotations

import time
from typing import Any

import requests

from src.config import (
    CONTAGION_CHAINS,
    CONTAGION_MIN_LOSS_USD,
    DEFILLAMA_HACKS_URL,
    HACKS_LOOKBACK_DAYS,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
)

_CHAIN_ALIASES: dict[str, set[str]] = {
    "bsc": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
    "binance": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
    "bnb chain": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
    "bnb smart chain": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
    "binance smart chain": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
    "bnb": {"bsc", "binance", "bnb chain", "bnb smart chain", "binance smart chain", "bnb"},
}

_EXCLUDED_CONTAGION_VECTORS = {
    "key compromise",
    "frontend & infrastructure",
}


def _chain_matches_contagion(chain_name: str, allowed_chains: set[str]) -> bool:
    norm = chain_name.strip().lower()
    if not norm:
        return False
    allowed_lower = {c.strip().lower() for c in allowed_chains}
    if norm in allowed_lower:
        return True
    aliases = _CHAIN_ALIASES.get(norm)
    return bool(aliases and (aliases & allowed_lower))


def is_contagion_alert_eligible(hack: dict[str, Any]) -> bool:
    """
    Return True only if an exploit passes contagion chain, vector, and loss filters:
    - At least one chain matches CONTAGION_CHAINS (case-insensitive, BSC/Binance/BNB aliases)
    - Vector is not Key Compromise or Frontend & Infrastructure (non-code exploits)
    - Known loss >= CONTAGION_MIN_LOSS_USD (or Undisclosed when chain & vector pass)
    """
    chains = hack.get("chains") or []
    if isinstance(chains, str):
        chains = [chains]
    if not any(_chain_matches_contagion(str(c), CONTAGION_CHAINS) for c in chains):
        return False

    classification = str(hack.get("classification") or "").strip().lower()
    technique = str(hack.get("technique") or "").strip().lower()
    if (
        classification in _EXCLUDED_CONTAGION_VECTORS
        or "key compromise" in classification
        or "frontend" in classification
        or "private key" in technique
        or "supply chain" in technique
    ):
        return False

    raw_amt = hack.get("amount_usd")
    try:
        amount_usd = float(raw_amt) if raw_amt is not None else 0.0
    except (TypeError, ValueError):
        amount_usd = 0.0

    # Undisclosed loss (<= 0): keep only because chain & vector already passed above
    if amount_usd <= 0:
        return True

    return amount_usd >= CONTAGION_MIN_LOSS_USD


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
        norm_name = " ".join(name.lower().split())
        hack_id = f"{norm_name}:{hack_ts}"
        day_key = f"{norm_name}:{hack_ts // 86400}"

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

        if (
            is_contagion_alert_eligible(record)
            and hack_id not in seen_hacks
            and day_key not in seen_hacks
        ):
            new_hacks.append(record)
            seen_hacks.add(hack_id)
            seen_hacks.add(day_key)
            state.setdefault("seen_hacks", []).append(hack_id)
            state["seen_hacks"].append(day_key)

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
