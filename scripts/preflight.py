"""Preflight check (W11): verify RPCs, Sourcify v2, Etherscan V2, Blockscout, DeFiLlama, Multicall3, Telegram."""

from __future__ import annotations

import argparse
import sys
import time

import requests

from src.config import (
    BEACON_UPGRADED_TOPIC0,
    BOT_TOKEN,
    CHAT_ID,
    DEFILLAMA_COINS_URL,
    DEFILLAMA_PROTOCOLS_URL,
    EIP1967_IMPL_SLOT,
    ETHERSCAN_API_KEY,
    EVM_CHAINS,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    MULTICALL3_ADDRESS,
    UPGRADED_TOPIC0,
)
from src.rpc import RpcError, RpcPool
from src.sources import fetch_blockscout_v2, fetch_etherscan_v2, fetch_sourcify_v2

PROBE_CONTRACTS = {
    1: "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
    10: "0x4200000000000000000000000000000000000006",
    8453: "0x4200000000000000000000000000000000000006",
    42161: "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1",
}


def run_preflight(chains_filter: list[int] | None = None) -> int:
    print("=== DeFi Recon Radar Preflight ===")
    ok = True

    for cid, cfg in EVM_CHAINS.items():
        if chains_filter and cid not in chains_filter:
            continue
        chain_rpc_ok = False
        for url, chunk in zip(cfg.rpc_urls, cfg.rpc_chunks):
            pool = RpcPool(cid, urls=[url], chunks=[chunk], timeout=12.0, max_attempts=2, cross_check_rate=0.0)
            t0 = time.monotonic()
            try:
                head = pool.block_number()
                from_b = max(0, head - min(chunk, 100))
                logs = pool.get_logs_chunk(from_b, head, [[UPGRADED_TOPIC0, BEACON_UPGRADED_TOPIC0]])
                _ = pool.get_storage_at(PROBE_CONTRACTS[cid], EIP1967_IMPL_SLOT, max(0, head - 1))
                _ = pool.get_code(PROBE_CONTRACTS[cid], max(0, head - 1))
                mc_code = pool.get_code(MULTICALL3_ADDRESS, "latest")
                lat = int((time.monotonic() - t0) * 1000)
                print(
                    f"[PASS] RPC {cfg.name} ({url}): head={head:,} logs={len(logs)} mc3={len(mc_code) > 4} ({lat}ms)"
                )
                chain_rpc_ok = True
            except Exception as exc:
                lat = int((time.monotonic() - t0) * 1000)
                print(f"[WARN] RPC {cfg.name} ({url}): FAIL ({lat}ms) - {exc}")

        if not chain_rpc_ok:
            print(f"[FAIL] Chain {cfg.name} ({cid}) has NO working RPC endpoint!")
            ok = False

        # Source providers
        s_res = fetch_sourcify_v2(cid, PROBE_CONTRACTS[cid])
        e_res = fetch_etherscan_v2(cid, PROBE_CONTRACTS[cid]) if ETHERSCAN_API_KEY else None
        b_res = fetch_blockscout_v2(cid, PROBE_CONTRACTS[cid]) if cfg.blockscout_api_base else None
        print(
            f"[SRC] {cfg.name}: sourcify={s_res.status}({len(s_res.files)}), "
            f"etherscan={e_res.status if e_res else 'skipped'}, "
            f"blockscout={b_res.status if b_res else 'disabled'}"
        )
        if s_res.status == "outage" and (not e_res or e_res.status != "found") and (not b_res or b_res.status != "found"):
            ok = False

    # DeFiLlama /protocols + coins
    try:
        r = requests.get(DEFILLAMA_PROTOCOLS_URL, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
        r.raise_for_status()
        protos = r.json()
        has_c1h = any(isinstance(p, dict) and p.get("change_1h") is not None for p in protos[:200])
        print(f"[PASS] DeFiLlama /protocols: {len(protos)} entries (change_1h={has_c1h})")
    except Exception as exc:
        print(f"[FAIL] DeFiLlama /protocols: {exc}")
        ok = False

    try:
        cr = requests.get(
            DEFILLAMA_COINS_URL.format(coins="coingecko:ethereum"),
            headers=HTTP_HEADERS,
            timeout=10,
        )
        cr.raise_for_status()
        eth_px = (cr.json().get("coins") or {}).get("coingecko:ethereum", {}).get("price")
        print(f"[PASS] DeFiLlama /coins: ETH=${eth_px}")
    except Exception as exc:
        print(f"[FAIL] DeFiLlama /coins: {exc}")
        ok = False

    # Telegram getMe
    if BOT_TOKEN and CHAT_ID:
        try:
            tg = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=10).json()
            print(f"[PASS] Telegram getMe: ok={tg.get('ok')} bot=@{(tg.get('result') or {}).get('username')}")
        except Exception as exc:
            print(f"[FAIL] Telegram getMe: {exc}")
            ok = False
    else:
        print("[WARN] BOT_TOKEN / CHAT_ID not set — skipping Telegram check.")

    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chains", default="all", help="Comma-separated chain IDs or 'all'")
    args = parser.parse_args()
    chains_filter = None if args.chains == "all" else [int(x) for x in args.chains.split(",") if x.strip()]
    return run_preflight(chains_filter)


if __name__ == "__main__":
    sys.exit(main())
