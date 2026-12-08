"""Fresh launch & rapid TVL inflow discovery via DeFiLlama /protocols (stateless change_1h/change_1d)."""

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
    SURGE_1D_PCT,
    SURGE_1H_PCT,
    SURGE_COOLDOWN_HOURS,
    SURGE_MAX_TVL_USD,
    SURGE_MIN_TVL_USD,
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
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", handle or ""):
        return ""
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


def _safe_float(val: Any) -> float | None:
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def evaluate_protocols_payload(
    protocols: list[dict[str, Any]],
    state: dict[str, Any],
    now: int | None = None,
) -> list[dict[str, Any]]:
    """
    Evaluate a DeFiLlama /protocols payload for:
      1. Fresh launches listed in last 72h with $200k <= TVL <= $30M
      2. Rapid TVL surges using DeFiLlama's own change_1d (>= 35%) or change_1h (>= 15%)
    """
    now_ts = now or int(time.time())
    fresh_cutoff_ts = now_ts - (FRESH_MAX_AGE_HOURS * 3600)
    surge_cooldown_sec = SURGE_COOLDOWN_HOURS * 3600

    seen_slugs: set[str] = set(state.get("seen_slugs", []))
    surge_last_alert: dict[str, int] = state.setdefault("tvl_surge_last_alert", {})
    alerts: list[dict[str, Any]] = []

    for proto in protocols:
        if not isinstance(proto, dict):
            continue

        slug = str(proto.get("slug") or "").strip()
        if not slug:
            continue

        tvl = _safe_float(proto.get("tvl"))
        if tvl is None:
            continue

        matched_chains = _extract_target_chains(proto)
        if not matched_chains:
            continue

        name = str(proto.get("name") or slug).strip()
        category = str(proto.get("category") or "Unknown").strip()
        if category.lower() in {"cex", "chain"}:
            continue
        url = str(proto.get("url") or "").strip()
        twitter = _normalize_twitter(proto.get("twitter"))
        llama_url = f"https://defillama.com/protocol/{slug}"
        listed_at = _normalize_timestamp(proto.get("listedAt"))
        evm_target = _extract_evm_target(proto, matched_chains)

        # 1. Fresh Launch Check
        is_fresh = (
            listed_at is not None
            and fresh_cutoff_ts <= listed_at <= now_ts + 3600
            and FRESH_MIN_TVL_USD <= tvl <= FRESH_MAX_TVL_USD
            and slug not in seen_slugs
        )
        if is_fresh:
            seen_slugs.add(slug)
            state.setdefault("seen_slugs", []).append(slug)
            alerts.append(
                {
                    "alert_type": "FRESH_LAUNCH",
                    "dedupe_key": f"llama_fresh:{slug}",
                    "slug": slug,
                    "name": name,
                    "tvl": tvl,
                    "change_1h": _safe_float(proto.get("change_1h")),
                    "change_1d": _safe_float(proto.get("change_1d")),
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

        # 2. Rapid TVL Inflow Check using DeFiLlama change_1h / change_1d
        c1h = _safe_float(proto.get("change_1h"))
        c1d = _safe_float(proto.get("change_1d"))
        last_surge_ts = int(surge_last_alert.get(slug, 0) or 0)
        in_cooldown = (now_ts - last_surge_ts) < surge_cooldown_sec

        surged = (c1d is not None and c1d >= SURGE_1D_PCT) or (
            c1h is not None and c1h >= SURGE_1H_PCT
        )

        if (
            not is_fresh
            and not in_cooldown
            and surged
            and SURGE_MIN_TVL_USD <= tvl <= SURGE_MAX_TVL_USD
        ):
            surge_last_alert[slug] = now_ts
            alerts.append(
                {
                    "alert_type": "TVL_SURGE",
                    "dedupe_key": f"llama_surge:{slug}:{now_ts // surge_cooldown_sec}",
                    "slug": slug,
                    "name": name,
                    "tvl": tvl,
                    "change_1h": c1h,
                    "change_1d": c1d,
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

    return alerts


def fetch_protocols_list() -> list[dict[str, Any]]:
    resp = requests.get(DEFILLAMA_PROTOCOLS_URL, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    payload = resp.json()
    return payload if isinstance(payload, list) else []


def scan_protocols(
    state: dict[str, Any],
    now: int | None = None,
    protocols: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    data = protocols if protocols is not None else fetch_protocols_list()
    return evaluate_protocols_payload(data, state, now=now)
