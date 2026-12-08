"""Thin orchestrator for EIP-1967 / Beacon / Timelock scanning, source retries, and diffing."""

from __future__ import annotations

import time
from typing import Any

from src.classify import (
    ClassifiedEvent,
    classify_logs_batched,
    classify_upgrade_log,
    code_keccak,
    collapse_deploy_floods,
    extract_address_from_word,
)
from src.config import (
    EIP1967_IMPL_SLOT,
    EVM_CHAINS,
    FIRST_RUN_LOOKBACK_HOURS,
    MAX_CATCHUP_HOURS,
    MIN_SIGNAL_SCORE,
    MIN_TARGET_USD,
    RUN_TIME_BUDGET_SEC,
    UNPRICED_POLICY,
    ChainConfig,
)
from src.diffing import compute_normalized_diff, diff_bytecode, score_upgrade
from src.filters import pack_custom_sources_first
from src.patterns import apply_pattern_filters
from src.priority import assess_priority
from src.health import record_scanned_range
from src.outbox import enqueue_alert
from src.rpc import RpcError, RpcPool, ScanResult, fetch_upgrade_logs
from src.sources import (
    fetch_blockscout_sources,
    fetch_etherscan_v2_sources,
    fetch_sourcify_sources,
    fetch_verified_sources,
    fetch_verified_sources_detailed,
)
from src.timelock import scan_timelock_range
from src.value import ValueResult, estimate_usd_value

PENDING_BACKOFF_SECS = (300, 900, 3600, 10800, 21600)
PENDING_MAX_AGE_SEC = 72 * 3600


def combine_solidity_sources(sol_files: dict[str, str], max_chars: int = 24000) -> str:
    return pack_custom_sources_first(sol_files, max_chars=max_chars)


def _passes_value_and_score(val: ValueResult, score: int) -> bool:
    if val.unpriced:
        return UNPRICED_POLICY == "alert" and score >= MIN_SIGNAL_SCORE
    return val.usd_value >= MIN_TARGET_USD and score >= MIN_SIGNAL_SCORE


def _build_upgrade_alert(
    ev: ClassifiedEvent,
    chain: ChainConfig,
    pool: RpcPool,
    val: ValueResult,
    old_files: dict[str, str],
    new_files: dict[str, str],
    match_quality: str,
    provider: str,
    status_label: str,
) -> dict[str, Any]:
    diff_text = ""
    added_lines = 0
    removed_lines = 0
    score = 0
    signals: list[str] = []
    matched_added: list[str] = []
    removed_guards: list[str] = []
    bytecode_delta: dict[str, Any] = {}

    if new_files:
        diff_rep = compute_normalized_diff(old_files, new_files, ev.old_impl or "old", ev.new_impl)
        diff_text = diff_rep.diff_text
        added_lines = diff_rep.added_lines_count
        removed_lines = diff_rep.removed_lines_count
        if old_files:
            sr = score_upgrade(old_files, new_files)
            score = sr.score
            signals = sr.signals
            matched_added = sr.matched_added_lines
            removed_guards = sr.removed_guard_lines
        else:
            from src.diffing import score_whole_source
            sr = score_whole_source(new_files)
            score = sr.score
            signals = sr.signals
    else:
        try:
            old_code = pool.get_code(ev.old_impl, ev.block_number - 1) if ev.old_impl else "0x"
            new_code = pool.get_code(ev.new_impl, ev.block_number) if ev.new_impl else "0x"
            bytecode_delta = diff_bytecode(old_code, new_code)
            if bytecode_delta.get("new_dangerous_opcodes"):
                score = max(score, MIN_SIGNAL_SCORE)
                signals.append(f"New opcodes in unverified bytecode: {bytecode_delta['new_dangerous_opcodes']}")
        except RpcError:
            pass

    pattern_hits, suppress_upgrade, extra_score = apply_pattern_filters(
        old_files,
        new_files,
        old_bytecode=str(bytecode_delta.get("old_code") or ""),
        new_bytecode=str(bytecode_delta.get("new_code") or ""),
        old_impl=ev.old_impl or "",
        new_impl=ev.new_impl or "",
    )
    if extra_score:
        score = max(score, extra_score)
    elif suppress_upgrade:
        signals = [s for s in signals if not s.startswith("New unguarded")]
        if not signals:
            score = 0
    for hit in pattern_hits:
        if hit.get("forces_alert") or hit.get("pattern") == "implementation_change":
            signals.append(f"review hint: {hit.get('pattern')}: {hit.get('detail')}")

    alert = {
        "alert_type": status_label,
        "dedupe_key": f"{ev.dedupe_key}:{status_label}",
        "classification": ev.classification,
        "chain_id": chain.chain_id,
        "chain_name": chain.name,
        "rpc_url": getattr(pool, "urls", [chain.rpc_urls[0]])[0],
        "proxy_address": ev.proxy_address,
        "old_impl": ev.old_impl or "Unknown",
        "new_impl": ev.new_impl,
        "block_number": ev.block_number,
        "tx_hash": ev.tx_hash,
        "deth_url": chain.deth_url_template.format(address=ev.new_impl),
        "proxy_deth_url": chain.deth_url_template.format(address=ev.proxy_address),
        "explorer_url": chain.explorer_url_template.format(address=ev.proxy_address),
        "diff_text": diff_text,
        "added_lines": added_lines,
        "removed_lines": removed_lines,
        "new_sources": new_files,
        "old_verified": bool(old_files),
        "provider": provider,
        "match_quality": match_quality,
        "signal_score": score,
        "risk_signals": signals,
        "matched_added_lines": matched_added,
        "removed_guard_lines": removed_guards,
        "bytecode_delta": bytecode_delta,
        "usd_value": val.usd_value,
        "value_source": val.value_source,
        "top_holdings": val.top_holdings,
        "protocol_name": val.protocol_name,
        "audits": val.audits,
        "audit_links": val.audit_links,
        "pattern_hits": pattern_hits,
        "freshness": "fresh" if extra_score else "unknown",
        "source_verified": bool(new_files),
    }
    alert["priority"] = assess_priority(alert)
    return alert


def _process_pending_sources(
    state: dict[str, Any],
    pools: dict[int, RpcPool],
    protocols: list[dict[str, Any]] | None,
    now_ts: int,
) -> int:
    pending: dict[str, dict[str, Any]] = state.setdefault("pending_sources", {})
    expired: list[dict[str, Any]] = state.setdefault("expired_unverified", [])
    resolved_count = 0

    for key in list(pending.keys()):
        entry = pending[key]
        first_ts = int(entry.get("first_seen_ts") or now_ts)
        attempts = int(entry.get("attempts") or 0)
        last_try = int(entry.get("last_attempt_ts") or 0)

        if now_ts - first_ts > PENDING_MAX_AGE_SEC:
            expired.append(entry)
            pending.pop(key, None)
            continue

        wait_sec = PENDING_BACKOFF_SECS[min(attempts, len(PENDING_BACKOFF_SECS) - 1)]
        if now_ts - last_try < wait_sec:
            continue

        cid = int(entry["chain_id"])
        chain = EVM_CHAINS.get(cid)
        pool = pools.get(cid)
        if not chain or not pool:
            continue

        entry["attempts"] = attempts + 1
        entry["last_attempt_ts"] = now_ts

        res = fetch_verified_sources_detailed(cid, entry["new_impl"])
        if res.status != "found" or not res.files:
            continue

        old_impl = entry.get("old_impl") or ""
        old_files = fetch_verified_sources_detailed(cid, old_impl).files if old_impl else {}
        ev = ClassifiedEvent(
            classification=entry["classification"],
            chain_id=cid,
            proxy_address=entry["proxy_address"],
            old_impl=old_impl,
            new_impl=entry["new_impl"],
            block_number=int(entry["block_number"]),
            tx_hash=entry["tx_hash"],
            log_index=0,
            topic0="",
        )
        val = estimate_usd_value(pool, cid, ev.proxy_address, protocols=protocols)
        alert = _build_upgrade_alert(
            ev, chain, pool, val, old_files, res.files, res.match_quality, res.provider, "UPGRADE_VERIFIED"
        )
        if _passes_value_and_score(val, alert["signal_score"]):
            enqueue_alert(state, alert)
        pending.pop(key, None)
        resolved_count += 1

    return resolved_count


def _check_watched_proxies_and_metamorphic(
    state: dict[str, Any],
    pools: dict[int, RpcPool],
    now_ts: int,
) -> list[dict[str, Any]]:
    """Poll watched_proxies slots for silent upgrades + 1h metamorphic code-hash rechecks."""
    alerts: list[dict[str, Any]] = []
    watched: dict[str, dict[str, Any]] = state.setdefault("watched_proxies", {})
    for key, meta in list(watched.items()):
        cid = int(meta.get("chain_id") or 0)
        pool = pools.get(cid)
        chain = EVM_CHAINS.get(cid)
        if not pool or not chain:
            continue
        addr = meta.get("proxy_address", "")
        stored_impl = meta.get("impl", "")
        if not addr or not stored_impl:
            continue
        try:
            cur_impl = extract_address_from_word(pool.get_storage_at(addr, EIP1967_IMPL_SLOT, "latest"))
        except RpcError:
            continue
        if cur_impl and cur_impl != stored_impl:
            seen_key = f"{cid}:{addr}:{stored_impl}:{cur_impl}"
            if seen_key not in state.get("seen_upgrades_map", {}):
                state.setdefault("seen_upgrades_map", {})[seen_key] = now_ts
                meta["impl"] = cur_impl
                alerts.append(
                    {
                        "alert_type": "SILENT_UPGRADE",
                        "dedupe_key": f"silent:{seen_key}",
                        "classification": "SILENT_UPGRADE",
                        "chain_id": cid,
                        "chain_name": chain.name,
                        "proxy_address": addr,
                        "old_impl": stored_impl,
                        "new_impl": cur_impl,
                        "deth_url": chain.deth_url_template.format(address=cur_impl),
                        "explorer_url": chain.explorer_url_template.format(address=addr),
                    }
                )

    # 1h metamorphic code-hash recheck
    meta_watch: dict[str, dict[str, Any]] = state.setdefault("metamorphic_watchlist", {})
    for key in list(meta_watch.keys()):
        entry = meta_watch[key]
        if entry.get("checked"):
            continue
        if now_ts - int(entry.get("ts") or 0) < 3600:
            continue
        cid = int(entry.get("chain_id") or 0)
        pool = pools.get(cid)
        chain = EVM_CHAINS.get(cid)
        if not pool or not chain:
            continue
        try:
            new_hash = code_keccak(pool.get_code(entry["impl"], "latest"))
        except RpcError:
            continue
        entry["checked"] = True
        if new_hash and entry.get("code_hash") and new_hash != entry["code_hash"]:
            alerts.append(
                {
                    "alert_type": "METAMORPHIC_REDEPLOY",
                    "dedupe_key": f"metamorphic:{cid}:{entry['impl']}:{new_hash}",
                    "chain_id": cid,
                    "chain_name": chain.name,
                    "proxy_address": entry.get("proxy_address", ""),
                    "old_impl": entry["impl"],
                    "new_impl": entry["impl"],
                    "deth_url": chain.deth_url_template.format(address=entry["impl"]),
                    "explorer_url": chain.explorer_url_template.format(address=entry["impl"]),
                }
            )
    return alerts


def _split_logs_by_block_groups(
    logs: list[dict[str, Any]],
    blk_start: int,
    blk_end: int,
    max_logs: int = 200,
) -> list[tuple[int, int, list[dict[str, Any]]]]:
    """
    Partition sorted logs across [blk_start, blk_end] into block-aligned slices
    of roughly max_logs so dense burst runs checkpoint progress every few seconds
    without splitting any single block across slices.
    """
    if len(logs) <= max_logs:
        return [(blk_start, blk_end, logs)]

    by_block: dict[int, list[dict[str, Any]]] = {}
    for lg in logs:
        blk = int(str(lg.get("blockNumber") or "0x0"), 16)
        by_block.setdefault(blk, []).append(lg)

    groups: list[tuple[int, int, list[dict[str, Any]]]] = []
    cur_start = blk_start
    cur_logs: list[dict[str, Any]] = []
    last_blk = blk_start - 1

    for blk in sorted(by_block):
        blk_logs = by_block[blk]
        if cur_logs and len(cur_logs) + len(blk_logs) > max_logs:
            groups.append((cur_start, last_blk, cur_logs))
            cur_start = last_blk + 1
            cur_logs = []
        cur_logs.extend(blk_logs)
        last_blk = blk

    if cur_logs:
        groups.append((cur_start, blk_end, cur_logs))
    elif cur_start <= blk_end:
        groups.append((cur_start, blk_end, []))
    return groups


def scan_all_chains(
    state: dict[str, Any],
    protocols: list[dict[str, Any]] | None = None,
    now: int | None = None,
    run_deadline: float | None = None,
) -> tuple[list[ScanResult], dict[str, Any]]:
    """
    Scan Ethereum, Optimism, Base, and Arbitrum for upgrades and timelock queues.
    Returns (scan_results, stats_dict). Never silently skips block ranges.
    """
    now_ts = now or int(time.time())
    deadline = run_deadline or (time.monotonic() + RUN_TIME_BUDGET_SEC)
    cursors: dict[str, dict[str, Any]] = state.setdefault("cursors", {})
    seen_map: dict[str, int] = state.setdefault("seen_upgrades_map", {})
    pending: dict[str, dict[str, Any]] = state.setdefault("pending_sources", {})
    watched: dict[str, dict[str, Any]] = state.setdefault("watched_proxies", {})
    meta_watch: dict[str, dict[str, Any]] = state.setdefault("metamorphic_watchlist", {})

    results: list[ScanResult] = []
    pools: dict[int, RpcPool] = {}
    stats: dict[str, Any] = {
        "class_counts": {},
        "digest_collapses": [],
        "timelock_scheduled": 0,
        "timelock_upgrades": 0,
        "pending_resolved": 0,
        "degraded_notes": [],
    }

    for cid, chain in EVM_CHAINS.items():
        pool = RpcPool(cid)
        pools[cid] = pool

        try:
            head = pool.block_number()
        except RpcError as exc:
            results.append(ScanResult(cid, 0, 0, ok=False, error=f"eth_blockNumber failed: {exc}"))
            continue

        finalized_head = max(0, head - chain.confirmations)
        cur_entry = cursors.get(str(cid))
        if isinstance(cur_entry, dict) and isinstance(cur_entry.get("last_finalized_scanned"), int):
            last_done = int(cur_entry["last_finalized_scanned"])
            # Overlap by confirmations for reorg safety
            from_block = max(0, last_done - chain.confirmations + 1)
        else:
            lookback_blocks = int((FIRST_RUN_LOOKBACK_HOURS * 3600) / chain.block_time_sec)
            from_block = max(0, finalized_head - lookback_blocks)

        max_catchup_blocks = int((MAX_CATCHUP_HOURS * 3600) / chain.block_time_sec)
        # One chunk. A chain that is further behind keeps its checkpoint and
        # does not fail the run or skip ahead to the head.
        step_blocks = max(pool.max_chunks.get(pool.urls[0], 1000) * 3, 2000)
        scan_end = finalized_head
        catchup_note = ""
        gap = finalized_head - from_block
        if gap > max_catchup_blocks:
            scan_end = min(finalized_head, from_block + step_blocks - 1)
            remaining = finalized_head - scan_end
            catchup_note = (
                f"Catch-up gap ({gap} blocks) exceeds MAX_CATCHUP_HOURS={MAX_CATCHUP_HOURS}; "
                f"scanned bounded chunk through {scan_end}, remaining gap {remaining} blocks, "
                f"checkpoint not moved to head"
            )
            print(f"[proxy_diff] chain {cid}: {catchup_note}")

        if from_block > scan_end:
            results.append(ScanResult(cid, from_block, scan_end, ok=True, logs_count=0, error=catchup_note))
            continue

        # Process in manageable sub-windows so partial progress is always persisted
        cursor_blk = from_block
        chain_logs_total = 0
        chain_failed_err = ""

        while cursor_blk <= scan_end:
            if time.monotonic() >= deadline:
                chain_failed_err = f"Run time budget exceeded at block {cursor_blk}"
                break

            sub_end = min(cursor_blk + step_blocks - 1, scan_end)
            try:
                logs = fetch_upgrade_logs(pool, cursor_blk, sub_end)
                tl_upgrades, tl_count = scan_timelock_range(pool, cursor_blk, sub_end, state)
                stats["timelock_scheduled"] += tl_count
                stats["timelock_upgrades"] += len(tl_upgrades)
            except RpcError as exc:
                chain_failed_err = str(exc)
                break

            chain_logs_total += len(logs)
            log_groups = _split_logs_by_block_groups(logs, cursor_blk, sub_end, max_logs=200)

            for grp_start, grp_end, grp_logs in log_groups:
                if time.monotonic() >= deadline:
                    chain_failed_err = f"Run time budget exceeded at block {grp_start}"
                    break

                # Classify logs in batches of 40 (using batch_size=20), checking deadline inside
                classified: list[ClassifiedEvent] = []
                deadline_hit_at: int | None = None
                for b_start in range(0, len(grp_logs), 40):
                    if time.monotonic() >= deadline:
                        first_unproc_blk = int(str(grp_logs[b_start].get("blockNumber") or "0x0"), 16)
                        deadline_hit_at = max(grp_start - 1, first_unproc_blk - 1)
                        break
                    batch_events = classify_logs_batched(pool, grp_logs[b_start : b_start + 40])
                    for ev in batch_events:
                        stats["class_counts"][ev.classification] = stats["class_counts"].get(ev.classification, 0) + 1
                        if ev.classification == "UNKNOWN_RETRY":
                            chain_failed_err = f"Slot read failed at block {ev.block_number}: {ev.error}"
                            break
                        classified.append(ev)
                    if chain_failed_err:
                        break

                if chain_failed_err:
                    break

                non_deploy, collapses = collapse_deploy_floods(classified)
                stats["digest_collapses"].extend(collapses)

                for ev in non_deploy:
                    if time.monotonic() >= deadline:
                        deadline_hit_at = max(grp_start - 1, ev.block_number - 1)
                        break
                    if ev.classification == "REEMIT_SAME":
                        continue
                    if ev.dedupe_key in seen_map:
                        continue

                    # OTHER_EMITTER (non-EIP-1967): only surface/record if USD value >= MIN_TARGET_USD
                    if ev.classification == "OTHER_EMITTER":
                        other_seen = state.setdefault("seen_other_emitters", {})
                        if ev.dedupe_key in other_seen:
                            continue
                        other_seen[ev.dedupe_key] = now_ts
                        val = estimate_usd_value(pool, cid, ev.proxy_address, protocols=protocols)
                        if val.unpriced or val.usd_value < MIN_TARGET_USD:
                            continue
                    else:
                        val = estimate_usd_value(pool, cid, ev.proxy_address, protocols=protocols)

                    seen_map[ev.dedupe_key] = now_ts

                    # Track watched proxy & 1h metamorphic hash
                    if ev.classification in {"REAL_UPGRADE", "BEACON_REPOINT", "BEACON_IMPL_UPGRADE"}:
                        watched[f"{cid}:{ev.proxy_address}"] = {
                            "chain_id": cid,
                            "proxy_address": ev.proxy_address,
                            "impl": ev.new_impl,
                            "ts": now_ts,
                        }
                        try:
                            chash = code_keccak(pool.get_code(ev.new_impl, ev.block_number))
                            if chash:
                                meta_watch[f"{cid}:{ev.new_impl}"] = {
                                    "chain_id": cid,
                                    "proxy_address": ev.proxy_address,
                                    "impl": ev.new_impl,
                                    "code_hash": chash,
                                    "ts": now_ts,
                                    "checked": False,
                                }
                        except RpcError:
                            pass

                    new_res = fetch_verified_sources_detailed(cid, ev.new_impl)
                    old_files = fetch_verified_sources_detailed(cid, ev.old_impl).files if ev.old_impl else {}

                    if new_res.status != "found":
                        # Queue for retry (5m..6h up to 72h) and fire SOURCE_PENDING alert if valuable
                        pending[ev.dedupe_key] = {
                            "chain_id": cid,
                            "classification": ev.classification,
                            "proxy_address": ev.proxy_address,
                            "old_impl": ev.old_impl,
                            "new_impl": ev.new_impl,
                            "block_number": ev.block_number,
                            "tx_hash": ev.tx_hash,
                            "first_seen_ts": now_ts,
                            "last_attempt_ts": now_ts,
                            "attempts": 0,
                        }
                        alert = _build_upgrade_alert(
                            ev, chain, pool, val, old_files, {}, "", new_res.status, "SOURCE_PENDING"
                        )
                        if val.usd_value >= MIN_TARGET_USD or (val.unpriced and UNPRICED_POLICY == "alert"):
                            enqueue_alert(state, alert)
                        continue

                    alert = _build_upgrade_alert(
                        ev,
                        chain,
                        pool,
                        val,
                        old_files,
                        new_res.files,
                        new_res.match_quality,
                        new_res.provider,
                        "REAL_UPGRADE",
                    )
                    if _passes_value_and_score(val, alert["signal_score"]):
                        enqueue_alert(state, alert)

                # Enqueue decoded timelock upgrades belonging to this group slice
                for tl in tl_upgrades:
                    if not (grp_start <= tl.block_number <= grp_end):
                        continue
                    tl_key = f"timelock:{cid}:{tl.op_id or tl.tx_hash}"
                    if tl_key in seen_map:
                        continue
                    seen_map[tl_key] = now_ts
                    val = estimate_usd_value(pool, cid, tl.proxy_address, protocols=protocols)
                    if not val.unpriced and val.usd_value < MIN_TARGET_USD:
                        continue
                    if val.unpriced and UNPRICED_POLICY != "alert":
                        continue
                    cur_impl = tl.extra.get("current_impl", "")
                    old_files = fetch_verified_sources_detailed(cid, cur_impl).files if cur_impl else {}
                    new_res = fetch_verified_sources_detailed(cid, tl.new_impl)
                    score_val = 0
                    signals: list[str] = []
                    diff_txt = ""
                    if new_res.status == "found" and old_files:
                        diff_rep = compute_normalized_diff(old_files, new_res.files, cur_impl, tl.new_impl)
                        diff_txt = diff_rep.diff_text
                        sr = score_upgrade(old_files, new_res.files)
                        score_val = sr.score
                        signals = sr.signals
                    enqueue_alert(
                        state,
                        {
                            "alert_type": "UPGRADE_QUEUED",
                            "dedupe_key": tl_key,
                            "chain_id": cid,
                            "chain_name": chain.name,
                            "proxy_address": tl.proxy_address,
                            "timelock_address": tl.timelock_address,
                            "old_impl": cur_impl or "Unknown",
                            "new_impl": tl.new_impl,
                            "delay_sec": tl.delay_sec,
                            "op_id": tl.op_id,
                            "signature": tl.signature,
                            "diff_text": diff_txt,
                            "signal_score": score_val,
                            "risk_signals": signals,
                            "usd_value": val.usd_value,
                            "value_source": val.value_source,
                            "top_holdings": val.top_holdings,
                            "deth_url": chain.deth_url_template.format(address=tl.new_impl),
                            "explorer_url": chain.explorer_url_template.format(address=tl.proxy_address),
                        },
                    )

                # Advance cursor ONLY up to last fully processed block of this group
                done_block = deadline_hit_at if deadline_hit_at is not None else grp_end
                if done_block >= grp_start:
                    record_scanned_range(state, cid, grp_start, done_block)
                    cursors[str(cid)] = {"last_finalized_scanned": done_block, "updated": now_ts}
                if deadline_hit_at is not None:
                    chain_failed_err = f"Run time budget exceeded at block {done_block + 1}"
                    break

            if chain_failed_err:
                break
            cursor_blk = sub_end + 1

        if chain_failed_err:
            err = chain_failed_err
            if catchup_note:
                err = f"{chain_failed_err}; {catchup_note}"
            results.append(
                ScanResult(
                    cid,
                    from_block,
                    scan_end,
                    ok=False,
                    error=err,
                    logs_count=chain_logs_total,
                    degraded_notes=pool.degraded_notes,
                )
            )
        else:
            results.append(
                ScanResult(
                    cid,
                    from_block,
                    scan_end,
                    ok=True,
                    error=catchup_note,
                    logs_count=chain_logs_total,
                    degraded_notes=pool.degraded_notes,
                )
            )
        stats["degraded_notes"].extend(pool.degraded_notes)

    stats["pending_resolved"] = _process_pending_sources(state, pools, protocols, now_ts)
    for extra_alert in _check_watched_proxies_and_metamorphic(state, pools, now_ts):
        enqueue_alert(state, extra_alert)

    return results, stats
