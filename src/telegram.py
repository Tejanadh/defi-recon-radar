"""High-signal Telegram HTML alert formatter and sender (no exploit payloads)."""

from __future__ import annotations

import html
import re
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
    signal_lines = [ln for ln in lines if ln.startswith(("@@", "+++", "---", "+", "-"))]
    chosen = (signal_lines or lines)[:max_lines]
    snippet = "\n".join(chosen)
    if len(snippet) > max_chars:
        snippet = snippet[:max_chars] + "\n... [truncated]"
    elif len(signal_lines) > max_lines:
        snippet += f"\n... (+{len(signal_lines) - max_lines} more diff lines)"
    return snippet


def _format_value_block(item: dict[str, Any]) -> str:
    usd = float(item.get("usd_value") or 0.0)
    src = str(item.get("value_source") or "UNPRICED")
    parts = [f"<b>💰 Value:</b> <code>{_fmt_usd(usd)}</code> (<i>{_esc(src)}</i>)"]
    holdings = item.get("top_holdings") or []
    if holdings:
        top_str = ", ".join(f"{_esc(sym)} {_fmt_usd(val)}" for sym, val in holdings[:3])
        parts.append(f"<b>Top Holdings:</b> {top_str}")
    if item.get("protocol_name"):
        audits = item.get("audits") or "Unknown"
        parts.append(f"<b>Protocol:</b> {_esc(item['protocol_name'])} | <b>Audits:</b> {_esc(audits)}")
    return "\n".join(parts)


def _format_priority_block(item: dict[str, Any]) -> str:
    priority = item.get("priority") or {}
    if not priority:
        return ""
    audits = priority.get("audit_links") or item.get("audit_links") or []
    audit_txt = ", ".join(str(a) for a in audits[:3]) if audits else "none listed"
    verified = "yes" if priority.get("verified") else "no"
    return (
        f"<b>Priority:</b> {_esc(priority.get('rank'))} | "
        f"TVL/value <code>{_fmt_usd(float(priority.get('tvl') or 0))}</code> | "
        f"freshness <i>{_esc(priority.get('freshness') or 'unknown')}</i> | "
        f"verified {verified}\n"
        f"<b>Audits:</b> {_esc(audit_txt)}\n"
        f"<b>Report path:</b> {_esc(priority.get('report_path') or 'none in public record')}"
    )


def _format_pattern_block(item: dict[str, Any]) -> str:
    hits = item.get("pattern_hits") or []
    if not hits:
        return ""
    lines = ["<b>Pattern (review hint, not a finding):</b>"]
    for hit in hits[:6]:
        access = hit.get("access_check") or ""
        extra = f" [access {access}]" if access else ""
        lines.append(f"  • {_esc(hit.get('pattern'))}: {_esc(hit.get('detail'))}{_esc(extra)}")
    return "\n".join(lines)


def _format_signals_block(signal_score: int, risk_signals: list[str]) -> str:
    if not risk_signals:
        return ""
    lines = [f"<b>🎯 Change Score {signal_score}:</b>"]
    for sig in risk_signals[:5]:
        lines.append(f"  • {_esc(sig)}")
    return "\n".join(lines)


def _format_ai_block(ai_report: dict[str, Any] | None) -> str:
    if not ai_report:
        return ""
    risk = ai_report.get("risk_score", "MEDIUM")
    badge = {"CRITICAL": "🔴 CRITICAL", "HIGH": "🟠 HIGH", "MEDIUM": "🟡 MEDIUM", "LOW": "🟢 LOW"}.get(risk, f"🟡 {risk}")
    parts = [f"\n<b>🧠 AI Pre-Audit:</b> {badge}"]
    if ai_report.get("invariant"):
        parts.append(f"<b>Invariant:</b> {_esc(ai_report['invariant'])}")
    hyps = ai_report.get("hypotheses") or []
    if hyps:
        parts.append("<b>Review Focus:</b>")
        for idx, h in enumerate(hyps[:2], 1):
            parts.append(f"  {idx}. {_esc(h)}")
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
    payload = {"chat_id": CHAT_ID, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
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


def format_alert_message(item: dict[str, Any], ai_report: dict[str, Any] | None = None) -> str:
    atype = item.get("alert_type", "")
    if atype == "UPGRADE_QUEUED":
        delay_h = (int(item.get("delay_sec") or 0)) / 3600.0
        lines = [
            f"⏳ <b>UPGRADE QUEUED ({_esc(item['chain_name'])})</b>",
            f"<b>Proxy:</b> <code>{_esc(item['proxy_address'])}</code>",
            f"<b>Timelock:</b> <code>{_esc(item.get('timelock_address'))}</code> (delay {delay_h:.1f}h)",
            f"<b>Current → Queued:</b> <code>{_esc(item['old_impl'])}</code> → <code>{_esc(item['new_impl'])}</code>",
            f"<b>Call:</b> <code>{_esc(item.get('signature'))}</code>",
            _format_value_block(item),
            f"<b>Links:</b> <a href=\"{_esc_attr(item['deth_url'])}\">Queued Impl</a> | <a href=\"{_esc_attr(item['explorer_url'])}\">Proxy</a>",
        ]
        if item.get("risk_signals"):
            lines.append(_format_signals_block(item.get("signal_score", 0), item["risk_signals"]))
        pattern_block = _format_pattern_block(item)
        if pattern_block:
            lines.append(pattern_block)
        priority_block = _format_priority_block(item)
        if priority_block:
            lines.append(priority_block)
        if item.get("diff_text"):
            lines.append(f"<pre>{_esc(_clip_diff(item['diff_text']))}</pre>")
        return "\n".join(lines)

    if atype in {"SILENT_UPGRADE", "METAMORPHIC_REDEPLOY"}:
        return "\n".join(
            [
                f"🚨 <b>{_esc(atype)} ({_esc(item['chain_name'])})</b>",
                f"<b>Proxy:</b> <code>{_esc(item['proxy_address'])}</code>",
                f"<b>Impl:</b> <code>{_esc(item['old_impl'])}</code> → <code>{_esc(item['new_impl'])}</code>",
                f"<b>Links:</b> <a href=\"{_esc_attr(item['deth_url'])}\">deth.net</a> | <a href=\"{_esc_attr(item['explorer_url'])}\">Explorer</a>",
            ]
        )

    if atype == "FRESH_VERIFIED":
        lines = [
            f"⚡ <b>FRESH VERIFIED CONTRACT ({_esc(item['chain_name'])})</b>",
            f"<b>Contract:</b> <code>{_esc(item['name'])}</code> ({item.get('custom_loc', 0)} custom LoC)",
            f"<b>Address:</b> <code>{_esc(item['address'])}</code>",
            f"<b>Links:</b> <a href=\"{_esc_attr(item['deth_url'])}\">deth.net VS Code</a> | <a href=\"{_esc_attr(item['explorer_url'])}\">Explorer</a>",
            _format_signals_block(item.get("signal_score", 0), item.get("risk_signals") or []),
        ]
        ai_block = _format_ai_block(ai_report)
        if ai_block:
            lines.append(ai_block)
        return "\n".join(lines)

    # REAL_UPGRADE | SOURCE_PENDING | UPGRADE_VERIFIED
    cls = item.get("classification") or atype
    badge = "⏳" if atype == "SOURCE_PENDING" else "🔄"
    match_note = f" [{item['match_quality']}]" if item.get("match_quality") else ""
    lines = [
        f"{badge} <b>{_esc(atype)} — {_esc(cls)} ({_esc(item['chain_name'])})</b>{_esc(match_note)}",
        f"<b>Proxy:</b> <code>{_esc(item['proxy_address'])}</code>",
        f"<b>Old → New:</b> <code>{_esc(item['old_impl'])}</code> → <code>{_esc(item['new_impl'])}</code>",
        _format_value_block(item),
        (
            f"<b>Links:</b> "
            f"<a href=\"{_esc_attr(item['deth_url'])}\">New Impl</a> | "
            f"<a href=\"{_esc_attr(item['proxy_deth_url'])}\">Proxy</a> | "
            f"<a href=\"{_esc_attr(item['explorer_url'])}\">Explorer</a>"
        ),
    ]
    if item.get("risk_signals"):
        lines.append(_format_signals_block(item.get("signal_score", 0), item["risk_signals"]))
    pattern_block = _format_pattern_block(item)
    if pattern_block:
        lines.append(pattern_block)
    priority_block = _format_priority_block(item)
    if priority_block:
        lines.append(priority_block)
    lines.append("<b>Review hint, not a finding.</b>")
    if item.get("diff_text"):
        lines.append(f"<b>Diff:</b> <code>+{item.get('added_lines', 0)} / -{item.get('removed_lines', 0)} lines</code>")
        lines.append(f"<pre>{_esc(_clip_diff(item['diff_text']))}</pre>")
    elif item.get("bytecode_delta"):
        bd = item["bytecode_delta"]
        lines.append(
            f"<b>Bytecode:</b> {bd.get('old_size_bytes', 0)}B → {bd.get('new_size_bytes', 0)}B | "
            f"+{len(bd.get('added_selectors', []))} / -{len(bd.get('removed_selectors', []))} selectors"
        )
    ai_block = _format_ai_block(ai_report)
    if ai_block:
        lines.append(ai_block)
    return "\n".join(lines)


def send_protocol_alert(alert: dict[str, Any], ai_report: dict[str, Any] | None = None, deth_url: str = "") -> bool:
    is_fresh = alert["alert_type"] == "FRESH_LAUNCH"
    header = "🚀 <b>FRESH PROTOCOL LAUNCH</b>" if is_fresh else "📈 <b>RAPID TVL INFLOW</b>"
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
        c1d = alert.get("change_1d")
        c1h = alert.get("change_1h")
        c1h_s = f"{float(c1h):+.1f}%" if isinstance(c1h, (int, float)) else "n/a"
        c1d_s = f"{float(c1d):+.1f}%" if isinstance(c1d, (int, float)) else "n/a"
        lines.append(f"<b>TVL:</b> <code>{tvl_str}</code> (1h: {c1h_s}, 1d: {c1d_s})")

    twitter = alert.get("twitter") or ""
    # DeFiLlama `twitter` is the project account, not a founder.
    if twitter and re.fullmatch(r"[A-Za-z0-9_]{1,15}", twitter):
        lines.append(f"<b>X:</b> <a href=\"https://x.com/{_esc_attr(twitter)}\">@{_esc(twitter)}</a>")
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


def send_stale_digest(items: list[dict[str, Any]]) -> bool:
    """One daily message listing protocols whose core code has gone stale."""
    if not items:
        return False
    lines = [
        "🕰️ <b>STALE HIGH-TVL REVIEW HINT</b>",
        "Core implementation code hash unchanged for 9 months or more, TVL still meaningful.",
        "<b>Review hint, not a finding.</b>",
    ]
    for item in items[:12]:
        lines.append(
            f"• {_esc(item.get('name'))} ({_esc(item.get('chain'))}) "
            f"TVL <code>{_fmt_usd(float(item.get('tvl') or 0))}</code> "
            f"since {_esc(item.get('unchanged_since') or 'unknown')} "
            f"core <code>{_esc(item.get('core') or item.get('address') or '')}</code>"
        )
        if item.get("note"):
            lines.append(f"  {_esc(item['note'])}")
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
        f"<b>Fork:</b> {_esc(hack.get('fork_context') or 'none listed')}",
        "<b>Review hint, not a finding.</b>",
    ]
    priority = hack.get("priority") or {}
    if priority:
        lines.append(
            f"<b>Priority:</b> {_esc(priority.get('rank'))} | "
            f"report path: {_esc(priority.get('report_path') or 'none in public record')}"
        )
    if hack.get("source_url"):
        lines.append(f"<b>Post-Mortem:</b> <a href=\"{_esc_attr(hack['source_url'])}\">Source</a>")
    return send_message("\n".join(lines))
