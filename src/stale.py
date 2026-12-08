"""Daily stale-target pass for Tron, Ethereum, and BSC.

A protocol is stale when its core implementation is unchanged for at least
nine months and TVL is still meaningful. Blue chips are skipped unless the
stored implementation hash itself changed. JustLend V1 is seeded.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.config import BASE_DIR

STALE_MIN_TVL_USD = 10_000_000
STALE_UNCHANGED_SEC = 9 * 30 * 86400
STALE_CHAINS = {"tron", "ethereum", "bsc", "binance", "bnb"}
SEED_PATH = BASE_DIR / "data" / "stale_seed.json"

# Skipped unless the implementation hash stored from an earlier day changes.
BLUE_CHIP_SLUGS = {
    "uniswap",
    "uniswap-v2",
    "uniswap-v3",
    "aave",
    "aave-v2",
    "aave-v3",
    "compound-finance",
    "compound-v3",
    "curve-dex",
    "curve-finance",
    "lido",
    "maker",
    "makerdao",
    "sky",
    "eigenlayer",
    "pancakeswap",
    "pancakeswap-amm",
    "rocket-pool",
    "convex-finance",
    "yearn-finance",
    "balancer-v2",
    "morpho",
    "spark",
    "ethena",
}


def load_seed(path: Any = SEED_PATH) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    rows = payload.get("protocols") if isinstance(payload, dict) else payload
    return [row for row in rows or [] if isinstance(row, dict)]


def _chain_ok(proto: dict[str, Any]) -> bool:
    chains = proto.get("chains") or []
    if isinstance(chains, str):
        chains = [chains]
    if not chains and proto.get("chain"):
        chains = [proto["chain"]]
    return any(str(c).strip().lower() in STALE_CHAINS for c in chains)


def _parse_day(value: str) -> int | None:
    try:
        dt = datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(dt.timestamp())


def _tvl(proto: dict[str, Any]) -> float:
    try:
        return float(proto.get("tvl") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def scan_stale(
    protocols: list[dict[str, Any]],
    state: dict[str, Any],
    now: int,
    seed: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Mark stale protocols and return new review hints.

    `state["code_hashes"][slug]` is `{hash, since, address}`. A changed hash
    resets `since` and, for a blue chip, emits an implementation-changed hint
    instead of a stale hint.
    """
    seed_rows = load_seed() if seed is None else seed
    by_slug: dict[str, dict[str, Any]] = {}
    for proto in protocols:
        if isinstance(proto, dict) and proto.get("slug"):
            by_slug[str(proto["slug"])] = proto

    hashes: dict[str, Any] = state.setdefault("code_hashes", {})
    marked: dict[str, Any] = state.setdefault("stale_marked", {})
    hints: list[dict[str, Any]] = []

    candidates: dict[str, dict[str, Any]] = {}
    for row in seed_rows:
        slug = str(row.get("slug") or "").strip()
        if not slug:
            continue
        proto = by_slug.get(slug, {})
        candidates[slug] = {**row, **{k: v for k, v in proto.items() if v not in (None, "", [])}, "seed": row}

    for slug, proto in by_slug.items():
        if slug in candidates or not _chain_ok(proto):
            continue
        if _tvl(proto) < STALE_MIN_TVL_USD:
            continue
        candidates[slug] = proto

    for slug, proto in candidates.items():
        if not _chain_ok(proto) and not proto.get("seed"):
            continue
        tvl = _tvl(proto)
        if tvl < STALE_MIN_TVL_USD:
            continue
        seed_row = proto.get("seed") if isinstance(proto.get("seed"), dict) else {}
        code_hash = str(proto.get("code_hash") or seed_row.get("code_hash") or "")
        address = str(proto.get("address") or seed_row.get("address") or "")
        prev = hashes.get(slug) if isinstance(hashes.get(slug), dict) else {}
        prev_hash = str(prev.get("hash") or "")
        prev_since = int(prev.get("since") or 0)
        blue = slug in BLUE_CHIP_SLUGS or bool(seed_row.get("blue_chip"))

        if code_hash and prev_hash and code_hash != prev_hash:
            hashes[slug] = {"hash": code_hash, "since": now, "address": address}
            marked.pop(slug, None)
            if blue:
                hints.append(
                    {
                        "alert_type": "IMPL_CHANGED",
                        "dedupe_key": f"stale-changed:{slug}:{code_hash}",
                        "name": proto.get("name") or slug,
                        "slug": slug,
                        "chain": (proto.get("chains") or [proto.get("chain") or ""])[0]
                        if isinstance(proto.get("chains"), list) and proto.get("chains")
                        else proto.get("chain") or seed_row.get("chain") or "",
                        "tvl": tvl,
                        "usd_value": tvl,
                        "address": address,
                        "core": seed_row.get("core") or "",
                        "freshness": "fresh",
                        "note": "Blue chip skipped for staleness, but the core implementation hash changed.",
                        "unchanged_since": "",
                    }
                )
            continue

        if code_hash and not prev_hash:
            since = prev_since
            if not since:
                since = _parse_day(str(seed_row.get("unchanged_since") or "")) or now
            hashes[slug] = {"hash": code_hash, "since": since, "address": address}
            prev_since = since
        elif not prev_since:
            prev_since = _parse_day(str(seed_row.get("unchanged_since") or "")) or 0
            if code_hash:
                hashes[slug] = {"hash": code_hash, "since": prev_since or now, "address": address}

        if blue:
            continue
        if not prev_since or now - prev_since < STALE_UNCHANGED_SEC:
            continue
        if slug in marked:
            continue
        since_day = datetime.fromtimestamp(prev_since, tz=timezone.utc).strftime("%Y-%m-%d")
        note = str(seed_row.get("notes") or "")
        if seed_row.get("unchanged_since_is_seed_assumption"):
            note = (note + " " if note else "") + "Unchanged-since date is a seed assumption until a new hash is observed."
        hint = {
            "alert_type": "STALE_TARGET",
            "dedupe_key": f"stale:{slug}",
            "name": proto.get("name") or seed_row.get("name") or slug,
            "slug": slug,
            "chain": seed_row.get("chain")
            or (
                proto.get("chains")[0]
                if isinstance(proto.get("chains"), list) and proto.get("chains")
                else proto.get("chain")
                or ""
            ),
            "tvl": tvl,
            "usd_value": tvl,
            "address": address,
            "core": seed_row.get("core") or "",
            "implementation": seed_row.get("implementation") or "",
            "unchanged_since": since_day,
            "freshness": "stale",
            "note": note.strip(),
            "review_hint": True,
        }
        marked[slug] = since_day
        hints.append(hint)

    return hints
