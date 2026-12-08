"""Priority sorting and the daily stale pass."""

from src.priority import assess_priority, sort_key
from src.stale import scan_stale


def test_immunefi_is_not_a_submit_path():
    item = assess_priority(
        {
            "tvl": 20_000_000,
            "freshness": "stale",
            "verified": True,
            "audit_links": ["https://example.com/audit.pdf"],
            "bounty_url": "https://immunefi.com/bug-bounty/example/",
            "security_url": "https://hackenproof.com/programs/example",
        }
    )
    assert "immunefi" not in item["report_path"]
    assert item["immunefi_ignored"] is True
    assert "hackenproof.com" in item["report_path"]
    assert item["review_hint"] is True


def test_sort_prefers_free_path_then_tvl():
    low = {"tvl": 50_000_000, "freshness": "unknown", "priority": assess_priority({"tvl": 50_000_000})}
    free = {
        "tvl": 1_000_000,
        "freshness": "fresh",
        "security_url": "mailto:security@example.com",
    }
    free["priority"] = assess_priority(free)
    assert sort_key(free) > sort_key(low)


def test_justlend_seed_marks_stale_and_blue_chip_is_skipped():
    now = 1_764_000_000  # 2025-11-ish, more than 9 months after 2023-06-01
    protocols = [
        {"slug": "justlend", "name": "JustLend", "chains": ["Tron"], "tvl": 3_000_000_000, "forkedFrom": ["Compound V2"]},
        {"slug": "uniswap-v3", "name": "Uniswap V3", "chains": ["Ethereum"], "tvl": 4_000_000_000, "code_hash": "aaa"},
        {"slug": "dust", "name": "Dust", "chains": ["BSC"], "tvl": 10_000},
    ]
    state = {"code_hashes": {"uniswap-v3": {"hash": "aaa", "since": now - 400 * 86400}}, "stale_marked": {}}
    hints = scan_stale(protocols, state, now)
    names = [h["name"] for h in hints]
    assert any("JustLend" in n for n in names), names
    assert "Uniswap V3" not in names
    assert all(h["slug"] != "dust" for h in hints)

    protocols[1]["code_hash"] = "bbb"
    hints2 = scan_stale(protocols, state, now + 10)
    assert any(h["slug"] == "uniswap-v3" and h["alert_type"] == "IMPL_CHANGED" for h in hints2)
