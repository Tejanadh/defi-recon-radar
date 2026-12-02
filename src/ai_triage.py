"""Optional 2-Stage Adversarial AI Pre-Audit powered by Gemini REST API."""

from __future__ import annotations

import json
import re
from typing import Any

import requests

from src.config import GEMINI_API_KEY, GEMINI_MODEL, HTTP_TIMEOUT

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

SYSTEM_PROMPT = """You are a Principal Smart Contract Security Architect performing a rapid pre-audit triage for responsible disclosure.
Analyze the provided Solidity diff or verified contract source strictly from code evidence. Do NOT invent generic filler.

Perform a 2-stage security review:
Stage 1 (Value Flow & Invariants):
- Identify where tokens, shares, or collateral enter and exit.
- State the core mathematical/accounting invariant that must hold.

Stage 2 (Assumption-Breaking Checklist):
Score overall risk as LOW, MEDIUM, HIGH, or CRITICAL by checking:
(a) ERC-4626 first-depositor / share inflation & rounding direction errors
(b) Oracle staleness, spot-price AMM manipulation, or 6-vs-18 decimal scaling mismatches
(c) Missing access-control, uninitialized proxy/implementation, or role guard regressions in upgraded functions
(d) Reentrancy / CEI violations / untrusted external callback ordering
(e) Post-hack contagion similarity to the provided 14-day DeFiLlama exploits

Return ONLY valid JSON with these exact keys:
{
  "risk_score": "LOW|MEDIUM|HIGH|CRITICAL",
  "invariant": "1-2 concise sentences mapping value entry/exit and core invariant",
  "hypotheses": [
    "Concrete hypothesis #1 citing exact function/state variable if present",
    "Concrete hypothesis #2 (or empty list if none found)"
  ],
  "foundry_test_idea": "Concise local Foundry invariant/unit test idea to verify the top hypothesis for a responsible disclosure report",
  "inspection_cmd": "Read-only cast command (e.g., cast call / cast storage / cast implementation) to inspect on-chain state"
}"""


def _parse_json_response(raw_text: str) -> dict[str, Any] | None:
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None


def run_ai_pre_audit(
    target_label: str,
    chain_name: str,
    code_or_diff: str,
    recent_hacks_context: str,
    is_diff: bool = True,
    rpc_url: str = "",
    contract_address: str = "",
    static_signals: list[str] | None = None,
) -> dict[str, Any] | None:
    """
    Call Gemini REST API for 2-stage adversarial pre-audit.
    Returns None gracefully if GEMINI_API_KEY is unset or on API failure.
    """
    if not GEMINI_API_KEY or not code_or_diff.strip():
        return None

    clipped_code = code_or_diff[:24000]
    artifact_kind = "UNIFIED SOLIDITY DIFF" if is_diff else "VERIFIED SOLIDITY SOURCE"
    signals_block = (
        "\n".join(f"- {s}" for s in static_signals)
        if static_signals
        else "None flagged by deterministic pre-filter."
    )

    user_prompt = (
        f"TARGET: {target_label}\n"
        f"CHAIN: {chain_name}\n"
        f"ADDRESS: {contract_address or 'N/A'}\n"
        f"RPC_URL: {rpc_url or 'N/A'}\n\n"
        f"STATIC PRE-FILTER SIGNALS:\n{signals_block}\n\n"
        f"RECENT 14-DAY DEFI EXPLOITS (CONTAGION CONTEXT):\n{recent_hacks_context}\n\n"
        f"{artifact_kind}:\n```solidity\n{clipped_code}\n```"
    )

    url = GEMINI_ENDPOINT.format(model=GEMINI_MODEL)
    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 1024,
            "responseMimeType": "application/json",
        },
    }

    try:
        resp = requests.post(
            url,
            params={"key": GEMINI_API_KEY},
            json=payload,
            timeout=HTTP_TIMEOUT + 15,
        )
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts", [])
        raw_text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        parsed = _parse_json_response(raw_text)
        if not parsed:
            return None

        risk = str(parsed.get("risk_score") or "MEDIUM").upper().strip()
        if risk not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            risk = "MEDIUM"

        hypotheses = parsed.get("hypotheses") or []
        if isinstance(hypotheses, str):
            hypotheses = [hypotheses]
        hypotheses = [str(h).strip() for h in hypotheses if str(h).strip()][:2]

        return {
            "risk_score": risk,
            "invariant": str(parsed.get("invariant") or "").strip(),
            "hypotheses": hypotheses,
            "foundry_test_idea": str(parsed.get("foundry_test_idea") or "").strip(),
            "inspection_cmd": str(parsed.get("inspection_cmd") or "").strip(),
        }
    except Exception as exc:
        print(f"[ai_triage] Gemini pre-audit skipped due to error: {exc}")
        return None
