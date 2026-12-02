"""EIP-1967 Proxy Upgrade watcher and multi-source Solidity diff engine."""

from __future__ import annotations

import difflib
import json
from typing import Any

import requests

from src.config import (
    EIP1967_IMPL_SLOT,
    ETHERSCAN_API_KEY,
    ETHERSCAN_V2_URL,
    EVM_CHAINS,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    MAX_UPGRADES_PER_CHAIN_PER_RUN,
    SOURCIFY_FILES_URL,
    UPGRADED_TOPIC0,
    ZERO_ADDRESS,
    ChainConfig,
)
from src.filters import count_custom_loc, pack_custom_sources_first, score_solidity_risk


def _rpc_call(rpc_url: str, method: str, params: list[Any]) -> Any:
    payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    resp = requests.post(rpc_url, json=payload, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if "error" in data and data["error"]:
        raise RuntimeError(f"RPC error ({method}): {data['error']}")
    return data.get("result")


def _extract_address_from_word(word_hex: str | None) -> str:
    if not word_hex or not isinstance(word_hex, str) or not word_hex.startswith("0x"):
        return ""
    clean = word_hex[2:].lower().zfill(64)
    addr = "0x" + clean[-40:]
    if addr == ZERO_ADDRESS:
        return ""
    return addr


def fetch_sourcify_sources(chain_id: int, address: str) -> dict[str, str]:
    """
    Fetch verified Solidity files from Sourcify for (chain_id, address).
    Returns mapping of file_path -> source_code for .sol files only.
    """
    url = SOURCIFY_FILES_URL.format(chain_id=chain_id, address=address)
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        if resp.status_code == 404:
            return {}
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return {}

    if isinstance(payload, dict):
        files_list = payload.get("files", [])
    elif isinstance(payload, list):
        files_list = payload
    else:
        return {}

    sol_files: dict[str, str] = {}
    for entry in files_list:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "")
        path = str(entry.get("path") or name)
        content = entry.get("content")
        if not isinstance(content, str):
            continue
        if name.endswith(".sol") or path.endswith(".sol"):
            norm_path = path.lstrip("/")
            sol_files[norm_path] = content
    return sol_files


def fetch_etherscan_v2_sources(chain_id: int, address: str) -> dict[str, str]:
    """Fetch verified Solidity files via unified Etherscan V2 API when ETHERSCAN_API_KEY is set."""
    if not ETHERSCAN_API_KEY:
        return {}

    params = {
        "chainid": chain_id,
        "module": "contract",
        "action": "getsourcecode",
        "address": address,
        "apikey": ETHERSCAN_API_KEY,
    }
    try:
        resp = requests.get(ETHERSCAN_V2_URL, params=params, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        resp.raise_for_status()
        payload = resp.json()
    except (requests.RequestException, ValueError):
        return {}

    result = payload.get("result")
    if not isinstance(result, list) or not result:
        return {}

    entry = result[0]
    if not isinstance(entry, dict):
        return {}

    raw_source = str(entry.get("SourceCode") or "").strip()
    if not raw_source:
        return {}

    contract_name = str(entry.get("ContractName") or "Contract").strip() or "Contract"

    # Etherscan Standard-JSON format often wraps JSON in double braces {{ ... }}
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
                    return sol_files
        except ValueError:
            pass

    return {f"{contract_name}.sol": raw_source}


def fetch_blockscout_sources(chain_id: int, address: str) -> dict[str, str]:
    """Fetch verified Solidity files from Blockscout v2 API (free, no key)."""
    chain = EVM_CHAINS.get(chain_id)
    if not chain or not chain.blockscout_api_base:
        return {}

    url = f"{chain.blockscout_api_base}/smart-contracts/{address}"
    try:
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        if resp.status_code == 404:
            return {}
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, ValueError):
        return {}

    if not isinstance(data, dict) or not data.get("is_verified"):
        return {}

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

    return sol_files


def fetch_verified_sources(chain_id: int, address: str) -> dict[str, str]:
    """Fetch verified Solidity sources trying Sourcify -> Etherscan V2 -> Blockscout v2."""
    files = fetch_sourcify_sources(chain_id, address)
    if files:
        return files
    files = fetch_etherscan_v2_sources(chain_id, address)
    if files:
        return files
    return fetch_blockscout_sources(chain_id, address)


def combine_solidity_sources(sol_files: dict[str, str], max_chars: int = 24000) -> str:
    """Concatenate Solidity files with custom protocol files prioritized before libraries."""
    return pack_custom_sources_first(sol_files, max_chars=max_chars)


def compute_solidity_diff(
    old_files: dict[str, str],
    new_files: dict[str, str],
    old_label: str,
    new_label: str,
) -> tuple[str, int, int]:
    """
    Compute unified diff across old vs. new Solidity files.
    Uses exact path matching first, with basename fallback if directory layout shifted.
    Returns (diff_text, added_lines, removed_lines).
    """
    old_by_base: dict[str, str] = {}
    for path in old_files:
        base = path.rsplit("/", 1)[-1]
        old_by_base.setdefault(base, path)

    matched_old_paths: set[str] = set()
    diff_chunks: list[str] = []
    added = 0
    removed = 0

    for new_path in sorted(new_files.keys()):
        old_path = new_path if new_path in old_files else None
        if old_path is None:
            base = new_path.rsplit("/", 1)[-1]
            candidate = old_by_base.get(base)
            if candidate and candidate not in matched_old_paths:
                old_path = candidate

        old_lines = old_files[old_path].splitlines(keepends=True) if old_path else []
        new_lines = new_files[new_path].splitlines(keepends=True)
        if old_path:
            matched_old_paths.add(old_path)

        if old_lines == new_lines:
            continue

        file_diff = list(
            difflib.unified_diff(
                old_lines,
                new_lines,
                fromfile=f"a/{old_path or new_path} ({old_label[:10]})",
                tofile=f"b/{new_path} ({new_label[:10]})",
                n=3,
            )
        )
        if file_diff:
            for line in file_diff:
                if line.startswith("+") and not line.startswith("+++"):
                    added += 1
                elif line.startswith("-") and not line.startswith("---"):
                    removed += 1
            diff_chunks.append("".join(file_diff))

    for old_path in sorted(old_files.keys()):
        if old_path in matched_old_paths:
            continue
        old_lines = old_files[old_path].splitlines(keepends=True)
        file_diff = list(
            difflib.unified_diff(
                old_lines,
                [],
                fromfile=f"a/{old_path} ({old_label[:10]})",
                tofile=f"b/{old_path} (removed)",
                n=2,
            )
        )
        if file_diff:
            removed += len(old_lines)
            diff_chunks.append("".join(file_diff))

    return "\n".join(diff_chunks), added, removed


def _fetch_previous_impl_storage(rpc_url: str, proxy_addr: str, block_num: int) -> str:
    if block_num <= 1:
        return ""
    try:
        slot_val = _rpc_call(
            rpc_url,
            "eth_getStorageAt",
            [proxy_addr, EIP1967_IMPL_SLOT, hex(block_num - 1)],
        )
        return _extract_address_from_word(slot_val)
    except Exception:
        return ""


def _scan_chain_upgrades(chain: ChainConfig, state: dict[str, Any]) -> list[dict[str, Any]]:
    latest_hex = _rpc_call(chain.rpc_url, "eth_blockNumber", [])
    latest_block = int(latest_hex, 16)

    last_blocks: dict[str, int] = state.setdefault("last_scanned_blocks", {})
    prev_scanned = last_blocks.get(str(chain.chain_id))

    if isinstance(prev_scanned, int) and prev_scanned >= 0:
        from_block = prev_scanned + 1
    else:
        from_block = max(0, latest_block - chain.fallback_lookback_blocks)

    if from_block > latest_block:
        return []

    if latest_block - from_block > chain.max_scan_blocks:
        from_block = latest_block - chain.max_scan_blocks

    raw_logs: list[dict[str, Any]] = []
    cursor = from_block
    while cursor <= latest_block:
        chunk_end = min(cursor + chain.log_chunk_size - 1, latest_block)
        logs = _rpc_call(
            chain.rpc_url,
            "eth_getLogs",
            [
                {
                    "fromBlock": hex(cursor),
                    "toBlock": hex(chunk_end),
                    "topics": [UPGRADED_TOPIC0],
                }
            ],
        )
        if isinstance(logs, list):
            raw_logs.extend(logs)
        cursor = chunk_end + 1

    seen_upgrades: set[str] = set(state.get("seen_upgrades", []))
    proxy_impls: dict[str, str] = state.setdefault("proxy_implementations", {})

    results: list[dict[str, Any]] = []
    processed = 0
    hit_cap = False
    last_handled_block = latest_block

    for log in raw_logs:
        block_num = int(str(log.get("blockNumber") or "0x0"), 16)
        if processed >= MAX_UPGRADES_PER_CHAIN_PER_RUN:
            hit_cap = True
            last_handled_block = max(from_block, block_num - 1)
            break

        tx_hash = str(log.get("transactionHash") or "").lower()
        log_idx = str(log.get("logIndex") or "0x0").lower()
        event_key = f"{chain.chain_id}:{tx_hash}:{log_idx}"
        if not tx_hash or event_key in seen_upgrades:
            continue

        proxy_addr = str(log.get("address") or "").lower()
        topics = log.get("topics") or []
        new_impl = ""
        if len(topics) >= 2:
            new_impl = _extract_address_from_word(topics[1])
        if not new_impl:
            new_impl = _extract_address_from_word(log.get("data"))
        if not proxy_addr or not new_impl:
            continue

        proxy_key = f"{chain.chain_id}:{proxy_addr}"
        old_impl = proxy_impls.get(proxy_key, "")
        if not old_impl:
            old_impl = _fetch_previous_impl_storage(chain.rpc_url, proxy_addr, block_num)

        proxy_impls[proxy_key] = new_impl
        seen_upgrades.add(event_key)
        state.setdefault("seen_upgrades", []).append(event_key)

        if old_impl and old_impl == new_impl:
            continue

        processed += 1
        new_files = fetch_verified_sources(chain.chain_id, new_impl)
        if not new_files:
            continue

        old_files = fetch_verified_sources(chain.chain_id, old_impl) if old_impl else {}
        diff_text = ""
        added_lines = 0
        removed_lines = 0

        if old_files:
            diff_text, added_lines, removed_lines = compute_solidity_diff(
                old_files, new_files, old_impl, new_impl
            )
            if not diff_text.strip():
                continue

        signal_score, risk_signals = score_solidity_risk(new_files)
        results.append(
            {
                "chain_id": chain.chain_id,
                "chain_name": chain.name,
                "rpc_url": chain.rpc_url,
                "proxy_address": proxy_addr,
                "old_impl": old_impl or "Unknown",
                "new_impl": new_impl,
                "block_number": block_num,
                "tx_hash": tx_hash,
                "deth_url": chain.deth_url_template.format(address=new_impl),
                "proxy_deth_url": chain.deth_url_template.format(address=proxy_addr),
                "explorer_url": chain.explorer_url_template.format(address=proxy_addr),
                "diff_text": diff_text,
                "added_lines": added_lines,
                "removed_lines": removed_lines,
                "new_sources": new_files,
                "old_verified": bool(old_files),
                "signal_score": signal_score,
                "risk_signals": risk_signals,
                "custom_loc": count_custom_loc(new_files),
            }
        )

    last_blocks[str(chain.chain_id)] = last_handled_block if hit_cap else latest_block
    return results


def scan_proxy_upgrades(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Scan all configured EVM chains for verified EIP-1967 proxy upgrades."""
    all_upgrades: list[dict[str, Any]] = []
    for chain in EVM_CHAINS.values():
        try:
            upgrades = _scan_chain_upgrades(chain, state)
            all_upgrades.extend(upgrades)
        except Exception as exc:
            print(f"[proxy_diff] Warning: failed scanning {chain.name}: {exc}")
    return all_upgrades
