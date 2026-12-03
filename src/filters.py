"""Deterministic noise filtering, deduplication, and wrapper over diffing.score_whole_source."""

from __future__ import annotations

import hashlib
import re

from src.config import MIN_CUSTOM_LOC
from src.diffing import is_library, score_whole_source, strip_comments

_WS_RE = re.compile(r"\s+")

DEFI_SIGNAL_RE = re.compile(
    r"\b(vault|pool|swap|borrow|lend|collateral|liquidat|oracle|stake|reward|"
    r"shares|totalAssets|convertToShares|flashLoan|bridge|gauge|strategy|router|pair)\b",
    flags=re.IGNORECASE,
)

ERC20_TOKEN_RE = re.compile(r"\b(ERC20|IERC20|ERC721|IERC721|ERC1155)\b")


def is_boilerplate_path(path: str, source: str = "") -> bool:
    return is_library(path, source)


def custom_sources_only(sol_files: dict[str, str]) -> dict[str, str]:
    """Return ONLY non-library Solidity files (returns {} if all files are libraries)."""
    return {p: code for p, code in sol_files.items() if not is_library(p, code)}


def count_custom_loc(sol_files: dict[str, str]) -> int:
    """Count non-empty, non-comment lines across custom Solidity files."""
    custom = custom_sources_only(sol_files)
    total = 0
    for code in custom.values():
        cleaned = strip_comments(code)
        total += sum(1 for ln in cleaned.splitlines() if ln.strip())
    return total


def compute_source_hash(sol_files: dict[str, str]) -> str:
    """Deterministic SHA-256 hash of normalized custom Solidity code for clone dedup."""
    custom = custom_sources_only(sol_files) or sol_files
    hasher = hashlib.sha256()
    for path in sorted(custom.keys()):
        normalized = _WS_RE.sub(" ", strip_comments(custom[path])).strip()
        hasher.update(path.rsplit("/", 1)[-1].encode("utf-8"))
        hasher.update(b":")
        hasher.update(normalized.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()[:16]


def is_token_spam(contract_name: str, sol_files: dict[str, str]) -> tuple[bool, str]:
    """Filter out memecoins, bare ERC20/721/1155 clones, library-only uploads, and tiny stubs."""
    custom = custom_sources_only(sol_files)
    if not custom:
        return True, "library_only (0 custom files)"

    loc = count_custom_loc(sol_files)
    if loc < MIN_CUSTOM_LOC:
        return True, f"tiny_stub ({loc} custom LoC < {MIN_CUSTOM_LOC})"

    custom_code = "\n".join(custom.values())
    has_defi_logic = bool(DEFI_SIGNAL_RE.search(custom_code))
    if ERC20_TOKEN_RE.search(custom_code) and not has_defi_logic and loc < 250:
        return True, f"bare_token_clone ({contract_name}, {loc} LoC)"

    return False, ""


def pack_custom_sources_first(sol_files: dict[str, str], max_chars: int = 24000) -> str:
    """Concatenate Solidity files with custom protocol contracts prioritized before libraries."""
    custom_paths = sorted(p for p, c in sol_files.items() if not is_library(p, c))
    lib_paths = sorted(p for p, c in sol_files.items() if is_library(p, c))
    ordered_paths = custom_paths + lib_paths

    parts: list[str] = []
    used = 0
    for path in ordered_paths:
        header = f"// === FILE: {path} ===\n"
        body = sol_files[path]
        block = header + body + "\n\n"
        if used + len(block) > max_chars:
            remaining = max(0, max_chars - used - len(header) - 64)
            if remaining > 200:
                parts.append(header + body[:remaining] + "\n// ... [truncated]\n")
            break
        parts.append(block)
        used += len(block)
    return "".join(parts)


def score_solidity_risk(sol_files: dict[str, str]) -> tuple[int, list[str]]:
    """Backwards-compatible wrapper over diffing.score_whole_source."""
    res = score_whole_source(sol_files)
    return res.score, res.signals
