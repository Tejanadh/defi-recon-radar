"""Tests for RpcPool failover, chunk halving, and loud degradation."""

from unittest.mock import patch

import pytest

from src import main as radar_main
from src.rpc import RpcError, RpcPool, ScanResult


def test_rpc_failover_on_32701():
    pool = RpcPool(
        1,
        urls=["https://bad.example", "https://good.example"],
        chunks=[100, 100],
        cross_check_rate=0.0,
    )

    def fake_single(url, method, params):
        if "bad" in url:
            err = RpcError("Please specify an address")
            err.rpc_code = -32701
            raise err
        return [{"blockNumber": "0x10"}]

    with patch.object(pool, "_single_rpc_call", side_effect=fake_single):
        logs = pool.get_logs_chunk(10, 20, [["0xabc"]])
        assert len(logs) == 1


def test_rpc_chunk_halving_on_range_too_large():
    pool = RpcPool(1, urls=["https://cap.example"], chunks=[1000], cross_check_rate=0.0)
    seen_ranges = []

    def fake_single(url, method, params):
        f = params[0]
        span = int(f["toBlock"], 16) - int(f["fromBlock"], 16) + 1
        seen_ranges.append(span)
        if span > 300:
            err = RpcError("query returned more than 1000 results / block range too large")
            err.rpc_code = -32005
            err.rpc_msg = "block range too large"
            raise err
        return []

    with patch.object(pool, "_single_rpc_call", side_effect=fake_single):
        pool.get_logs_chunk(1, 500, [["0xabc"]])

    assert 1000 not in seen_ranges
    assert pool.max_chunks["https://cap.example"] <= 250


def test_all_endpoints_down_exits_nonzero_and_alerts_telegram(tmp_path):
    state_file = tmp_path / "seen_state.json"
    sent_msgs = []

    with (
        patch("src.main.load_state", return_value={"degraded_alert_ts": {}}),
        patch("src.main.save_state"),
        patch("src.main.fetch_recent_hacks", return_value=([], [])),
        patch("src.main.fetch_protocols_list", return_value=[]),
        patch("src.main.scan_fresh_verified", return_value=[]),
        patch(
            "src.main.scan_all_chains",
            return_value=([ScanResult(1, 100, 200, ok=False, error="All RPCs failed")], {
                "class_counts": {},
                "digest_collapses": [],
                "timelock_scheduled": 0,
                "timelock_upgrades": 0,
                "degraded_notes": [],
            }),
        ),
        patch("src.main.send_message", side_effect=lambda m: sent_msgs.append(m) or True),
    ):
        rc = radar_main.run_pipeline()

    assert rc == 1
    assert any("RADAR DEGRADED" in m for m in sent_msgs)
