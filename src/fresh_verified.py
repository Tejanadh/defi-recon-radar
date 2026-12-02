"""Early-bird scanner for freshly verified Solidity contracts via Blockscout v2 & Sourcify v2."""

from __future__ import annotations

from typing import Any

import requests

from src.config import (
    EVM_CHAINS,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    MAX_FRESH_VERIFIED_PER_CHAIN,
    MIN_SIGNAL_SCORE_FRESH,
    ChainConfig,
)
from src.filters import (
    compute_source_hash,
    count_custom_loc,
    is_token_spam,
    score_solidity_risk,
)
from src.proxy_diff import fetch_blockscout_sources, fetch_sourcify_sources

SOURCIFY_V2_RECENT_URL = "https://sourcify.dev/server/v2/contracts/{chain_id}"


def _fetch_recent_candidates(chain: ChainConfig) -> list[tuple[str, str, str]]:
    """
    Return list of (address, name, source_origin) from Blockscout v2 (if accessible)
    or Sourcify v2 recent verified contracts feed.
    """
    candidates: list[tuple[str, str, str]] = []

    if chain.blockscout_api_base:
        try:
            resp = requests.get(
                f"{chain.blockscout_api_base}/smart-contracts",
                headers=HTTP_HEADERS,
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code == 200:
                items = (resp.json() or {}).get("items") or []
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    addr_info = item.get("address") or {}
                    if isinstance(addr_info, dict):
                        addr = str(addr_info.get("hash") or "").lower()
                        name = str(addr_info.get("name") or item.get("name") or "Contract").strip()
                    else:
                        addr = str(addr_info).lower()
                        name = str(item.get("name") or "Contract").strip()
                    if addr.startswith("0x") and len(addr) == 42:
                        candidates.append((addr, name, "blockscout"))
        except Exception:
            pass

    if not candidates:
        try:
            resp = requests.get(
                SOURCIFY_V2_RECENT_URL.format(chain_id=chain.chain_id),
                params={"limit": 25, "sort": "desc"},
                headers=HTTP_HEADERS,
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code == 200:
                results = (resp.json() or {}).get("results") or []
                for item in results:
                    if not isinstance(item, dict):
                        continue
                    addr = str(item.get("address") or "").lower()
                    if addr.startswith("0x") and len(addr) == 42:
                        candidates.append((addr, "SourcifyContract", "sourcify"))
        except Exception:
            pass

    return candidates


def _scan_chain_fresh_verified(chain: ChainConfig, state: dict[str, Any]) -> list[dict[str, Any]]:
    candidates = _fetch_recent_candidates(chain)
    if not candidates:
        return []

    seen_contracts: set[str] = set(state.get("seen_verified_contracts", []))
    seen_hashes: set[str] = set(state.get("seen_source_hashes", []))
    findings: list[dict[str, Any]] = []

    for address, name, origin in candidates:
        if len(findings) >= MAX_FRESH_VERIFIED_PER_CHAIN:
            break

        key = f"{chain.chain_id}:{address}"
        if key in seen_contracts:
            continue

        seen_contracts.add(key)
        state.setdefault("seen_verified_contracts", []).append(key)

        sol_files = (
            fetch_blockscout_sources(chain.chain_id, address)
            if origin == "blockscout"
            else fetch_sourcify_sources(chain.chain_id, address)
        )
        if not sol_files:
            continue

        skip, _reason = is_token_spam(name, sol_files)
        if skip:
            continue

        src_hash = compute_source_hash(sol_files)
        if src_hash in seen_hashes:
            continue

        signal_score, risk_signals = score_solidity_risk(sol_files)
        if signal_score < MIN_SIGNAL_SCORE_FRESH:
            continue

        seen_hashes.add(src_hash)
        state.setdefault("seen_source_hashes", []).append(src_hash)

        findings.append(
            {
                "chain_id": chain.chain_id,
                "chain_name": chain.name,
                "rpc_url": chain.rpc_url,
                "address": address,
                "name": name,
                "deth_url": chain.deth_url_template.format(address=address),
                "explorer_url": chain.explorer_url_template.format(address=address),
                "sources": sol_files,
                "custom_loc": count_custom_loc(sol_files),
                "signal_score": signal_score,
                "risk_signals": risk_signals,
                "source_hash": src_hash,
            }
        )

    return findings


def scan_fresh_verified(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Poll Blockscout v2 / Sourcify v2 across EVM chains for high-signal newly verified contracts."""
    all_findings: list[dict[str, Any]] = []
    for chain in EVM_CHAINS.values():
        try:
            all_findings.extend(_scan_chain_fresh_verified(chain, state))
        except Exception as exc:
            print(f"[fresh_verified] Warning: failed scanning {chain.name}: {exc}")
    return all_findings
