"""Main entry point for DeFi Recon Radar (cron & --test verification)."""

from __future__ import annotations

import argparse
import sys

import requests

from src.ai_triage import run_ai_pre_audit
from src.config import (
    BOT_TOKEN,
    CHAIN_NAMES_BY_ID,
    CHAT_ID,
    DEFILLAMA_HACKS_URL,
    DEFILLAMA_PROTOCOLS_URL,
    DETH_URL_TEMPLATES,
    ETHERSCAN_API_KEY,
    EVM_CHAINS,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
)
from src.filters import score_solidity_risk
from src.fresh_verified import scan_fresh_verified
from src.hacks import fetch_recent_hacks, format_hacks_context
from src.proxy_diff import (
    _rpc_call,
    combine_solidity_sources,
    fetch_sourcify_sources,
    fetch_verified_sources,
    scan_proxy_upgrades,
)
from src.radar import scan_protocols
from src.state import load_state, save_state
from src.telegram import (
    send_fresh_verified_alert,
    send_hack_alert,
    send_message,
    send_protocol_alert,
    send_proxy_upgrade_alert,
)


def run_connectivity_test() -> int:
    """Verify DeFiLlama, Sourcify, Blockscout, public RPCs, optional Gemini, and Telegram."""
    print("=== DeFi Recon Radar Connectivity Test ===")
    ok = True

    # 1. DeFiLlama /protocols & /hacks
    for label, url in [("DeFiLlama /protocols", DEFILLAMA_PROTOCOLS_URL), ("DeFiLlama /hacks", DEFILLAMA_HACKS_URL)]:
        try:
            r = requests.get(url, headers=HTTP_HEADERS, timeout=HTTP_TIMEOUT)
            r.raise_for_status()
            data = r.json()
            print(f"[PASS] {label}: {len(data)} entries")
        except Exception as exc:
            print(f"[FAIL] {label}: {exc}")
            ok = False

    # 2. Sourcify verified source fetch (WETH9 on Ethereum)
    try:
        weth_files = fetch_sourcify_sources(1, "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2")
        if weth_files:
            print(f"[PASS] Sourcify: fetched {len(weth_files)} .sol file(s) for WETH9")
        else:
            print("[WARN] Sourcify: returned 0 files for WETH9 (check Sourcify status)")
    except Exception as exc:
        print(f"[FAIL] Sourcify: {exc}")
        ok = False

    # 3. Blockscout v2 & EVM RPCs
    for chain in EVM_CHAINS.values():
        try:
            blk_hex = _rpc_call(chain.rpc_url, "eth_blockNumber", [])
            blk = int(blk_hex, 16)
            print(f"[PASS] RPC {chain.name}: latest block {blk:,}")
        except Exception as exc:
            print(f"[FAIL] RPC {chain.name}: {exc}")
            ok = False

        if chain.blockscout_api_base:
            try:
                bs = requests.get(
                    f"{chain.blockscout_api_base}/smart-contracts",
                    headers=HTTP_HEADERS,
                    timeout=HTTP_TIMEOUT,
                )
                bs.raise_for_status()
                items = bs.json().get("items") or []
                print(f"[PASS] Blockscout {chain.name}: {len(items)} recent verified contracts")
            except Exception as exc:
                print(f"[WARN] Blockscout {chain.name}: {exc}")

    # 4. Optional Keys
    if ETHERSCAN_API_KEY:
        print("[INFO] ETHERSCAN_API_KEY is set (Etherscan V2 fallback enabled)")
    else:
        print("[SKIP] ETHERSCAN_API_KEY not set — using Sourcify + Blockscout v2.")

    if GEMINI_API_KEY:
        print(f"[INFO] GEMINI_API_KEY is set (model={GEMINI_MODEL})")
    else:
        print("[SKIP] GEMINI_API_KEY not set — AI pre-audit will be skipped gracefully.")

    # 5. Telegram
    if BOT_TOKEN and CHAT_ID:
        sent = send_message(
            "🧪 <b>DeFi Recon Radar — Test Ping</b>\n"
            "DeFiLlama, Sourcify, Blockscout v2, and EVM RPC connectivity verified."
        )
        if sent:
            print("[PASS] Telegram: test message delivered.")
        else:
            print("[FAIL] Telegram: failed to deliver test message.")
            ok = False
    else:
        print("[WARN] BOT_TOKEN / CHAT_ID not set — skipping live Telegram delivery.")

    return 0 if ok else 1


def run_pipeline() -> int:
    state = load_state()

    # 1. Recent Exploit Contagion Feed (14-day window)
    new_hacks: list[dict] = []
    recent_hacks: list[dict] = []
    try:
        new_hacks, recent_hacks = fetch_recent_hacks(state)
    except Exception as exc:
        print(f"[main] Warning: DeFiLlama /hacks failed: {exc}")

    for hack in new_hacks:
        send_hack_alert(hack)

    hacks_context = format_hacks_context(recent_hacks)

    # 2. DeFiLlama Fresh Launches & Rapid TVL Inflows
    protocol_alerts: list[dict] = []
    try:
        protocol_alerts = scan_protocols(state)
    except Exception as exc:
        print(f"[main] Warning: DeFiLlama /protocols failed: {exc}")

    for alert in protocol_alerts:
        deth_url = ""
        ai_report = None
        evm_target = alert.get("evm_target")
        if evm_target:
            cid, addr = evm_target
            tpl = DETH_URL_TEMPLATES.get(cid)
            if tpl:
                deth_url = tpl.format(address=addr)
            sol_files = fetch_verified_sources(cid, addr)
            if sol_files:
                _score, signals = score_solidity_risk(sol_files)
                ai_report = run_ai_pre_audit(
                    target_label=alert["name"],
                    chain_name=CHAIN_NAMES_BY_ID.get(cid, "EVM"),
                    code_or_diff=combine_solidity_sources(sol_files),
                    recent_hacks_context=hacks_context,
                    is_diff=False,
                    contract_address=addr,
                    static_signals=signals,
                )
        send_protocol_alert(alert, ai_report=ai_report, deth_url=deth_url)

    # 3. EIP-1967 Proxy Upgrades & Multi-Source Diffs
    upgrades = scan_proxy_upgrades(state)
    for upg in upgrades:
        diff_or_code = upg["diff_text"] or combine_solidity_sources(upg["new_sources"])
        ai_report = run_ai_pre_audit(
            target_label=f"Proxy Upgrade {upg['proxy_address']}",
            chain_name=upg["chain_name"],
            code_or_diff=diff_or_code,
            recent_hacks_context=hacks_context,
            is_diff=bool(upg["diff_text"]),
            rpc_url=upg["rpc_url"],
            contract_address=upg["new_impl"],
            static_signals=upg.get("risk_signals"),
        )
        send_proxy_upgrade_alert(upg, ai_report=ai_report)

    # 4. Early-Bird Blockscout Fresh Verified Contracts (Filtered & Scored)
    fresh_verified = scan_fresh_verified(state)
    for item in fresh_verified:
        ai_report = run_ai_pre_audit(
            target_label=f"Fresh Verified {item['name']}",
            chain_name=item["chain_name"],
            code_or_diff=combine_solidity_sources(item["sources"]),
            recent_hacks_context=hacks_context,
            is_diff=False,
            rpc_url=item["rpc_url"],
            contract_address=item["address"],
            static_signals=item.get("risk_signals"),
        )
        send_fresh_verified_alert(item, ai_report=ai_report)

    save_state(state)
    print(
        f"[main] Done: {len(new_hacks)} new hack(s), "
        f"{len(protocol_alerts)} protocol alert(s), "
        f"{len(upgrades)} verified proxy upgrade(s), "
        f"{len(fresh_verified)} high-signal fresh contract(s)."
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Serverless DeFi Recon Radar")
    parser.add_argument(
        "--test",
        action="store_true",
        help="Verify Telegram, Sourcify, Blockscout, DeFiLlama, and RPC connectivity without mutating state.",
    )
    args = parser.parse_args()
    if args.test:
        return run_connectivity_test()
    return run_pipeline()


if __name__ == "__main__":
    sys.exit(main())
