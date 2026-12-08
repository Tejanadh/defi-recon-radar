"""Sort hints for alerts. Immunefi is never presented as a submit path."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

_FREE_MARKERS = (
    "hackenproof.com",
    "github.com",
    "mailto:",
    "security.txt",
)
_IMMUNEFI = "immunefi.com"


def _urls(item: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for key in ("audit_links", "bounty_urls", "security_urls"):
        raw = item.get(key) or []
        if isinstance(raw, str):
            raw = [raw]
        found.extend(str(u).strip() for u in raw if str(u).strip())
    for key in ("bounty_url", "security_url", "url"):
        raw = str(item.get(key) or "").strip()
        if raw:
            found.append(raw)
    return found


def _is_immunefi(url: str) -> bool:
    if url.lower().startswith("mailto:"):
        return False
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        host = ""
    return _IMMUNEFI in host or _IMMUNEFI in url.lower()


def _is_free_path(url: str) -> bool:
    if _is_immunefi(url):
        return False
    lower = url.lower()
    return any(marker in lower for marker in _FREE_MARKERS)


def assess_priority(item: dict[str, Any]) -> dict[str, Any]:
    """Cross-reference verification, public audits, and free direct report links."""
    try:
        tvl = float(item.get("usd_value") if item.get("usd_value") is not None else item.get("tvl") or 0.0)
    except (TypeError, ValueError):
        tvl = 0.0
    freshness = str(item.get("freshness") or "unknown")
    verified = bool(
        item.get("verified")
        or item.get("old_verified")
        or item.get("source_verified")
        or item.get("match_quality")
    )
    audit_links = [u for u in _urls(item) if not _is_free_path(u) and not _is_immunefi(u)]
    # audit_links field is the explicit list; keep it even if the url was the project site
    explicit_audits = item.get("audit_links") or []
    if isinstance(explicit_audits, str):
        explicit_audits = [explicit_audits]
    audit_links = [str(u) for u in explicit_audits if str(u).strip() and not _is_immunefi(str(u))]
    free = [u for u in _urls(item) if _is_free_path(u)]
    immunefi = [u for u in _urls(item) if _is_immunefi(u)]
    report_path = free[0] if free else "none in public record"
    interesting = freshness in {"fresh", "stale"}
    rank_score = 0
    if tvl >= 10_000_000:
        rank_score += 3
    elif tvl >= 1_000_000:
        rank_score += 2
    elif tvl >= 100_000:
        rank_score += 1
    if interesting:
        rank_score += 2
    if free:
        rank_score += 2
    if verified:
        rank_score += 1
    if rank_score >= 6:
        rank = "P1"
    elif rank_score >= 3:
        rank = "P2"
    else:
        rank = "P3"
    return {
        "rank": rank,
        "rank_score": rank_score,
        "tvl": tvl,
        "freshness": freshness,
        "verified": verified,
        "audit_links": audit_links[:5],
        "report_path": report_path,
        "immunefi_ignored": bool(immunefi),
        "review_hint": True,
    }


def sort_key(item: dict[str, Any]) -> tuple:
    """Higher first: free direct path, then TVL, then fresh or stale."""
    priority = item.get("priority") or assess_priority(item)
    freshness = 1 if priority.get("freshness") in {"fresh", "stale"} else 0
    free = 0 if priority.get("report_path") == "none in public record" else 1
    return (free, float(priority.get("tvl") or 0.0), freshness, int(priority.get("rank_score") or 0))
