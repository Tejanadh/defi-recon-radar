"""Tests for contagion alert chain, vector, loss threshold, and deduplication filters."""

from unittest.mock import patch

from src.hacks import fetch_recent_hacks, is_contagion_alert_eligible
from src.state import DEFAULT_STATE


def _fresh_state():
    return {
        k: (dict(v) if isinstance(v, dict) else (list(v) if isinstance(v, list) else v))
        for k, v in DEFAULT_STATE.items()
    }


def test_contagion_filter_rules():
    # Drops ICP exploit
    assert not is_contagion_alert_eligible(
        {"name": "ICPSwap", "chains": ["ICP"], "amount_usd": 2_000_000, "classification": "Protocol Logic", "technique": "Math"}
    )
    # Drops 50k Ethereum exploit (< 100k)
    assert not is_contagion_alert_eligible(
        {"name": "SmallEth", "chains": ["Ethereum"], "amount_usd": 50_000, "classification": "Protocol Logic", "technique": "Reentrancy"}
    )
    # Keeps 2.5M Solana exploit
    assert is_contagion_alert_eligible(
        {"name": "BigSol", "chains": ["Solana"], "amount_usd": 2_500_000, "classification": "Protocol Logic", "technique": "Unknown"}
    )
    # Drops Undisclosed key compromise
    assert not is_contagion_alert_eligible(
        {"name": "KeysLost", "chains": ["Ethereum"], "amount_usd": 0.0, "classification": "Key Compromise", "technique": "Private Key Compromised"}
    )
    # Keeps Undisclosed code exploit on EVM/Solana + handles BNB/BSC alias case-insensitively
    assert is_contagion_alert_eligible(
        {"name": "UndiscCode", "chains": ["bnb chain"], "amount_usd": 0.0, "classification": "Protocol Logic", "technique": "Unknown"}
    )


def test_contagion_sample_alerts_and_dedupe():
    now_ts = 1_765_000_000
    payload = [
        {"name": "PEAKDEFI", "date": now_ts - 100, "chains": ["Ethereum"], "amount": 33_800, "classification": "Protocol Logic", "technique": "Logic"},
        {"name": "Hydration Lending", "date": now_ts - 200, "chains": ["Hydration"], "amount": 2_230_000, "classification": "Protocol Logic", "technique": "Oracle"},
        {"name": "ApeChain Bridge", "date": now_ts - 300, "chains": ["ApeChain", "Ethereum"], "amount": 9_870_000, "classification": "Token & Share Accounting", "technique": "Unbacked Mint"},
        {"name": "ICPSwap", "date": now_ts - 400, "chains": ["ICP"], "amount": 11_700, "classification": "Protocol Logic", "technique": "Bug"},
        {"name": "POTS Money", "date": now_ts - 500, "chains": ["BSC"], "amount": 5_720_000, "classification": "Key Compromise", "technique": "Private Key Compromised"},
        {"name": "DiversiFi", "date": now_ts - 600, "chains": ["Solana"], "amount": 353_000, "classification": "Frontend & Infrastructure", "technique": "Supply Chain Attack"},
        {"name": "Bullpen", "date": now_ts - 700, "chains": ["Solana"], "amount": 2_570_000, "classification": "Protocol Logic", "technique": "Unknown"},
    ]

    class _MockResp:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    st = _fresh_state()
    with patch("src.hacks.requests.get", return_value=_MockResp()):
        new1, _recent1 = fetch_recent_hacks(st, now=now_ts)
        # Re-running across runs with persisted state must dedupe completely
        new2, _recent2 = fetch_recent_hacks(st, now=now_ts + 1800)

    assert [h["name"] for h in new1] == ["ApeChain Bridge", "Bullpen"]
    assert new2 == []
