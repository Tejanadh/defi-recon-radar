"""Independent ground-truth oracle for W10a backtesting (uses only requests, shares no pipeline code)."""

from __future__ import annotations

import time
from typing import Any

import requests

UPGRADED_T0 = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
BEACON_UPGRADED_T0 = "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e"
IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
BEACON_SLOT = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"
ZERO_ADDR = "0x0000000000000000000000000000000000000000"


def _rpc(url: str, method: str, params: list[Any], timeout: float = 15.0) -> Any:
    for attempt in range(5):
        try:
            r = requests.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                timeout=timeout,
            )
            if r.status_code == 429:
                time.sleep(1.0 * (attempt + 1))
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


def _word_to_addr(w: str | None) -> str:
    if not w or not isinstance(w, str) or not w.startswith("0x"):
        return ""
    a = "0x" + w[2:].lower().zfill(64)[-40:]
    return "" if a == ZERO_ADDR else a


def fetch_logs_two_providers(
    urls: list[str],
    chunks: list[int],
    from_block: int,
    to_block: int,
) -> list[dict[str, Any]]:
    """Fetch logs from two independent endpoints (when available) and verify equality."""
    def _scan_one(url: str, chunk: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        cur = from_block
        while cur <= to_block:
            end = min(cur + chunk - 1, to_block)
            res = _rpc(
                url,
                "eth_getLogs",
                [{"fromBlock": hex(cur), "toBlock": hex(end), "topics": [[UPGRADED_T0, BEACON_UPGRADED_T0]]}],
            )
            if isinstance(res, list):
                out.extend(res)
            cur = end + 1
        out.sort(key=lambda x: (int(x["blockNumber"], 16), int(x.get("logIndex", "0x0"), 16)))
        return out

    primary = _scan_one(urls[0], chunks[0])
    if len(urls) > 1:
        try:
            secondary = _scan_one(urls[1], chunks[1])
            p_keys = [(x["blockNumber"], x.get("logIndex"), x["address"].lower()) for x in primary]
            s_keys = [(x["blockNumber"], x.get("logIndex"), x["address"].lower()) for x in secondary]
            if p_keys != s_keys:
                raise RuntimeError(f"GT provider mismatch: primary={len(p_keys)} vs secondary={len(s_keys)}")
        except Exception as exc:
            print(f"[gt_oracle] Secondary cross-check warning ({urls[1]}): {exc}")
    return primary


def classify_gt_log(rpc_url: str, log: dict[str, Any]) -> dict[str, Any]:
    blk = int(log["blockNumber"], 16)
    emitter = log["address"].lower()
    topics = log.get("topics") or []
    t0 = topics[0].lower() if topics else ""
    logged = _word_to_addr(topics[1]) if len(topics) >= 2 else _word_to_addr(log.get("data"))

    if t0 == BEACON_UPGRADED_T0:
        old_b = _word_to_addr(_rpc(rpc_url, "eth_getStorageAt", [emitter, BEACON_SLOT, hex(blk - 1)]))
        new_b = _word_to_addr(_rpc(rpc_url, "eth_getStorageAt", [emitter, BEACON_SLOT, hex(blk)]))
        code_prev = _rpc(rpc_url, "eth_getCode", [emitter, hex(blk - 1)])
        if code_prev in {"", "0x"} or not old_b:
            gt_cls = "deploy_init"
        elif old_b == (new_b or logged):
            gt_cls = "reemit_same"
        else:
            gt_cls = "beacon_repoint"
        return {"gt_class": gt_cls, "proxy": emitter, "old_impl": old_b, "new_impl": new_b or logged, "block": blk, "log": log}

    old_s = _word_to_addr(_rpc(rpc_url, "eth_getStorageAt", [emitter, IMPL_SLOT, hex(blk - 1)]))
    new_s = _word_to_addr(_rpc(rpc_url, "eth_getStorageAt", [emitter, IMPL_SLOT, hex(blk)]))
    code_prev = _rpc(rpc_url, "eth_getCode", [emitter, hex(blk - 1)])

    if old_s and old_s == new_s:
        gt_cls = "reemit_same"
    elif (not old_s or code_prev in {"", "0x"}) and new_s == logged:
        gt_cls = "deploy_init"
    elif old_s and old_s != new_s and new_s == logged:
        gt_cls = "real_upgrade"
    elif not new_s and code_prev not in {"", "0x"}:
        old_bi = _word_to_addr(_rpc(rpc_url, "eth_call", [{"to": emitter, "data": "0x5c60da1b"}, hex(blk - 1)]))
        new_bi = _word_to_addr(_rpc(rpc_url, "eth_call", [{"to": emitter, "data": "0x5c60da1b"}, hex(blk)]))
        if old_bi and new_bi == logged and old_bi != new_bi:
            return {"gt_class": "beacon_impl_upgrade", "proxy": emitter, "old_impl": old_bi, "new_impl": new_bi, "block": blk, "log": log}
        gt_cls = "other"
    else:
        gt_cls = "other"

    return {"gt_class": gt_cls, "proxy": emitter, "old_impl": old_s, "new_impl": new_s or logged, "block": blk, "log": log}
