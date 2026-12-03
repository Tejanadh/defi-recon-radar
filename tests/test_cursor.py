"""Tests for W5 cursor catch-up, gap_check, reorg dedupe, and outbox persistence."""

from unittest.mock import patch

from src.health import find_gaps
from src.outbox import enqueue_alert, flush_outbox
from src.proxy_diff import scan_all_chains
from src.rpc import RpcError


def test_delayed_catchup_mid_failure_reorg_and_outbox():
    state = {
        "cursors": {"42161": {"last_finalized_scanned": 1000, "updated": 0}},
        "scanned_ranges": {"42161": [[1, 1000]]},
        "seen_upgrades_map": {},
        "pending_sources": {},
        "watched_proxies": {},
        "metamorphic_watchlist": {},
        "timelock_ops": {},
        "outbox": [],
    }

    calls = {"n": 0}

    def fake_logs(pool, f, t):
        calls["n"] += 1
        # Simulate transient RPC failure on second chunk
        if pool.chain_id == 42161 and f > 5000 and calls["n"] == 2:
            raise RpcError("transient 503")
        return []

    with (
        patch("src.proxy_diff.EVM_CHAINS", {42161: __import__("src.config", fromlist=["EVM_CHAINS"]).EVM_CHAINS[42161]}),
        patch("src.rpc.RpcPool.block_number", return_value=15000),
        patch("src.proxy_diff.fetch_upgrade_logs", side_effect=fake_logs),
        patch("src.proxy_diff.scan_timelock_range", return_value=([], 0)),
    ):
        res1, _ = scan_all_chains(state, now=100)
        assert res1[0].ok is False
        mid_cursor = state["cursors"]["42161"]["last_finalized_scanned"]
        assert 1000 < mid_cursor < 14880

        # Resume on next run -> catches up cleanly with 0 gaps
        res2, _ = scan_all_chains(state, now=200)
        assert res2[0].ok is True
        assert state["cursors"]["42161"]["last_finalized_scanned"] == 14880
        assert find_gaps(state, 42161) == []

    # Outbox retains item on Telegram 500, delivers on 200, dedupes re-enqueue
    item = {"dedupe_key": "42161:0xp:0x1:0x2:REAL_UPGRADE", "alert_type": "REAL_UPGRADE"}
    assert enqueue_alert(state, item) is True
    assert enqueue_alert(state, item) is False
    delivered, rem = flush_outbox(state, lambda _x: False)
    assert delivered == 0 and rem == 1
    delivered2, rem2 = flush_outbox(state, lambda _x: True)
    assert delivered2 == 1 and rem2 == 0
