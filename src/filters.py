"""Deterministic noise filtering, deduplication, and Solidity bug-pattern scoring."""

from __future__ import annotations

import hashlib
import re

from src.config import MIN_CUSTOM_LOC

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", flags=re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_WS_RE = re.compile(r"\s+")

BOILERPLATE_PREFIXES = (
    "@openzeppelin/",
    "openzeppelin-contracts/",
    "openzeppelin/",
    "solmate/",
    "solady/",
    "forge-std/",
    "ds-test/",
    "node_modules/",
    "lib/",
)

DEFI_SIGNAL_RE = re.compile(
    r"\b(vault|pool|swap|borrow|lend|collateral|liquidat|oracle|stake|reward|"
    r"shares|totalAssets|convertToShares|flashLoan|bridge|gauge|strategy|router|pair)\b",
    flags=re.IGNORECASE,
)

ERC20_TOKEN_RE = re.compile(r"\b(ERC20|IERC20|ERC721|IERC721|ERC1155)\b")


def is_boilerplate_path(path: str) -> bool:
    """Return True if path is a standard library or interface file."""
    norm = path.replace("\\", "/").lstrip("/").lower()
    if any(norm.startswith(p) or f"/{p}" in norm for p in BOILERPLATE_PREFIXES):
        return True
    base = norm.rsplit("/", 1)[-1]
    if "/interfaces/" in f"/{norm}" or "/interface/" in f"/{norm}":
        return True
    if base.startswith("i") and len(base) > 5 and base[1].isupper() and base.endswith(".sol"):
        return True
    return False


def custom_sources_only(sol_files: dict[str, str]) -> dict[str, str]:
    """Return non-library Solidity files (or all files if none match)."""
    custom = {p: code for p, code in sol_files.items() if not is_boilerplate_path(p)}
    return custom if custom else sol_files


def _strip_comments(code: str) -> str:
    no_block = _BLOCK_COMMENT_RE.sub("", code)
    return _LINE_COMMENT_RE.sub("", no_block)


def count_custom_loc(sol_files: dict[str, str]) -> int:
    """Count non-empty, non-comment lines across custom Solidity files."""
    custom = custom_sources_only(sol_files)
    total = 0
    for code in custom.values():
        cleaned = _strip_comments(code)
        total += sum(1 for ln in cleaned.splitlines() if ln.strip())
    return total


def compute_source_hash(sol_files: dict[str, str]) -> str:
    """Deterministic SHA-256 hash of normalized custom Solidity code for clone dedup."""
    custom = custom_sources_only(sol_files)
    hasher = hashlib.sha256()
    for path in sorted(custom.keys()):
        normalized = _WS_RE.sub(" ", _strip_comments(custom[path])).strip()
        hasher.update(path.rsplit("/", 1)[-1].encode("utf-8"))
        hasher.update(b":")
        hasher.update(normalized.encode("utf-8"))
        hasher.update(b"\n")
    return hasher.hexdigest()[:16]


def is_token_spam(contract_name: str, sol_files: dict[str, str]) -> tuple[bool, str]:
    """
    Filter out memecoins, bare ERC20/721/1155 clones, and tiny stubs.
    Returns (should_skip, reason).
    """
    loc = count_custom_loc(sol_files)
    if loc < MIN_CUSTOM_LOC:
        return True, f"tiny_stub ({loc} custom LoC < {MIN_CUSTOM_LOC})"

    custom_code = "\n".join(custom_sources_only(sol_files).values())
    has_defi_logic = bool(DEFI_SIGNAL_RE.search(custom_code))

    # Bare token/NFT contract with no vault/lending/swap/oracle/staking mechanics
    if ERC20_TOKEN_RE.search(custom_code) and not has_defi_logic and loc < 250:
        return True, f"bare_token_clone ({contract_name}, {loc} LoC)"

    return False, ""


def pack_custom_sources_first(sol_files: dict[str, str], max_chars: int = 24000) -> str:
    """Concatenate Solidity files with custom protocol contracts prioritized before libraries."""
    custom_paths = sorted(p for p in sol_files if not is_boilerplate_path(p))
    lib_paths = sorted(p for p in sol_files if is_boilerplate_path(p))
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
    """
    Deterministic static pattern scorer on custom Solidity code.
    Returns (score, list_of_signals).
    """
    custom_code = _strip_comments("\n".join(custom_sources_only(sol_files).values()))
    if not custom_code.strip():
        return 0, []

    score = 0
    signals: list[str] = []

    # 1. ERC-4626 / Share Inflation & Rounding
    if re.search(r"\b(totalAssets|convertToShares|previewDeposit)\b", custom_code):
        if "_decimalsOffset" not in custom_code and "DEAD_SHARES" not in custom_code:
            score += 3
            signals.append("ERC-4626 share math without virtual offset/dead shares (+3)")

    # 2. Chainlink Oracle Staleness / Bounds
    if "latestRoundData" in custom_code:
        has_stale_check = bool(re.search(r"\bupdatedAt\b", custom_code))
        if not has_stale_check:
            score += 3
            signals.append("Chainlink latestRoundData() without updatedAt staleness check (+3)")

    # 3. Spot AMM Price / BalanceOf Manipulation
    if re.search(r"\b(getReserves|slot0)\s*\(", custom_code) and re.search(
        r"\b(price|rate|borrow|collateral|mint|shares|value)\b", custom_code, flags=re.IGNORECASE
    ):
        score += 4
        signals.append("Spot AMM reserve/slot0 used near pricing/collateral logic (+4)")
    elif "balanceOf(address(this))" in custom_code and re.search(
        r"\b(shares|price|rate|rewardPerToken)\b", custom_code
    ):
        score += 2
        signals.append("balanceOf(address(this)) used in accounting/share math (+2)")

    # 4. Unprotected Callbacks / Flashloan Reentrancy
    if re.search(
        r"\b(uniswapV3SwapCallback|uniswapV3MintCallback|receiveFlashLoan|onFlashLoan|onERC721Received)\b",
        custom_code,
    ):
        if "nonReentrant" not in custom_code:
            score += 3
            signals.append("External swap/flashloan callback without nonReentrant (+3)")

    # 5. Raw ETH Call / Delegatecall
    if re.search(r"\.call\s*\{[^}]*value\s*:", custom_code):
        score += 2
        signals.append("Raw .call{value:...} ETH transfer (+2)")
    if "delegatecall(" in custom_code:
        score += 3
        signals.append("Low-level delegatecall() present (+3)")

    # 6. Proxy / Initialization / Upgrade Surface
    if re.search(r"function\s+initialize\s*\(", custom_code) and "initializer" not in custom_code:
        score += 4
        signals.append("initialize() function missing initializer modifier (+4)")
    if "_authorizeUpgrade" in custom_code:
        score += 2
        signals.append("UUPS _authorizeUpgrade() surface (+2)")
    if "selfdestruct(" in custom_code:
        score += 3
        signals.append("selfdestruct() present (+3)")

    # 7. Unchecked ERC20 Transfer / Fee-on-Transfer
    if re.search(r"\.\s*transferFrom\s*\(", custom_code) and "SafeERC20" not in custom_code:
        score += 2
        signals.append("Raw transferFrom() without SafeERC20 (+2)")

    # 8. Unchecked arithmetic
    if re.search(r"\bunchecked\s*\{", custom_code):
        score += 1
        signals.append("unchecked{} arithmetic block (+1)")

    return score, signals
