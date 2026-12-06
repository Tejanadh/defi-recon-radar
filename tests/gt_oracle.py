"""Independent ground-truth oracle for backtesting (no imports from src.config)."""

from __future__ import annotations

import time
from typing import Any

import requests

UPGRADED_T0 = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
BEACON_UPGRADED_T0 = "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e"
IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
BEACON_SLOT = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"
ZERO_ADDR = "0x0000000000000000000000000000000000000000"

# Independent provider pairs per chain (never imported from src.config)
GT_PROVIDERS: dict[int, list[tuple[str, int]]] = {
    1: [
        ("https://mainnet.gateway.tenderly.co", 2000),
        ("https://rpc.flashbots.net", 1000),
    ],
    10: [
        ("https://mainnet.optimism.io", 2000),
        ("https://optimism.gateway.tenderly.co", 2000),
    ],
    8453: [
        ("https://base.gateway.tenderly.co", 1000),
        ("https://base.drpc.org", 100),
    ],
    42161: [
        ("https://arb1.arbitrum.io/rpc", 2000),
        ("https://arbitrum.gateway.tenderly.co", 2000),
    ],
}

GT_BLOCK_TIMES: dict[int, float] = {1: 12.0, 10: 2.0, 8453: 2.0, 42161: 0.25}
GT_CHAIN_NAMES: dict[int, str] = {1: "Ethereum", 10: "Optimism", 8453: "Base", 42161: "Arbitrum"}


def rpc_call(url: str, method: str, params: list[Any], timeout: float = 15.0) -> Any:
    for attempt in range(5):
        try:
            r = requests.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                timeout=timeout,
            )
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(0.8 * (attempt + 1))
                continue
            r.raise_for_status()
            d = r.json()
            if "error" in d and d["error"]:
                raise RuntimeError(str(d["error"]))
            return d.get("result")
        except Exception:
            if attempt == 4:
                raise
            time.sleep(0.6 * (attempt + 1))


def rpc_batch(
    urls: list[str],
    calls: list[tuple[str, list[Any]]],
    batch_size: int = 30,
    timeout: float = 25.0,
) -> list[Any]:
    out: list[Any] = [None] * len(calls)
    pos = 0
    cur_batch = batch_size
    while pos < len(calls):
        chunk = calls[pos : pos + cur_batch]
        if pos == 0 or (pos // max(cur_batch, 1)) % 25 == 0 or pos + len(chunk) >= len(calls):
            print(f"[gt_oracle] progress {pos + len(chunk)}/{len(calls)} (batch={cur_batch})...", flush=True)
        payload = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(chunk)]
        last_err: Exception | None = None
        done = False
        halved = False
        for url in urls:
            for attempt in range(4):
                try:
                    r = requests.post(url, json=payload, timeout=timeout)
                    if r.status_code in {400, 413}:
                        last_err = RuntimeError(f"HTTP {r.status_code} from {url}: {r.text[:120]}")
                        if cur_batch > 10:
                            cur_batch = 10
                            halved = True
                        break
                    if r.status_code == 429 or r.status_code >= 500:
                        last_err = RuntimeError(f"HTTP {r.status_code} from {url}")
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    r.raise_for_status()
                    data = r.json()
                    if not isinstance(data, list):
                        last_err = RuntimeError(f"Non-list batch response from {url}: {str(data)[:120]}")
                        if cur_batch > 10:
                            cur_batch = 10
                            halved = True
                        break
                    by_id = {x["id"]: x for x in data}
                    for i in range(len(chunk)):
                        entry = by_id[i]
                        if "error" in entry and entry["error"]:
                            raise RuntimeError(str(entry["error"]))
                        out[pos + i] = entry.get("result")
                    done = True
                    break
                except Exception as exc:
                    last_err = exc
                    time.sleep(0.8 * (attempt + 1))
            if done or halved:
                break
        if halved and not done:
            continue
        if not done:
            raise RuntimeError(f"Batch failed across {urls}: {last_err}")
        pos += len(chunk)
        time.sleep(0.05)
    return out


def _word_to_addr(w: str | None) -> str:
    if not w or not isinstance(w, str) or not w.startswith("0x"):
        return ""
    a = "0x" + w[2:].lower().zfill(64)[-40:]
    return "" if a == ZERO_ADDR else a


def fetch_logs_two_providers(chain_id: int, from_block: int, to_block: int) -> list[dict[str, Any]]:
    """Fetch logs from two independent endpoints and hard-fail on any mismatch."""
    providers = GT_PROVIDERS[chain_id]

    def _scan_one(url: str, chunk: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cur = from_block
        while cur <= to_block:
            end = min(cur + chunk - 1, to_block)
            res = rpc_call(
                url,
                "eth_getLogs",
                [{"fromBlock": hex(cur), "toBlock": hex(end), "topics": [[UPGRADED_T0, BEACON_UPGRADED_T0]]}],
            )
            if isinstance(res, list):
                out.extend(res)
            cur = end + 1
        out.sort(key=lambda x: (int(x["blockNumber"], 16), int(x.get("logIndex", "0x0"), 16)))
        return out

    for attempt in range(2):
        primary = _scan_one(providers[0][0], providers[0][1])
        secondary = _scan_one(providers[1][0], providers[1][1])
        p_keys = [(int(x["blockNumber"], 16), int(x.get("logIndex", "0x0"), 16), x["address"].lower()) for x in primary]
        s_keys = [(int(x["blockNumber"], 16), int(x.get("logIndex", "0x0"), 16), x["address"].lower()) for x in secondary]
        if p_keys == s_keys:
            return primary
        diff_p = set(p_keys) - set(s_keys)
        diff_s = set(s_keys) - set(p_keys)
        if attempt == 0:
            time.sleep(2.0)
            continue
        raise RuntimeError(
            f"GT provider mismatch on chain {chain_id} [{from_block}..{to_block}]: "
            f"{providers[0][0]}={len(p_keys)} vs {providers[1][0]}={len(s_keys)} "
            f"(only_primary={sorted(diff_p)[:5]}, only_secondary={sorted(diff_s)[:5]})"
        )
    return primary


def classify_gt_logs_batched(chain_id: int, logs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    2-phase batched GT classifier:
    Phase 1: check eth_getCode(emitter, blk-1). If empty ("0x"), guaranteed deploy_init (1 RPC call).
    Phase 2: only for pre-existing contracts, read slot(blk-1) & slot(blk).
    """
    if not logs:
        return []
    urls = [u for u, _ in GT_PROVIDERS[chain_id]]
    urls.sort(key=lambda u: 0 if "tenderly" in u else 1)

    code_calls = [("eth_getCode", [lg["address"].lower(), hex(int(lg["blockNumber"], 16) - 1)]) for lg in logs]
    codes = rpc_batch(urls, code_calls, batch_size=30, timeout=25.0)

    existing_indices: list[int] = []
    slot_calls: list[tuple[str, list[Any]]] = []
    for idx, lg in enumerate(logs):
        if (codes[idx] or "0x") in {"", "0x"}:
            continue
        blk = int(lg["blockNumber"], 16)
        emitter = lg["address"].lower()
        t0 = (lg.get("topics") or [""])[0].lower()
        slot = BEACON_SLOT if t0 == BEACON_UPGRADED_T0 else IMPL_SLOT
        existing_indices.append(idx)
        slot_calls.append(("eth_getStorageAt", [emitter, slot, hex(blk - 1)]))
        slot_calls.append(("eth_getStorageAt", [emitter, slot, hex(blk)]))

    slot_res = rpc_batch(urls, slot_calls, batch_size=30, timeout=25.0) if slot_calls else []
    slot_map = {idx: (slot_res[i * 2], slot_res[i * 2 + 1]) for i, idx in enumerate(existing_indices)}

    out: list[dict[str, Any]] = []
    beacon_candidates: list[tuple[int, dict[str, Any], str]] = []

    for idx, lg in enumerate(logs):
        blk = int(lg["blockNumber"], 16)
        emitter = lg["address"].lower()
        topics = lg.get("topics") or []
        t0 = topics[0].lower() if topics else ""
        logged = _word_to_addr(topics[1]) if len(topics) >= 2 else _word_to_addr(lg.get("data"))

        if idx not in slot_map:
            out.append({"gt_class": "deploy_init", "proxy": emitter, "old_impl": "", "new_impl": logged, "block": blk, "log": lg})
            continue

        old_s = _word_to_addr(slot_map[idx][0])
        new_s = _word_to_addr(slot_map[idx][1])

        if t0 == BEACON_UPGRADED_T0:
            if not old_s:
                gt_cls = "deploy_init"
            elif old_s == (new_s or logged):
                gt_cls = "reemit_same"
            else:
                gt_cls = "beacon_repoint"
            out.append({"gt_class": gt_cls, "proxy": emitter, "old_impl": old_s, "new_impl": new_s or logged, "block": blk, "log": lg})
            continue

        if old_s and old_s == new_s:
            gt_cls = "reemit_same"
        elif not old_s and new_s:
            gt_cls = "deploy_init"
        elif old_s and new_s and old_s != new_s:
            gt_cls = "real_upgrade"
        elif not new_s:
            out_pos = len(out)
            out.append({"gt_class": "other", "proxy": emitter, "old_impl": old_s, "new_impl": logged or new_s, "block": blk, "log": lg})
            beacon_candidates.append((out_pos, lg, logged))
            continue
        else:
            gt_cls = "other"

        out.append({"gt_class": gt_cls, "proxy": emitter, "old_impl": old_s, "new_impl": logged or new_s, "block": blk, "log": lg})

    if beacon_candidates:
        b_calls: list[tuple[str, list[Any]]] = []
        for _, lg, _ in beacon_candidates:
            blk = int(lg["blockNumber"], 16)
            emitter = lg["address"].lower()
            b_calls.append(("eth_call", [{"to": emitter, "data": "0x5c60da1b"}, hex(blk - 1)]))
            b_calls.append(("eth_call", [{"to": emitter, "data": "0x5c60da1b"}, hex(blk)]))
        try:
            b_res = rpc_batch(urls, b_calls, batch_size=30, timeout=15.0)
            for i, (out_pos, lg, logged) in enumerate(beacon_candidates):
                old_bi = _word_to_addr(b_res[i * 2])
                new_bi = _word_to_addr(b_res[i * 2 + 1])
                if old_bi and new_bi and old_bi != new_bi:
                    out[out_pos]["gt_class"] = "beacon_impl_upgrade"
                    out[out_pos]["old_impl"] = old_bi
                    out[out_pos]["new_impl"] = logged or new_bi
        except Exception:
            pass
    return out
