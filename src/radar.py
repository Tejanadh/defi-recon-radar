"""Fresh launch & rapid TVL inflow discovery via DeFiLlama /protocols."""

from __future__ import annotations

import re
import time
from typing import Any

import requests

from src.config import (
    DEFILLAMA_PROTOCOLS_URL,
    FRESH_MAX_AGE_HOURS,
    FRESH_MAX_TVL_USD,
    FRESH_MIN_TVL_USD,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    LLAMA_CHAIN_TO_ID,
    SNAPSHOT_MIN_TVL_USD,
    SURGE_COOLDOWN_HOURS,
    SURGE_MAX_TVL_USD,
    SURGE_MIN_TVL_USD,
    SURGE_PCT_THRESHOLD,
    TARGET_CHAINS,
)

EVM_ADDR_RE = re.compile(r"0x[a-fA-F0-9]{40}")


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


def _normalize_twitter(raw_twitter: Any) -> str:
    if not raw_twitter or not isinstance(raw_twitter, str):
        return ""
    handle = raw_twitter.strip()
    handle = re.sub(r"^https?://(www\.)?(twitter\.com|x\.com)/", "", handle, flags=re.IGNORECASE)
    handle = handle.strip("/@").split("?")[0].split("/")[0]
    return handle


def _extract_target_chains(proto: dict[str, Any]) -> list[str]:
    chains_raw = proto.get("chains")
    if isinstance(chains_raw, list) and chains_raw:
        chains = [str(c).strip() for c in chains_raw if c]
    elif proto.get("chain"):
        chains = [str(proto["chain"]).strip()]
    else:
        chains = []

    return [c for c in chains if c.lower() in TARGET_CHAINS]


def _extract_evm_target(proto: dict[str, Any], matched_chains: list[str]) -> tuple[int, str] | None:
    """Extract (chain_id, address) from DeFiLlama's optional address field."""
    raw_addr = str(proto.get("address") or "").strip()
    if not raw_addr:
        return None

    addr_match = EVM_ADDR_RE.search(raw_addr)
    if not addr_match:
        return None
    address = addr_match.group(0)

    if ":" in raw_addr:
        prefix = raw_addr.split(":", 1)[0].strip().lower()
        if prefix in LLAMA_CHAIN_TO_ID:
            return LLAMA_CHAIN_TO_ID[prefix], address

    for chain in matched_chains:
        cid = LLAMA_CHAIN_TO_ID.get(chain.lower())
        if cid:
            return cid, address
    return None


def scan_protocols(state: dict[str, Any], now: int | None = None) -> list[dict[str, Any]]:
    """
    Poll DeFiLlama /protocols and detect:
      1. Fresh launches listed in last 72h with $200k <= TVL <= $30M
      2. Rapid TVL inflows ($300k–$40M TVL) jumping >= 35% since previous run (with cooldown)
    """
    now_ts = now or int(time.time())
    fresh_cutoff_ts = now_ts - (FRESH_MAX_AGE_HOURS * 3600)
    surge_cooldown_sec = SURGE_COOLDOWN_HOURS * 3600

    resp = requests.get(DEFILLAMA_PROTOCOLS_URL, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    protocols = resp.json()
    if not isinstance(protocols, list):
        return []

    seen_slugs: set[str] = set(state.get("seen_slugs", []))
    snapshots: dict[str, dict[str, Any]] = state.setdefault("tvl_snapshots", {})
    surge_last_alert: dict[str, int] = state.setdefault("tvl_surge_last_alert", {})
    alerts: list[dict[str, Any]] = []

    for proto in protocols:
        if not isinstance(proto, dict):
            continue

        slug = str(proto.get("slug") or "").strip()
        if not slug:
            continue

        raw_tvl = proto.get("tvl")
        try:
            tvl = float(raw_tvl) if raw_tvl is not None else 0.0
        except (TypeError, ValueError):
            continue

        matched_chains = _extract_target_chains(proto)
        if not matched_chains:
            continue

        name = str(proto.get("name") or slug).strip()
        category = str(proto.get("category") or "Unknown").strip()
        url = str(proto.get("url") or "").strip()
        twitter = _normalize_twitter(proto.get("twitter"))
        llama_url = f"https://defillama.com/protocol/{slug}"
        listed_at = _normalize_timestamp(proto.get("listedAt"))
        evm_target = _extract_evm_target(proto, matched_chains)

        # 1. Fresh Launch Check
        is_fresh = (
            listed_at is not None
            and listed_at >= fresh_cutoff_ts
            and listed_at <= now_ts + 3600
            and FRESH_MIN_TVL_USD <= tvl <= FRESH_MAX_TVL_USD
            and slug not in seen_slugs
        )
        if is_fresh:
            seen_slugs.add(slug)
            state.setdefault("seen_slugs", []).append(slug)
            alerts.append(
                {
                    "alert_type": "FRESH_LAUNCH",
                    "slug": slug,
                    "name": name,
                    "tvl": tvl,
                    "prev_tvl": None,
                    "pct_change": None,
                    "listed_at": listed_at,
                    "age_hours": max(0.0, (now_ts - listed_at) / 3600.0),
                    "chains": matched_chains,
                    "category": category,
                    "url": url,
                    "twitter": twitter,
                    "llama_url": llama_url,
                    "evm_target": evm_target,
                }
            )

        # 2. Rapid TVL Inflow Check (with cooldown to prevent oscillation spam)
        prev_entry = snapshots.get(slug)
        if isinstance(prev_entry, dict):
            try:
                prev_tvl = float(prev_entry.get("tvl", 0.0))
            except (TypeError, ValueError):
                prev_tvl = 0.0
        else:
            prev_tvl = 0.0

        last_surge_ts = int(surge_last_alert.get(slug, 0) or 0)
        in_cooldown = (now_ts - last_surge_ts) < surge_cooldown_sec

        if (
            not is_fresh
            and not in_cooldown
            and prev_tvl > 0
            and SURGE_MIN_TVL_USD <= tvl <= SURGE_MAX_TVL_USD
        ):
            pct_change = (tvl - prev_tvl) / prev_tvl
            if pct_change >= SURGE_PCT_THRESHOLD:
                surge_last_alert[slug] = now_ts
                alerts.append(
                    {
                        "alert_type": "TVL_SURGE",
                        "slug": slug,
                        "name": name,
                        "tvl": tvl,
                        "prev_tvl": prev_tvl,
                        "pct_change": pct_change,
                        "listed_at": listed_at,
                        "age_hours": ((now_ts - listed_at) / 3600.0) if listed_at else None,
                        "chains": matched_chains,
                        "category": category,
                        "url": url,
                        "twitter": twitter,
                        "llama_url": llama_url,
                        "evm_target": evm_target,
                    }
                )

        # Update TVL snapshot for next 15-min cycle
        if tvl >= SNAPSHOT_MIN_TVL_USD:
            snapshots[slug] = {"tvl": round(tvl, 2), "ts": now_ts}
        elif slug in snapshots:
            snapshots.pop(slug, None)

    return alerts
