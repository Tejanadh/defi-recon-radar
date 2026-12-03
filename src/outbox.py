"""Persistent alert outbox: never drop alerts on Telegram failure or per-run caps."""

from __future__ import annotations

from typing import Any, Callable

from src.config import MAX_OUTBOX_PER_RUN


def enqueue_alert(state: dict[str, Any], alert: dict[str, Any]) -> bool:
    """Append alert to persistent outbox if its dedupe_key is not already queued."""
    outbox: list[dict[str, Any]] = state.setdefault("outbox", [])
    key = str(alert.get("dedupe_key") or "")
    if key and any(item.get("dedupe_key") == key for item in outbox):
        return False
    outbox.append(alert)
    return True


def flush_outbox(
    state: dict[str, Any],
    sender: Callable[[dict[str, Any]], bool],
    max_per_run: int = MAX_OUTBOX_PER_RUN,
) -> tuple[int, int]:
    """
    Deliver up to max_per_run items from state['outbox'].
    Items are removed ONLY when sender(item) returns True.
    Returns (delivered_count, remaining_count).
    """
    outbox: list[dict[str, Any]] = state.setdefault("outbox", [])
    if not outbox:
        return 0, 0

    delivered = 0
    remaining: list[dict[str, Any]] = []

    for idx, item in enumerate(outbox):
        if delivered >= max_per_run:
            remaining.extend(outbox[idx:])
            break
        ok = False
        try:
            ok = bool(sender(item))
        except Exception:
            ok = False

        if ok:
            delivered += 1
        else:
            remaining.append(item)

    state["outbox"] = remaining
    return delivered, len(remaining)
