"""Verified Solidity source retrieval (Sourcify v2, Etherscan V2, Blockscout v2) + 4byte lookup."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from src.config import (
    ETHERSCAN_API_KEY,
    ETHERSCAN_V2_URL,
    EVM_CHAINS,
    FOURBYTE_LOOKUP_URL,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    SOURCIFY_V2_CONTRACT_URL,
    SOURCIFY_V2_RECENT_URL,
)


@dataclass
class SourceFetchResult:
    files: dict[str, str] = field(default_factory=dict)
    provider: str = ""
    status: str = "not_verified"  # "found" | "not_verified" | "blocked" | "outage"
    match_quality: str = ""  # "exact" | "partial" | ""
    resolved_impl: str = ""
    proxy_flag: str = ""
    error: str = ""


def _looks_like_cloudflare_html(resp: requests.Response) -> bool:
    ctype = (resp.headers.get("content-type") or "").lower()
    body = resp.text[:400].lower()
    if "text/html" in ctype or body.lstrip().startswith("<!doctype") or body.lstrip().startswith("<html"):
        return True
    if "just a moment" in body or "cf-browser-verification" in body or "cloudflare" in body:
        return True
    return False


def fetch_sourcify_v2(chain_id: int, address: str) -> SourceFetchResult:
    """Fetch verified Solidity sources via Sourcify v2 API."""
    url = SOURCIFY_V2_CONTRACT_URL.format(chain_id=chain_id, address=address)
    last_err = ""
    for attempt in range(2):
        try:
            resp = requests.get(
                url,
                params={"fields": "sources"},
                headers=HTTP_HEADERS,
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code == 404:
                return SourceFetchResult(provider="sourcify_v2", status="not_verified")
            if resp.status_code in {403, 429} or resp.status_code >= 500:
                last_err = f"HTTP {resp.status_code}"
                if attempt == 0:
                    time.sleep(0.8)
                    continue
                return SourceFetchResult(provider="sourcify_v2", status="outage", error=last_err)
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError) as exc:
            last_err = str(exc)
            if attempt == 0:
                time.sleep(0.6)
                continue
            return SourceFetchResult(provider="sourcify_v2", status="outage", error=last_err)

        sources = payload.get("sources") if isinstance(payload, dict) else None
        if not isinstance(sources, dict) or not sources:
            return SourceFetchResult(provider="sourcify_v2", status="not_verified")

        sol_files: dict[str, str] = {}
        for path, meta in sources.items():
            if not isinstance(meta, dict):
                continue
            content = meta.get("content")
            if isinstance(content, str) and (path.endswith(".sol") or content.strip()):
                sol_files[str(path).lstrip("/")] = content

        if not sol_files:
            return SourceFetchResult(provider="sourcify_v2", status="not_verified")

        raw_match = str(payload.get("runtimeMatch") or payload.get("match") or "").lower()
        quality = "partial" if "partial" in raw_match else ("exact" if raw_match else "")
        return SourceFetchResult(
            files=sol_files,
            provider="sourcify_v2",
            status="found",
            match_quality=quality,
        )

    return SourceFetchResult(provider="sourcify_v2", status="outage", error=last_err)


def fetch_etherscan_v2(chain_id: int, address: str) -> SourceFetchResult:
    """Fetch verified Solidity sources + proxy metadata via unified Etherscan V2 API."""
    if not ETHERSCAN_API_KEY:
        return SourceFetchResult(provider="etherscan_v2", status="not_verified")

    params = {
        "chainid": chain_id,
        "module": "contract",
        "action": "getsourcecode",
        "address": address,
        "apikey": ETHERSCAN_API_KEY,
    }
    for attempt in range(2):
        try:
            resp = requests.get(ETHERSCAN_V2_URL, params=params, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == 0:
                    time.sleep(1.2)
                    continue
                return SourceFetchResult(provider="etherscan_v2", status="outage", error=f"HTTP {resp.status_code}")
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError) as exc:
            if attempt == 0:
                time.sleep(0.8)
                continue
            return SourceFetchResult(provider="etherscan_v2", status="outage", error=str(exc))

        msg = str(payload.get("message") or "")
        result = payload.get("result")
        if isinstance(result, str) and "rate limit" in result.lower():
            if attempt == 0:
                time.sleep(1.2)
                continue
            return SourceFetchResult(provider="etherscan_v2", status="outage", error=result)

        if not isinstance(result, list) or not result or not isinstance(result[0], dict):
            return SourceFetchResult(provider="etherscan_v2", status="not_verified", error=msg)

        entry = result[0]
        proxy_flag = str(entry.get("Proxy") or "").strip()
        resolved_impl = str(entry.get("Implementation") or "").strip().lower()
        raw_source = str(entry.get("SourceCode") or "").strip()
        if not raw_source:
            return SourceFetchResult(
                provider="etherscan_v2",
                status="not_verified",
                resolved_impl=resolved_impl,
                proxy_flag=proxy_flag,
            )

        contract_name = str(entry.get("ContractName") or "Contract").strip() or "Contract"
        if raw_source.startswith("{{") and raw_source.endswith("}}"):
            raw_source = raw_source[1:-1]

        if raw_source.startswith("{"):
            try:
                parsed = json.loads(raw_source)
                sources = parsed.get("sources") if isinstance(parsed, dict) else None
                if isinstance(sources, dict):
                    sol_files: dict[str, str] = {}
                    for path, meta in sources.items():
                        if isinstance(meta, dict) and isinstance(meta.get("content"), str):
                            if path.endswith(".sol"):
                                sol_files[path.lstrip("/")] = meta["content"]
                    if sol_files:
                        return SourceFetchResult(
                            files=sol_files,
                            provider="etherscan_v2",
                            status="found",
                            match_quality="exact",
                            resolved_impl=resolved_impl,
                            proxy_flag=proxy_flag,
                        )
            except ValueError:
                pass

        return SourceFetchResult(
            files={f"{contract_name}.sol": raw_source},
            provider="etherscan_v2",
            status="found",
            match_quality="exact",
            resolved_impl=resolved_impl,
            proxy_flag=proxy_flag,
        )

    return SourceFetchResult(provider="etherscan_v2", status="outage", error="max retries")


def fetch_blockscout_v2(chain_id: int, address: str) -> SourceFetchResult:
    """Fetch verified Solidity sources from Blockscout v2 where available without Cloudflare block."""
    chain = EVM_CHAINS.get(chain_id)
    if not chain or not chain.blockscout_api_base:
        return SourceFetchResult(provider="blockscout_v2", status="not_verified")

    url = f"{chain.blockscout_api_base}/smart-contracts/{address}"
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        if resp.status_code == 403 or _looks_like_cloudflare_html(resp):
            return SourceFetchResult(
                provider="blockscout_v2",
                status="blocked",
                error=f"Blocked/HTML challenge (HTTP {resp.status_code})",
            )
        if resp.status_code == 404:
            return SourceFetchResult(provider="blockscout_v2", status="not_verified")
        if resp.status_code == 429 or resp.status_code >= 500:
            return SourceFetchResult(provider="blockscout_v2", status="outage", error=f"HTTP {resp.status_code}")
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        return SourceFetchResult(provider="blockscout_v2", status="outage", error=str(exc))

    if not isinstance(data, dict) or not data.get("is_verified"):
        return SourceFetchResult(provider="blockscout_v2", status="not_verified")

    sol_files: dict[str, str] = {}
    main_path = str(data.get("file_path") or f"{data.get('name') or 'Contract'}.sol").lstrip("/")
    main_src = data.get("source_code")
    if isinstance(main_src, str) and main_src.strip():
        sol_files[main_path] = main_src

    additional = data.get("additional_sources") or []
    if isinstance(additional, list):
        for item in additional:
            if not isinstance(item, dict):
                continue
            fpath = str(item.get("file_path") or "").lstrip("/")
            fsrc = item.get("source_code")
            if fpath.endswith(".sol") and isinstance(fsrc, str) and fsrc.strip():
                sol_files[fpath] = fsrc

    if not sol_files:
        return SourceFetchResult(provider="blockscout_v2", status="not_verified")

    quality = "partial" if data.get("is_partially_verified") else "exact"
    return SourceFetchResult(
        files=sol_files,
        provider="blockscout_v2",
        status="found",
        match_quality=quality,
    )


def fetch_verified_sources_detailed(chain_id: int, address: str) -> SourceFetchResult:
    """Try Sourcify v2 -> Etherscan V2 -> Blockscout v2, distinguishing outage/blocked from 404."""
    saw_outage: SourceFetchResult | None = None
    for fetcher in (fetch_sourcify_v2, fetch_etherscan_v2, fetch_blockscout_v2):
        res = fetcher(chain_id, address)
        if res.status == "found":
            return res
        if res.status in {"outage", "blocked"} and saw_outage is None:
            saw_outage = res

    if saw_outage is not None:
        return saw_outage
    return SourceFetchResult(status="not_verified")


def fetch_recent_sourcify_contracts(
    chain_id: int,
    after_match_id: str | None = None,
    limit: int = 100,
) -> tuple[list[dict[str, Any]], str | None, str]:
    """
    Poll Sourcify v2 recent verified contracts feed.
    Returns (items, newest_match_id, error_str).
    """
    params: dict[str, Any] = {"limit": min(100, max(1, limit)), "sort": "desc"}
    if after_match_id:
        params["afterMatchId"] = after_match_id

    url = SOURCIFY_V2_RECENT_URL.format(chain_id=chain_id)
    try:
        resp = requests.get(url, params=params, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError) as exc:
        return [], after_match_id, str(exc)

    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return [], after_match_id, ""

    newest_id = after_match_id
    if results and isinstance(results[0], dict) and results[0].get("matchId") is not None:
        newest_id = str(results[0]["matchId"])
    return results, newest_id, ""


def lookup_4byte_signatures(selectors: list[str]) -> dict[str, str]:
    """Resolve 4-byte selectors via Sourcify signature database, degrading gracefully."""
    if not selectors:
        return {}
    clean = [s.lower() for s in selectors[:30]]
    try:
        resp = requests.get(
            FOURBYTE_LOOKUP_URL,
            params={"function": ",".join(clean)},
            headers=HTTP_HEADERS,
            timeout=10,
        )
        if resp.status_code != 200:
            return {}
        data = resp.json()
    except (requests.RequestException, ValueError):
        return {}

    mapping: dict[str, str] = {}
    func_map = (data.get("result") or {}).get("function") if isinstance(data, dict) else None
    if isinstance(func_map, dict):
        for sel, entries in func_map.items():
            if isinstance(entries, list) and entries and isinstance(entries[0], dict):
                name = str(entries[0].get("name") or "").strip()
                if name:
                    mapping[sel.lower()] = name
    return mapping


# Backwards-compatible wrappers
def fetch_sourcify_sources(chain_id: int, address: str) -> dict[str, str]:
    return fetch_sourcify_v2(chain_id, address).files


def fetch_etherscan_v2_sources(chain_id: int, address: str) -> dict[str, str]:
    return fetch_etherscan_v2(chain_id, address).files


def fetch_blockscout_sources(chain_id: int, address: str) -> dict[str, str]:
    return fetch_blockscout_v2(chain_id, address).files


def fetch_verified_sources(chain_id: int, address: str) -> dict[str, str]:
    return fetch_verified_sources_detailed(chain_id, address).files
