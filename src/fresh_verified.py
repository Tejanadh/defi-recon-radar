"""Early-bird scanner for freshly verified Solidity contracts via Sourcify v2 recent feed."""

from __future__ import annotations

from typing import Any

from src.config import (
    EVM_CHAINS,
    MAX_FRESH_VERIFIED_PER_CHAIN,
    MIN_SIGNAL_SCORE,
    ChainConfig,
)
from src.diffing import score_whole_source
from src.filters import (
    compute_source_hash,
    count_custom_loc,
    is_token_spam,
)
from src.sources import fetch_recent_sourcify_contracts, fetch_verified_sources_detailed


def _scan_chain_fresh_verified(chain: ChainConfig, state: dict[str, Any]) -> list[dict[str, Any]]:
    cursors: dict[str, str] = state.setdefault("sourcify_match_cursors", {})
    after_id = cursors.get(str(chain.chain_id))

    items, newest_id, err = fetch_recent_sourcify_contracts(
        chain.chain_id,
        after_match_id=after_id,
        limit=100,
    )
    if err or not items:
        return []

    seen_contracts: set[str] = set(state.get("seen_verified_contracts", []))
    seen_hashes: set[str] = set(state.get("seen_source_hashes", []))
    findings: list[dict[str, Any]] = []

    for item in items:
        if len(findings) >= MAX_FRESH_VERIFIED_PER_CHAIN:
            break
        if not isinstance(item, dict):
            continue

        address = str(item.get("address") or "").lower()
        if not address.startswith("0x") or len(address) != 42:
            continue

        key = f"{chain.chain_id}:{address}"
        if key in seen_contracts:
            continue

        res = fetch_verified_sources_detailed(chain.chain_id, address)
        if res.status in {"outage", "blocked"}:
            # Do NOT mark seen on outage/blocked so next run retries
            continue

        # Mark seen only after definitive fetch (found or not_verified)
        seen_contracts.add(key)
        state.setdefault("seen_verified_contracts", []).append(key)

        if res.status != "found" or not res.files:
            continue

        name = str(item.get("name") or next(iter(res.files.keys())).rsplit("/", 1)[-1]).strip()
        skip, _reason = is_token_spam(name, res.files)
        if skip:
            continue

        src_hash = compute_source_hash(res.files)
        if src_hash in seen_hashes:
            continue

        score_res = score_whole_source(res.files, contract_name=name)
        if score_res.score < MIN_SIGNAL_SCORE:
            continue

        seen_hashes.add(src_hash)
        state.setdefault("seen_source_hashes", []).append(src_hash)

        findings.append(
            {
                "alert_type": "FRESH_VERIFIED",
                "dedupe_key": f"fresh_verified:{chain.chain_id}:{address}",
                "chain_id": chain.chain_id,
                "chain_name": chain.name,
                "rpc_url": chain.rpc_url if hasattr(chain, "rpc_url") else chain.rpc_urls[0],
                "address": address,
                "name": name,
                "provider": res.provider,
                "match_quality": res.match_quality,
                "deth_url": chain.deth_url_template.format(address=address),
                "explorer_url": chain.explorer_url_template.format(address=address),
                "sources": res.files,
                "custom_loc": count_custom_loc(res.files),
                "signal_score": score_res.score,
                "risk_signals": score_res.signals,
                "source_hash": src_hash,
            }
        )

    if newest_id:
        cursors[str(chain.chain_id)] = newest_id
    return findings


def scan_fresh_verified(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Poll Sourcify v2 recent contracts across EVM chains for high-signal newly verified code."""
    all_findings: list[dict[str, Any]] = []
    for chain in EVM_CHAINS.values():
        try:
            all_findings.extend(_scan_chain_fresh_verified(chain, state))
        except Exception as exc:
            print(f"[fresh_verified] Warning: failed scanning {chain.name}: {exc}")
    return all_findings
