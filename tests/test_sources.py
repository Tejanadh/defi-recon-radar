"""Tests for source retrieval (403, 404, Cloudflare HTML, partial match, retry queue)."""

from types import SimpleNamespace
from unittest.mock import patch

from src.proxy_diff import _process_pending_sources
from src.sources import fetch_blockscout_v2, fetch_sourcify_v2, fetch_verified_sources_detailed


def _fake_resp(status_code, json_data=None, text="", headers=None):
    return SimpleNamespace(
        status_code=status_code,
        text=text,
        headers=headers or {},
        json=lambda: json_data,
        raise_for_status=lambda: (_ for _ in ()).throw(RuntimeError(f"HTTP {status_code}"))
        if status_code >= 400
        else None,
    )


def test_sourcify_404_vs_403_and_partial_match():
    with patch("src.sources.requests.get", return_value=_fake_resp(404)):
        res = fetch_sourcify_v2(1, "0x1234")
        assert res.status == "not_verified"

    with patch("src.sources.requests.get", return_value=_fake_resp(403, text="Forbidden")), patch("src.sources.time.sleep"):
        res = fetch_sourcify_v2(1, "0x1234")
        assert res.status == "outage"

    payload = {
        "runtimeMatch": "partial",
        "sources": {"src/Vault.sol": {"content": "contract Vault {}"}},
    }
    with patch("src.sources.requests.get", return_value=_fake_resp(200, json_data=payload)):
        res = fetch_sourcify_v2(1, "0x1234")
        assert res.status == "found"
        assert res.match_quality == "partial"


def test_blockscout_cloudflare_html_returns_blocked():
    html_resp = _fake_resp(
        200,
        text="<!DOCTYPE html><html><title>Just a moment...</title></html>",
        headers={"content-type": "text/html"},
    )
    with patch("src.sources.requests.get", return_value=html_resp):
        res = fetch_blockscout_v2(1, "0x1234")
        assert res.status == "blocked"


def test_pending_source_retries_404_then_200():
    state = {
        "pending_sources": {
            "1:0xproxy:0xold:0xnew": {
                "chain_id": 1,
                "classification": "REAL_UPGRADE",
                "proxy_address": "0x" + "11" * 20,
                "old_impl": "0x" + "22" * 20,
                "new_impl": "0x" + "33" * 20,
                "block_number": 1000,
                "tx_hash": "0x" + "aa" * 32,
                "first_seen_ts": 1000,
                "last_attempt_ts": 0,
                "attempts": 0,
            }
        },
        "expired_unverified": [],
        "outbox": [],
    }

    calls = {"n": 0}

    def fake_fetch(cid, addr):
        calls["n"] += 1
        if calls["n"] < 3:
            return SimpleNamespace(status="not_verified", files={}, provider="", match_quality="")
        return SimpleNamespace(
            status="found",
            files={"src/Vault.sol": "contract Vault { function deposit(uint256 a) external {} }"},
            provider="sourcify_v2",
            match_quality="exact",
        )

    fake_val = SimpleNamespace(
        usd_value=1_000_000.0,
        value_source="protocol_tvl",
        unpriced=False,
        top_holdings=[],
        protocol_name="TestVault",
        audits="0",
        audit_links=[],
    )

    with (
        patch("src.proxy_diff.fetch_verified_sources_detailed", side_effect=fake_fetch),
        patch("src.proxy_diff.estimate_usd_value", return_value=fake_val),
        patch("src.proxy_diff.MIN_SIGNAL_SCORE", 0),
    ):
        assert _process_pending_sources(state, {1: object()}, None, now_ts=1500) == 0
        assert _process_pending_sources(state, {1: object()}, None, now_ts=3000) == 0
        assert _process_pending_sources(state, {1: object()}, None, now_ts=8000) == 1
        assert len(state["outbox"]) == 1
        assert state["outbox"][0]["alert_type"] == "UPGRADE_VERIFIED"
