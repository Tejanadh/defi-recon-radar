"""Tests for stateless DeFiLlama change_1h / change_1d surge detection."""

from src.radar import evaluate_protocols_payload


def test_radar_surge_with_nulls_and_cooldown():
    payload = [
        {
            "slug": "good-surge",
            "name": "GoodSurge",
            "chains": ["Base"],
            "tvl": 1_000_000,
            "change_1h": None,
            "change_1d": 42.5,
            "listedAt": 1_700_000_000,
        },
        {
            "slug": "null-changes",
            "name": "NullChanges",
            "chains": ["Ethereum"],
            "tvl": 2_000_000,
            "change_1h": None,
            "change_1d": None,
            "listedAt": 1_700_000_000,
        },
        {
            "slug": "small-move",
            "name": "SmallMove",
            "chains": ["Arbitrum"],
            "tvl": 2_000_000,
            "change_1h": 2.0,
            "change_1d": 10.0,
            "listedAt": 1_700_000_000,
        },
    ]
    state = {"seen_slugs": [], "tvl_surge_last_alert": {}}
    alerts = evaluate_protocols_payload(payload, state, now=1_750_000_000)
    assert len(alerts) == 1
    assert alerts[0]["slug"] == "good-surge"
    assert alerts[0]["alert_type"] == "TVL_SURGE"

    # Immediate rerun is suppressed by 12h cooldown
    alerts2 = evaluate_protocols_payload(payload, state, now=1_750_000_600)
    assert alerts2 == []
