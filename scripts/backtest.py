"""Independent live backtest: runs real scanner against live RPCs over frozen windows."""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Any
from unittest.mock import patch

from src.config import EVM_CHAINS
from src.health import find_gaps
from src.proxy_diff import scan_all_chains
from src.state import DEFAULT_STATE
from tests.gt_oracle import (
    GT_BLOCK_TIMES,
    GT_CHAIN_NAMES,
    GT_PROVIDERS,
    classify_gt_logs_batched,
    fetch_logs_two_providers,
    rpc_call,
)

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
    win = json.loads(window_file.read_text(encoding="utf-8")) if (window_file.exists() and not refresh) else {}
    gt_by_chain: dict[int, list[dict[str, Any]]] = {}

    for cid in chains:
        cache_fp = window_file.parent / f"gt_logs_{cid}.json"
        if str(cid) in win and cache_fp.exists() and not refresh:
            gt_by_chain[cid] = json.loads(cache_fp.read_text(encoding="utf-8"))
            continue

        prov_url = GT_PROVIDERS[cid][0][0]
        head = int(rpc_call(prov_url, "eth_blockNumber", []), 16)
        end_b = max(0, head - 200)

        # Widen incrementally up to 14 days (336h) with partial checkpointing
        partial_fp = window_file.parent / f"gt_logs_{cid}.partial.json"
        if partial_fp.exists() and not refresh:
            p_data = json.loads(partial_fp.read_text(encoding="utf-8"))
            classified = p_data["classified"]
            fetched_from = p_data["start_block"]
            start_b = p_data["start_block"]
            end_b = p_data["end_block"]
            cur_hours = p_data["cur_hours"]
        else:
            cur_hours = hours
            classified = []
            start_b = end_b
            fetched_from = end_b + 1

        while cur_hours <= 336:
            span = int((cur_hours * 3600) / GT_BLOCK_TIMES[cid])
            new_start = max(0, end_b - span)
            chunk_to = fetched_from - 1
            if new_start <= chunk_to:
                raw_logs = fetch_logs_two_providers(cid, new_start, chunk_to)
                print(f"[backtest] {GT_CHAIN_NAMES[cid]} (+{cur_hours}h): {len(raw_logs)} new GT logs, classifying...", flush=True)
                classified = classify_gt_logs_batched(cid, raw_logs) + classified
                fetched_from = new_start
                start_b = new_start
                window_file.parent.mkdir(parents=True, exist_ok=True)
                partial_fp.write_text(
                    json.dumps({"start_block": start_b, "end_block": end_b, "cur_hours": cur_hours, "classified": classified}),
                    encoding="utf-8",
                )
            real_n = sum(1 for r in classified if r["gt_class"] in REAL_CLASSES)
            print(f"[backtest] {GT_CHAIN_NAMES[cid]} ({cur_hours}h total): real_upgrades={real_n}/10", flush=True)
            if real_n >= 10 or cur_hours >= 336:
                break
            cur_hours = min(336, cur_hours + max(hours, 8))
        if partial_fp.exists():
            partial_fp.unlink()

        win[str(cid)] = {"start_block": start_b, "end_block": end_b}
        window_file.parent.mkdir(parents=True, exist_ok=True)
        cache_fp.write_text(json.dumps(classified, indent=2), encoding="utf-8")
        gt_by_chain[cid] = classified

    window_file.write_text(json.dumps(win, indent=2), encoding="utf-8")
    return win, gt_by_chain


def _replay_chain_live(
    cid: int,
    window: dict[str, int],
    gt_rows: list[dict[str, Any]],
    step_minutes: int = 240,
) -> dict[str, Any]:
    """Run the REAL scan_all_chains code path against LIVE RPCs (only eth_blockNumber advances)."""
    cfg = EVM_CHAINS[cid]
    start_b = window["start_block"]
    end_b = window["end_block"]
    span_hours = ((end_b - start_b) * cfg.block_time_sec) / 3600.0
    eff_step_min = 480 if span_hours > 36 else step_minutes
    step = max(1, int((eff_step_min * 60) / cfg.block_time_sec))

    state = _fresh_state()
    state["cursors"][str(cid)] = {"last_finalized_scanned": start_b - 1, "updated": 0}
    run_idx = 0

    while int((state["cursors"].get(str(cid)) or {}).get("last_finalized_scanned", start_b - 1)) < end_b:
        run_idx += 1
        last_done = int((state["cursors"].get(str(cid)) or {}).get("last_finalized_scanned", start_b - 1))
        fake_head = min(last_done + step + cfg.confirmations, end_b + cfg.confirmations)
        print(
            f"[backtest] replaying {cfg.name} step {run_idx} cursor={last_done} head={fake_head}...",
            flush=True,
        )
        with (
            patch("src.proxy_diff.EVM_CHAINS", {cid: cfg}),
            patch("src.rpc.RpcPool.block_number", return_value=fake_head),
        ):
            res, _stats = scan_all_chains(state, protocols=[], now=1_700_000_000 + run_idx * 900)
            if not res[0].ok:
                if "Run time budget exceeded" in res[0].error:
                    new_done = int((state["cursors"].get(str(cid)) or {}).get("last_finalized_scanned", start_b - 1))
                    if new_done <= last_done:
                        raise RuntimeError(f"Live scan made zero progress before budget exit on {cfg.name}: {res[0].error}")
                    print(f"[backtest] {cfg.name} checkpointed at block {new_done}; resuming...", flush=True)
                    continue
                raise RuntimeError(f"Live scan failed on {cfg.name}: {res[0].error}")

    # Evaluate classified real upgrades captured by live scanner (seen_upgrades_map + watched_proxies)
    seen_keys = list((state.get("seen_upgrades_map") or {}).keys())
    detected_pairs: set[tuple[str, str]] = set()
    for k in seen_keys:
        parts = k.split(":")
        if len(parts) >= 4:
            detected_pairs.add((parts[1].lower(), parts[3].lower()))

    gt_real = [r for r in gt_rows if r["gt_class"] in REAL_CLASSES]
    gt_deploy = [r for r in gt_rows if r["gt_class"] == "deploy_init"]
    gt_by_pair = {(r["proxy"].lower(), r["new_impl"].lower()): r["gt_class"] for r in gt_rows}

    tp = sum(1 for r in gt_real if (r["proxy"].lower(), r["new_impl"].lower()) in detected_pairs)
    fn = len(gt_real) - tp
    fp = sum(1 for pair in detected_pairs if gt_by_pair.get(pair) not in REAL_CLASSES)
    deploy_leaks = sum(1 for pair in detected_pairs if gt_by_pair.get(pair) == "deploy_init")

    recall = (tp / (tp + fn)) if (tp + fn) > 0 else 1.0
    precision = (tp / (tp + fp)) if (tp + fp) > 0 else 1.0

    return {
        "chain_id": cid,
        "name": cfg.name,
        "gt_logs": len(gt_rows),
        "gt_real": len(gt_real),
        "gt_deploy": len(gt_deploy),
        "detected": len(detected_pairs),
        "outbox_alerts": len(state.get("outbox") or []),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "recall": recall,
        "precision": precision,
        "deploy_leaks": deploy_leaks,
        "gaps": len(find_gaps(state, cid)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chains", default="1,10,8453,42161")
    parser.add_argument("--hours", type=int, default=6)
    parser.add_argument("--window-file", default="tests/fixtures/backtest_window.json")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()

    chains = [int(x) for x in args.chains.split(",") if x.strip()]
    win, gt_by_chain = _build_or_load_window(chains, args.hours, pathlib.Path(args.window_file), args.refresh)

    print("chain      | GT_logs | GT_real | GT_deploy | detected | outbox | TP | FP | FN | recall  | prec   | leaks | status")
    print("-" * 116)
    hard_fail = False
    md_lines = [
        "# Live Independent Backtest Report\n",
        "| Chain | GT Logs | GT Real | GT Deploy | Detected | Outbox | TP | FP | FN | Recall | Precision | Deploy Leaks | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for cid in chains:
        m = _replay_chain_live(cid, win[str(cid)], gt_by_chain[cid])
        if m["gt_real"] < 10:
            status = "INSUFFICIENT_SAMPLE"
            hard_fail = True
        elif m["recall"] >= 0.95 and m["precision"] >= 0.80 and m["deploy_leaks"] == 0 and m["gaps"] == 0:
            status = "PASS"
        else:
            status = "FAIL"
            hard_fail = True

        print(
            f"{m['name']:10s} | {m['gt_logs']:7d} | {m['gt_real']:7d} | {m['gt_deploy']:9d} | "
            f"{m['detected']:8d} | {m['outbox_alerts']:6d} | {m['tp']:2d} | {m['fp']:2d} | {m['fn']:2d} | "
            f"{m['recall']:6.2%} | {m['precision']:6.2%} | {m['deploy_leaks']:5d} | {status}"
        )
        md_lines.append(
            f"| {m['name']} | {m['gt_logs']} | {m['gt_real']} | {m['gt_deploy']} | {m['detected']} | {m['outbox_alerts']} | "
            f"{m['tp']} | {m['fp']} | {m['fn']} | {m['recall']:.2%} | {m['precision']:.2%} | {m['deploy_leaks']} | {status} |"
        )

    pathlib.Path("docs/backtest_report.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return 1 if hard_fail else 0


if __name__ == "__main__":
    sys.exit(main())
