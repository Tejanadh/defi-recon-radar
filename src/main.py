"""Main entry point for DeFi Recon Radar (cron, --test, --dry-run)."""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Any

import requests

from src.ai_triage import run_ai_pre_audit
from src.config import (
    BOT_TOKEN,
    CHAIN_NAMES_BY_ID,
    CHAT_ID,
    DEFILLAMA_HACKS_URL,
    DETH_URL_TEMPLATES,
    ETHERSCAN_API_KEY,
    EVM_CHAINS,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    HEALTHCHECK_URL,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
)
from src.diffing import score_whole_source
from src.fresh_verified import scan_fresh_verified
from src.hacks import annotate_fork_context, fetch_recent_hacks, format_hacks_context
from src.health import should_send_degraded
from src.outbox import enqueue_alert, flush_outbox
from src.proxy_diff import combine_solidity_sources, scan_all_chains
from src.priority import assess_priority, sort_key
from src.radar import fetch_protocols_list, scan_protocols
from src.stale import scan_stale
from src.rpc import RpcError, RpcPool
from src.sources import fetch_verified_sources_detailed
from src.state import load_state, save_state
from src.telegram import (
    format_alert_message,
    send_hack_alert,
    send_message,
    send_protocol_alert,
    send_stale_digest,
)


def run_connectivity_test() -> int:
    from scripts.preflight import run_preflight
    return run_preflight()


def _write_step_summary(lines: list[str]) -> None:
    summary_path = os.getenv("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return
    try:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except OSError:
        pass


def run_pipeline(dry_run: bool = False, no_network_writes: bool = False) -> int:
    t0 = time.monotonic()
    now_ts = int(time.time())
    state = load_state()

    if no_network_writes and dry_run:
        # No-network dry run: validate state load/save determinism without mutating state
        save_state(state)
        print(f"[main] Dry-run no-network-writes completed in {time.monotonic() - t0:.2f}s")
        return 0

    # 1. DeFiLlama /protocols first so contagion alerts can carry fork context.
    protocols: list[dict[str, Any]] = []
    try:
        protocols = fetch_protocols_list()
    except Exception as exc:
        print(f"[main] Warning: DeFiLlama /protocols failed: {exc}")

    new_hacks: list[dict[str, Any]] = []
    recent_hacks: list[dict[str, Any]] = []
    try:
        new_hacks, recent_hacks = fetch_recent_hacks(state, now=now_ts)
    except Exception as exc:
        print(f"[main] Warning: DeFiLlama /hacks failed: {exc}")

    annotate_fork_context(new_hacks, protocols)
    annotate_fork_context(recent_hacks, protocols)
    for hack in new_hacks:
        hack["usd_value"] = hack.get("amount_usd") or 0
        hack["freshness"] = "fresh"
        hack["priority"] = assess_priority(hack)
    new_hacks.sort(key=sort_key, reverse=True)

    if not no_network_writes:
        for hack in new_hacks:
            send_hack_alert(hack)

    hacks_context = format_hacks_context(recent_hacks)

    protocol_alerts = scan_protocols(state, now=now_ts, protocols=protocols) if protocols else []
    for alert in protocol_alerts:
        deth_url = ""
        ai_report = None
        evm_target = alert.get("evm_target")
        if evm_target:
            cid, addr = evm_target
            tpl = DETH_URL_TEMPLATES.get(cid)
            if tpl:
                deth_url = tpl.format(address=addr)
            res = fetch_verified_sources_detailed(cid, addr)
            if res.status == "found":
                sr = score_whole_source(res.files)
                ai_report = run_ai_pre_audit(
                    target_label=alert["name"],
                    chain_name=CHAIN_NAMES_BY_ID.get(cid, "EVM"),
                    code_or_diff=combine_solidity_sources(res.files),
                    recent_hacks_context=hacks_context,
                    is_diff=False,
                    contract_address=addr,
                    static_signals=sr.signals,
                )
        if not no_network_writes:
            send_protocol_alert(alert, ai_report=ai_report, deth_url=deth_url)

    # 3. EIP-1967 / Beacon / Timelock Scan
    scan_results, stats = scan_all_chains(state, protocols=protocols, now=now_ts)

    # 4. Fresh Verified Contracts (Sourcify v2 recent feed)
    fresh_verified = scan_fresh_verified(state)
    for item in fresh_verified:
        enqueue_alert(state, item)

    # 4b. Daily stale pass (Tron, Ethereum, BSC). Not the hot path.
    last_stale = int(state.get("last_stale_scan_ts") or 0)
    if protocols and now_ts - last_stale >= 86400:
        stale_hints = scan_stale(protocols, state, now_ts)
        for hint in stale_hints:
            hint["priority"] = assess_priority(hint)
        stale_hints.sort(key=sort_key, reverse=True)
        state["last_stale_scan_ts"] = now_ts
        if stale_hints and not no_network_writes:
            send_stale_digest(stale_hints)

    state.setdefault("outbox", []).sort(key=sort_key, reverse=True)

    # 5. Flush Outbox (send to Telegram only after all scans; keep undelivered)
    def _deliver(item: dict[str, Any]) -> bool:
        ai_report = None
        if item.get("alert_type") in {"REAL_UPGRADE", "UPGRADE_VERIFIED", "FRESH_VERIFIED"}:
            code = item.get("diff_text") or combine_solidity_sources(item.get("new_sources") or item.get("sources") or {})
            if code:
                ai_report = run_ai_pre_audit(
                    target_label=f"{item.get('alert_type')} {item.get('proxy_address') or item.get('address')}",
                    chain_name=item["chain_name"],
                    code_or_diff=code,
                    recent_hacks_context=hacks_context,
                    is_diff=bool(item.get("diff_text")),
                    rpc_url=item.get("rpc_url", ""),
                    contract_address=item.get("new_impl") or item.get("address", ""),
                    static_signals=item.get("risk_signals"),
                )
        msg = format_alert_message(item, ai_report=ai_report)
        if no_network_writes:
            return True
        return send_message(msg)

    delivered, remaining = flush_outbox(state, _deliver)

    # 6. Daily Digest (once per 24h)
    last_digest = int(state.get("last_digest_ts") or 0)
    if now_ts - last_digest >= 86400 and not no_network_writes:
        collapses = len([c for c in stats["digest_collapses"] if c.get("collapsed")])
        expired_n = len(state.get("expired_unverified") or [])
        cls_summary = ", ".join(f"{k}={v}" for k, v in sorted(stats["class_counts"].items())) or "none"
        send_message(
            "📊 <b>DeFi Recon Radar — Daily Digest</b>\n"
            f"<b>Classes:</b> {_esc_inline(cls_summary)}\n"
            f"<b>Clone Floods Collapsed:</b> {collapses} | <b>Expired Unverified:</b> {expired_n}\n"
            f"<b>Pending Sources:</b> {len(state.get('pending_sources') or {})} | <b>Outbox:</b> {remaining}"
        )
        state["last_digest_ts"] = now_ts

    # 7. Check for degraded chains (fail loudly!)
    failed_chains = [r for r in scan_results if not r.ok]
    degraded_notes = list(stats.get("degraded_notes") or [])

    summary_lines = [
        "### DeFi Recon Radar Summary",
        f"- Elapsed: `{time.monotonic() - t0:.2f}s` | Delivered: `{delivered}` | Outbox remaining: `{remaining}` | Pending sources: `{len(state.get('pending_sources') or {})}`",
        f"- Classes: `{stats['class_counts']}` | Timelock scheduled: `{stats['timelock_scheduled']}` (upgrade calls: `{stats['timelock_upgrades']}`)",
    ]
    for r in scan_results:
        summary_lines.append(
            f"- Chain `{r.chain_id}` [{r.from_block}..{r.to_block}] ok=`{r.ok}` logs=`{r.logs_count}` err=`{r.error or 'none'}`"
        )
    print("\n".join(summary_lines))
    _write_step_summary(summary_lines)

    if failed_chains or degraded_notes:
        err_summary = "; ".join(
            [f"chain {r.chain_id}: {r.error}" for r in failed_chains] + degraded_notes
        )
        err_key = "|".join(sorted(str(r.chain_id) for r in failed_chains)) or "degraded"
        if not no_network_writes and should_send_degraded(state, err_key, now=now_ts):
            send_message(f"⚠️ <b>RADAR DEGRADED</b>\n<code>{err_summary[:800]}</code>")
        save_state(state)
        try:
            with open("/tmp/radar_status.txt", "w", encoding="utf-8") as fh:
                fh.write(f"radar FAILED: {err_summary[:200]}")
        except OSError:
            pass
        return 1

    state["last_success_ts"] = now_ts
    save_state(state)
    ok_chains = sum(1 for r in scan_results if r.ok)
    total_alerts = delivered + len(protocol_alerts) + len(new_hacks)
    try:
        with open("/tmp/radar_status.txt", "w", encoding="utf-8") as fh:
            fh.write(f"radar ran: {ok_chains}/{len(scan_results)} chains ok, {total_alerts} alerts ({time.monotonic() - t0:.1f}s)")
    except OSError:
        pass

    if HEALTHCHECK_URL and not no_network_writes:
        try:
            requests.get(HEALTHCHECK_URL, timeout=8)
        except Exception:
            pass

    return 0


def _esc_inline(val: str) -> str:
    return val.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serverless DeFi Recon Radar")
    parser.add_argument("--test", action="store_true", help="Run preflight checks without mutating state.")
    parser.add_argument("--dry-run", action="store_true", help="Run without advancing production alerts.")
    parser.add_argument("--no-network-writes", action="store_true", help="Skip Telegram/healthcheck HTTP writes.")
    args = parser.parse_args()
    if args.test:
        return run_connectivity_test()
    return run_pipeline(dry_run=args.dry_run, no_network_writes=args.no_network_writes)


if __name__ == "__main__":
    sys.exit(main())
