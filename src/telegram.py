"""High-signal Telegram HTML alert formatter and sender."""

from __future__ import annotations

import html
import time
from datetime import datetime, timezone
from typing import Any

import requests

from src.config import BOT_TOKEN, CHAT_ID, HTTP_TIMEOUT

TELEGRAM_API_URL = "https://api.telegram.org/bot{token}/sendMessage"
MAX_TELEGRAM_CHARS = 3950


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=False)


def _esc_attr(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _fmt_usd(amount: float | None) -> str:
    if amount is None or amount <= 0:
        return "$0"
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.2f}M"
    if amount >= 1_000:
        return f"${amount / 1_000:.1f}k"
    return f"${amount:,.0f}"


def _clip_diff(diff_text: str, max_lines: int = 24, max_chars: int = 1000) -> str:
    if not diff_text.strip():
        return ""
    lines = diff_text.splitlines()
    signal_lines = [
        ln for ln in lines
        if ln.startswith(("@@", "+++", "---", "+", "-"))
    ]
    chosen = (signal_lines or lines)[:max_lines]
    snippet = "\n".join(chosen)
    if len(snippet) > max_chars:
        snippet = snippet[:max_chars] + "\n... [truncated]"
    elif len(signal_lines) > max_lines:
        snippet += f"\n... (+{len(signal_lines) - max_lines} more diff lines)"
    return snippet


def _format_signals_block(signal_score: int, risk_signals: list[str]) -> str:
    if not risk_signals:
        return ""
    lines = [f"<b>🎯 Static Signals (Score {signal_score}):</b>"]
    for sig in risk_signals[:5]:
        lines.append(f"  • {_esc(sig)}")
    return "\n".join(lines)


def _format_ai_block(ai_report: dict[str, Any] | None) -> str:
    if not ai_report:
        return ""
    risk = ai_report.get("risk_score", "MEDIUM")
    risk_badge = {
        "CRITICAL": "🔴 CRITICAL",
        "HIGH": "🟠 HIGH",
        "MEDIUM": "🟡 MEDIUM",
        "LOW": "🟢 LOW",
    }.get(risk, f"🟡 {risk}")

    parts = [f"\n<b>🧠 AI Pre-Audit:</b> {risk_badge}"]
    if ai_report.get("invariant"):
        parts.append(f"<b>Invariant:</b> {_esc(ai_report['invariant'])}")

    hyps = ai_report.get("hypotheses") or []
    if hyps:
        parts.append("<b>Top Hypotheses:</b>")
        for idx, h in enumerate(hyps[:2], 1):
            parts.append(f"  {idx}. {_esc(h)}")

    if ai_report.get("foundry_test_idea"):
        parts.append(f"<b>Foundry Idea:</b> {_esc(ai_report['foundry_test_idea'])}")

    if ai_report.get("inspection_cmd"):
        parts.append(f"<b>Inspect:</b> <code>{_esc(ai_report['inspection_cmd'])}</code>")

    return "\n".join(parts)


def send_message(text: str) -> bool:
    """Send an HTML-formatted message to Telegram with 429 retry handling."""
    if len(text) > MAX_TELEGRAM_CHARS:
        text = text[: MAX_TELEGRAM_CHARS - 20] + "\n... [truncated]"

    if not BOT_TOKEN or not CHAT_ID:
        print("[telegram] BOT_TOKEN/CHAT_ID not configured. Alert preview:\n" + text + "\n" + "-" * 50)
        return False

    url = TELEGRAM_API_URL.format(token=BOT_TOKEN)
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    for attempt in range(2):
        try:
            resp = requests.post(url, json=payload, timeout=HTTP_TIMEOUT)
            if resp.status_code == 429 and attempt == 0:
                retry_after = 2
                try:
                    retry_after = int(resp.json().get("parameters", {}).get("retry_after", 2))
                except Exception:
                    pass
                time.sleep(min(retry_after, 10))
                continue
            resp.raise_for_status()
            data = resp.json()
            time.sleep(0.35)
            return bool(data.get("ok"))
        except Exception as exc:
            print(f"[telegram] Failed sending message: {exc}")
            return False
    return False


def send_protocol_alert(
    alert: dict[str, Any],
    ai_report: dict[str, Any] | None = None,
    deth_url: str = "",
) -> bool:
    is_fresh = alert["alert_type"] == "FRESH_LAUNCH"
    header = "🚀 <b>FRESH PROTOCOL LAUNCH</b>" if is_fresh else "📈 <b>RAPID TVL INFLOW (+35%+)</b>"

    chains_str = ", ".join(alert.get("chains") or [])
    tvl_str = _fmt_usd(alert.get("tvl"))
    lines = [
        header,
        f"<b>Protocol:</b> {_esc(alert['name'])} (<i>{_esc(alert['category'])}</i>)",
        f"<b>Chains:</b> {_esc(chains_str)}",
    ]

    if is_fresh:
        age_h = alert.get("age_hours")
        age_str = f" (~{age_h:.1f}h old)" if age_h is not None else ""
        lines.append(f"<b>TVL:</b> <code>{tvl_str}</code>{age_str}")
    else:
        prev_str = _fmt_usd(alert.get("prev_tvl"))
        pct = (alert.get("pct_change") or 0.0) * 100.0
        lines.append(f"<b>TVL:</b> <code>{prev_str} → {tvl_str}</code> (<b>+{pct:.1f}%</b>)")

    twitter = alert.get("twitter") or ""
    if twitter:
        x_url = f"https://x.com/{twitter}"
        lines.append(f"<b>Founder X:</b> <a href=\"{_esc_attr(x_url)}\">@{_esc(twitter)}</a>")
    else:
        lines.append("<b>Founder X:</b> <i>Not listed on DeFiLlama</i>")

    links = [f"<a href=\"{_esc_attr(alert['llama_url'])}\">DeFiLlama</a>"]
    if alert.get("url"):
        links.append(f"<a href=\"{_esc_attr(alert['url'])}\">Website</a>")
    if deth_url:
        links.append(f"<a href=\"{_esc_attr(deth_url)}\">deth.net VS Code</a>")
    lines.append("<b>Links:</b> " + " | ".join(links))

    ai_block = _format_ai_block(ai_report)
    if ai_block:
        lines.append(ai_block)

    return send_message("\n".join(lines))


def send_proxy_upgrade_alert(
    upgrade: dict[str, Any],
    ai_report: dict[str, Any] | None = None,
) -> bool:
    chain = _esc(upgrade["chain_name"])
    proxy = _esc(upgrade["proxy_address"])
    old_impl = _esc(upgrade["old_impl"])
    new_impl = _esc(upgrade["new_impl"])

    lines = [
        f"🔄 <b>VERIFIED EIP-1967 PROXY UPGRADE ({chain})</b>",
        f"<b>Proxy:</b> <code>{proxy}</code>",
        f"<b>Old Impl:</b> <code>{old_impl}</code>",
        f"<b>New Impl:</b> <code>{new_impl}</code>",
        (
            f"<b>Links:</b> "
            f"<a href=\"{_esc_attr(upgrade['deth_url'])}\">New Impl (deth.net)</a> | "
            f"<a href=\"{_esc_attr(upgrade['proxy_deth_url'])}\">Proxy (deth.net)</a> | "
            f"<a href=\"{_esc_attr(upgrade['explorer_url'])}\">Explorer</a>"
        ),
    ]

    sig_block = _format_signals_block(
        upgrade.get("signal_score", 0),
        upgrade.get("risk_signals") or [],
    )
    if sig_block:
        lines.append(sig_block)

    if upgrade.get("diff_text"):
        added = upgrade.get("added_lines", 0)
        removed = upgrade.get("removed_lines", 0)
        snippet = _clip_diff(upgrade["diff_text"])
        lines.append(f"<b>Diff:</b> <code>+{added} / -{removed} lines</code>")
        lines.append(f"<pre>{_esc(snippet)}</pre>")
    else:
        lines.append("<i>Previous impl unverified/unknown — AI pre-audited new verified source.</i>")

    ai_block = _format_ai_block(ai_report)
    if ai_block:
        lines.append(ai_block)

    return send_message("\n".join(lines))


def send_fresh_verified_alert(
    item: dict[str, Any],
    ai_report: dict[str, Any] | None = None,
) -> bool:
    chain = _esc(item["chain_name"])
    name = _esc(item["name"])
    addr = _esc(item["address"])
    loc = item.get("custom_loc", 0)

    lines = [
        f"⚡ <b>FRESH VERIFIED CONTRACT ({chain})</b>",
        f"<b>Contract:</b> <code>{name}</code> ({loc} custom LoC)",
        f"<b>Address:</b> <code>{addr}</code>",
        (
            f"<b>Links:</b> "
            f"<a href=\"{_esc_attr(item['deth_url'])}\">deth.net VS Code</a> | "
            f"<a href=\"{_esc_attr(item['explorer_url'])}\">Explorer</a>"
        ),
    ]

    sig_block = _format_signals_block(
        item.get("signal_score", 0),
        item.get("risk_signals") or [],
    )
    if sig_block:
        lines.append(sig_block)

    ai_block = _format_ai_block(ai_report)
    if ai_block:
        lines.append(ai_block)

    return send_message("\n".join(lines))


def send_hack_alert(hack: dict[str, Any]) -> bool:
    dt = datetime.fromtimestamp(hack["date"], tz=timezone.utc).strftime("%Y-%m-%d")
    chains = ", ".join(hack.get("chains") or []) or "Unknown"
    amt = _fmt_usd(hack.get("amount_usd")) if hack.get("amount_usd", 0) > 0 else "Undisclosed"

    lines = [
        "🚨 <b>RECENT EXPLOIT CONTAGION SIGNAL</b>",
        f"<b>Target:</b> {_esc(hack['name'])} ({dt})",
        f"<b>Chain(s):</b> {_esc(chains)} | <b>Loss:</b> <code>{amt}</code>",
        f"<b>Vector:</b> {_esc(hack['classification'])} — {_esc(hack['technique'])}",
        "<i>Action: Audit fresh forks/clones sharing this mechanism for responsible disclosure.</i>",
    ]
    if hack.get("source_url"):
        lines.append(f"<b>Post-Mortem:</b> <a href=\"{_esc_attr(hack['source_url'])}\">Source</a>")

    return send_message("\n".join(lines))
