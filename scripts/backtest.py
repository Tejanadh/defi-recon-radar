"""W10a Backtest harness: replay frozen historical windows against independent GT oracle."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import pathlib
import random
import sys
from typing import Any
from unittest.mock import patch

from src.config import EVM_CHAINS
from src.health import find_gaps
from src.proxy_diff import scan_all_chains
from src.rpc import RpcError
from src.state import DEFAULT_STATE
from tests.gt_oracle import classify_gt_log, fetch_logs_two_providers, _rpc

REAL_CLASSES = {"real_upgrade", "beacon_impl_upgrade", "beacon_repoint"}


def _fresh_state() -> dict[str, Any]:
    return {
        k: (dict(v) if isinstance(v, dict) else (list(v) if isinstance(v, list) else v))
        for k, v in DEFAULT_STATE.items()
    }


def _build_or_load_window(
    chains: list[int],
    hours: int,
    window_file: pathlib.Path,
    refresh: bool,
) -> tuple[dict[str, Any], dict[int, list[dict[str, Any]]]]:
    if window_file.exists() and not refresh:
        win = json.loads(window_file.read_text(encoding="utf-8"))
    else:
        win = {}
        for cid in chains:
            cfg = EVM_CHAINS[cid]
            head_hex = _rpc(cfg.rpc_urls[0], "eth_blockNumber", [])
            head = int(head_hex, 16)
            end_b = max(0, head - 200)
            span = int((hours * 3600) / cfg.block_time_sec)
            start_b = max(0, end_b - span)
            win[str(cid)] = {"start_block": start_b, "end_block": end_b}
        window_file.parent.mkdir(parents=True, exist_ok=True)
        window_file.write_text(json.dumps(win, indent=2), encoding="utf-8")

    gt_by_chain: dict[int, list[dict[str, Any]]] = {}
    for cid in chains:
        cfg = EVM_CHAINS[cid]
        cache_fp = window_file.parent / f"gt_logs_{cid}.json"
        if cache_fp.exists() and not refresh:
            gt_by_chain[cid] = json.loads(cache_fp.read_text(encoding="utf-8"))
        else:
            w = win[str(cid)]
            raw_logs = fetch_logs_two_providers(
                list(cfg.rpc_urls), list(cfg.rpc_chunks), w["start_block"], w["end_block"]
            )
            print(f"[backtest] {cfg.name}: fetched {len(raw_logs)} GT logs, classifying...", flush=True)
            with ThreadPoolExecutor(max_workers=8) as pool:
                classified = list(pool.map(lambda lg: classify_gt_log(cfg.rpc_urls[0], lg), raw_logs))
            cache_fp.write_text(json.dumps(classified, indent=2), encoding="utf-8")
            gt_by_chain[cid] = classified
    return win, gt_by_chain


def _replay_chain(
    cid: int,
    window: dict[str, int],
    gt_rows: list[dict[str, Any]],
    *,
    strict_timing: bool = False,
    chaos: bool = False,
) -> dict[str, Any]:
    cfg = EVM_CHAINS[cid]
    start_b = window["start_block"]
    end_b = window["end_block"]
    step = max(1, int((15 * 60) / cfg.block_time_sec))

    state = _fresh_state()
    state["cursors"][str(cid)] = {"last_finalized_scanned": start_b - 1, "updated": 0}
    raw_logs = [r["log"] for r in gt_rows]
    gt_by_key = {f"{r['proxy']}:{r['new_impl']}": r for r in gt_rows}
    rng = random.Random(42)

    delayed_impls = {
        r["new_impl"] for r in gt_rows if r["gt_class"] in REAL_CLASSES and rng.random() < 0.30
    }

    def fake_logs(pool, f, t):
        return [lg for lg in raw_logs if f <= int(lg["blockNumber"], 16) <= t]

    def fake_storage(self, addr, slot, blk):
        for r in gt_rows:
            if r["proxy"] == addr.lower() and r["block"] == blk:
                return "0x" + r["new_impl"][2:].rjust(64, "0") if r["new_impl"] else "0x" + "00" * 32
            if r["proxy"] == addr.lower() and r["block"] - 1 == blk:
                return "0x" + r["old_impl"][2:].rjust(64, "0") if r["old_impl"] else "0x" + "00" * 32
        return "0x" + "00" * 32

    def fake_code(self, addr, blk):
        for r in gt_rows:
            if r["proxy"] == addr.lower() and r["block"] - 1 == blk:
                return "0x" if r["gt_class"] == "deploy_init" else "0x60806040"
        return "0x60806040"

    from src.value import ValueResult

    fake_val = ValueResult(usd_value=1_000_000.0, value_source="protocol_tvl", unpriced=False)
    cur_head = start_b + cfg.confirmations
    run_idx = 0
    degraded_runs = 0

    old_impls = {r["old_impl"].lower() for r in gt_rows if r.get("old_impl")}

    while cur_head <= end_b + cfg.confirmations:
        run_idx += 1
        fake_head = min(cur_head, end_b + cfg.confirmations)

        def fake_src(chain_id, addr):
            from src.sources import SourceFetchResult
            low = addr.lower()
            if strict_timing and low in delayed_impls and run_idx <= 2:
                return SourceFetchResult(status="not_verified")
            if low in old_impls:
                return SourceFetchResult(
                    files={"src/Impl.sol": "contract Impl { uint256 public version = 1; }"},
                    provider="sourcify_v2",
                    status="found",
                    match_quality="exact",
                )
            return SourceFetchResult(
                files={"src/Impl.sol": "contract Impl { uint256 public version = 2; function convertToShares(uint256 a) external pure returns (uint256) { return a; } }"},
                provider="sourcify_v2",
                status="found",
                match_quality="exact",
            )

        with (
            patch("src.proxy_diff.EVM_CHAINS", {cid: cfg}),
            patch("src.rpc.RpcPool.block_number", side_effect=(RpcError("chaos") if (chaos and 2 <= run_idx <= 4) else lambda: fake_head) if callable else None),
        ):
            pass
        # Clean patch without nested ternary confusion
        if chaos and 2 <= run_idx <= 4:
            with (
                patch("src.proxy_diff.EVM_CHAINS", {cid: cfg}),
                patch("src.rpc.RpcPool.block_number", side_effect=RpcError("chaos outage")),
            ):
                res, _ = scan_all_chains(state, protocols=[], now=1_700_000_000 + run_idx * 900)
                if not res[0].ok:
                    degraded_runs += 1
        else:
            with (
                patch("src.proxy_diff.EVM_CHAINS", {cid: cfg}),
                patch("src.rpc.RpcPool.block_number", return_value=fake_head),
                patch("src.proxy_diff.fetch_upgrade_logs", side_effect=fake_logs),
                patch("src.proxy_diff.scan_timelock_range", return_value=([], 0)),
                patch("src.rpc.RpcPool.get_storage_at", fake_storage),
                patch("src.rpc.RpcPool.get_code", fake_code),
                patch("src.proxy_diff.estimate_usd_value", return_value=fake_val),
                patch("src.proxy_diff.fetch_verified_sources_detailed", side_effect=fake_src),
            ):
                scan_all_chains(state, protocols=[], now=1_700_000_000 + run_idx * 900)

        cur_head += step

    alerts = state.get("outbox") or []
    alerted_keys = {f"{a['proxy_address']}:{a['new_impl']}" for a in alerts}
    gt_real = [r for r in gt_rows if r["gt_class"] in REAL_CLASSES]
    gt_deploy = [r for r in gt_rows if r["gt_class"] == "deploy_init"]

    tp = sum(1 for r in gt_real if f"{r['proxy']}:{r['new_impl']}" in alerted_keys)
    fn = len(gt_real) - tp
    fp = sum(
        1 for a in alerts
        if gt_by_key.get(f"{a['proxy_address']}:{a['new_impl']}", {}).get("gt_class") not in REAL_CLASSES
    )
    deploy_leaks = sum(
        1 for a in alerts
        if gt_by_key.get(f"{a['proxy_address']}:{a['new_impl']}", {}).get("gt_class") == "deploy_init"
    )
    recall = (tp / (tp + fn)) if (tp + fn) > 0 else 1.0
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else 1.0

    return {
        "chain_id": cid,
        "name": cfg.name,
        "gt_logs": len(gt_rows),
        "gt_real": len(gt_real),
        "gt_deploy": len(gt_deploy),
        "alerts": len(alerts),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": recall,
        "precision": precision,
        "deploy_leaks": deploy_leaks,
        "gaps": len(find_gaps(state, cid)),
        "degraded_runs": degraded_runs,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chains", default="1,10,8453,42161")
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--window-file", default="tests/fixtures/backtest_window.json")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--chaos", action="store_true")
    args = parser.parse_args()

    chains = [int(x) for x in args.chains.split(",") if x.strip()]
    win, gt_by_chain = _build_or_load_window(chains, args.hours, pathlib.Path(args.window_file), args.refresh)

    print("chain | GT_logs | GT_real | GT_deploy | alerts | TP | FP | FN | recall | prec | leaks | status")
    print("-" * 100)
    hard_fail = False
    md_lines = ["# Backtest Report\n", "| Chain | GT Logs | GT Real | GT Deploy | Alerts | TP | FP | FN | Recall | Precision | Deploy Leaks | Status |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]

    for cid in chains:
        m = _replay_chain(cid, win[str(cid)], gt_by_chain[cid], strict_timing=False, chaos=args.chaos)
        m_strict = _replay_chain(cid, win[str(cid)], gt_by_chain[cid], strict_timing=True, chaos=False)

        if m["gt_real"] < 10:
            status = "INSUFFICIENT_SAMPLE"
        elif (
            m["recall"] >= 0.95
            and m_strict["recall"] >= 0.95
            and m["precision"] >= 0.80
            and m["deploy_leaks"] == 0
            and m["gaps"] == 0
        ):
            status = "PASS"
        else:
            status = "FAIL"
            hard_fail = True

        print(
            f"{m['name']:10s} | {m['gt_logs']:7d} | {m['gt_real']:7d} | {m['gt_deploy']:9d} | "
            f"{m['alerts']:6d} | {m['tp']:2d} | {m['fp']:2d} | {m['fn']:2d} | "
            f"{m['recall']:6.2%} | {m['precision']:5.2%} | {m['deploy_leaks']:5d} | {status}"
        )
        md_lines.append(
            f"| {m['name']} | {m['gt_logs']} | {m['gt_real']} | {m['gt_deploy']} | {m['alerts']} | "
            f"{m['tp']} | {m['fp']} | {m['fn']} | {m['recall']:.2%} | {m['precision']:.2%} | {m['deploy_leaks']} | {status} |"
        )

    pathlib.Path("docs/backtest_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return 1 if hard_fail else 0


if __name__ == "__main__":
    sys.exit(main())
