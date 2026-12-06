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
        {
            "slug": "tothemoon",
            "name": "Tothemoon",
            "category": "CEX",
            "chains": ["Ethereum", "Binance", "Arbitrum"],
            "tvl": 3_210_000,
            "change_1h": 17.892,
            "change_1d": -6.706,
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


def test_protocol_alert_percent_formatting():
    from unittest.mock import patch
    from src.telegram import send_protocol_alert

    captured = []
    with patch("src.telegram.send_message", side_effect=lambda txt: captured.append(txt) or True):
        ok = send_protocol_alert(
            {
                "alert_type": "TVL_SURGE",
                "name": "Topaz CL",
                "category": "Dexs",
                "chains": ["Base", "Ethereum"],
                "tvl": 667_900,
                "change_1h": -0.148587869,
                "change_1d": 60.039657,
                "llama_url": "https://defillama.com/protocol/topaz-cl",
            }
        )
    assert ok is True
    assert "(1h: -0.1%, 1d: +60.0%)" in captured[0]
