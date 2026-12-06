"""Normalized Solidity diffing, library classification, upgrade scoring, and bytecode diffing."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from src.sources import lookup_4byte_signatures

_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", flags=re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_WS_RE = re.compile(r"\s+")
_SPDX_RE = re.compile(r"^\s*//\s*SPDX-License-Identifier:.*$", flags=re.IGNORECASE)
_PRAGMA_RE = re.compile(r"^\s*pragma\s+solidity\s+[^;]+;", flags=re.IGNORECASE)
_IMPORT_RE = re.compile(r"^\s*import\s+[^;]+;")

LIBRARY_PATH_TOKENS = (
    "openzeppelin",
    "openzeppelin-contracts",
    "openzeppelin-contracts-upgradeable",
    "solmate",
    "solady",
    "forge-std",
    "ds-test",
    "node_modules",
    "lib/",
    "/lib/",
    "vendor/",
    "/vendor/",
    "third_party/",
    "dependencies/",
    "@uniswap",
    "uniswap-v3",
    "v3-periphery",
    "v3-core",
    "@chainlink",
    "@aave",
    "@balancer",
    "@layerzerolabs",
    "@safe-global",
    "@prb",
    "@eth-optimism",
    "@arbitrum",
    "hardhat/console.sol",
)

CANONICAL_LIBRARY_BLOCKS = {
    "Ownable",
    "Ownable2Step",
    "ReentrancyGuard",
    "ReentrancyGuardUpgradeable",
    "Initializable",
    "UUPSUpgradeable",
    "ERC1967Upgrade",
    "ERC1967UpgradeUpgradeable",
    "ERC1967Proxy",
    "ERC1967Utils",
    "Address",
    "AddressUpgradeable",
    "SafeERC20",
    "SafeMath",
    "Math",
    "ECDSA",
    "MerkleProof",
    "Pausable",
    "PausableUpgradeable",
    "AccessControl",
    "AccessControlUpgradeable",
    "ERC20",
    "ERC20Upgradeable",
    "ERC721",
    "ERC721Upgradeable",
    "ERC4626",
    "ERC4626Upgradeable",
    "Context",
    "ContextUpgradeable",
    "StorageSlot",
    "Strings",
    "SignedMath",
    "SafeCast",
    "Multicall",
    "EnumerableSet",
    "Clones",
}

_LIB_AUTHOR_RE = re.compile(
    r"\b(OpenZeppelin|solmate|Solady|Vectorized|transmissions11)\b", flags=re.IGNORECASE
)
_TOP_DECL_RE = re.compile(
    r"(?:^|\n)\s*(?:abstract\s+)?(contract|library|interface)\s+([A-Za-z_][A-Za-z0-9_]*)",
    flags=re.MULTILINE,
)


def strip_comments(code: str) -> str:
    return _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", code))


def normalize_source_lines(
    source: str,
    *,
    drop_spdx_pragma: bool = True,
    sort_imports: bool = True,
) -> tuple[list[str], list[str]]:
    """
    Normalize CRLF/CR->LF, strip BOM & trailing whitespace, optionally drop SPDX/pragma
    and canonicalize import order. Returns (normalized_lines, pragma_lines).
    """
    text = source.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    pragmas: list[str] = []
    imports: list[str] = []
    body: list[str] = []

    for raw in text.splitlines():
        line = raw.rstrip()
        if _PRAGMA_RE.match(line):
            pragmas.append(line.strip())
            if drop_spdx_pragma:
                continue
        if drop_spdx_pragma and _SPDX_RE.match(line):
            continue
        if sort_imports and _IMPORT_RE.match(line):
            imports.append(line.strip())
            continue
        body.append(line)

    if sort_imports and imports:
        return sorted(imports) + body, pragmas
    return body, pragmas


def _code_equality_key(source: str) -> str:
    lines, _ = normalize_source_lines(source, drop_spdx_pragma=True, sort_imports=True)
    cleaned = strip_comments("\n".join(lines))
    return _WS_RE.sub(" ", cleaned).strip()


def is_library(path: str, source: str = "") -> bool:
    """Classify vendored/library/interface files by path or header/author heuristics."""
    orig_base = path.replace("\\", "/").lstrip("/").rsplit("/", 1)[-1]
    norm = path.replace("\\", "/").lstrip("/").lower()
    if any(tok in norm for tok in LIBRARY_PATH_TOKENS):
        return True
    if "/interfaces/" in f"/{norm}" or "/interface/" in f"/{norm}" or norm.startswith("interfaces/"):
        return True
    if orig_base.startswith("I") and len(orig_base) > 5 and orig_base[1].isupper() and orig_base.endswith(".sol"):
        return True

    if source:
        head = source[:1500]
        if _LIB_AUTHOR_RE.search(head):
            decls = _TOP_DECL_RE.findall(source)
            if decls and all(
                kind in {"library", "interface"} or "abstract contract" in source[:4000]
                for kind, _name in decls
            ):
                return True
    return False


def split_flattened_blocks(source: str) -> dict[str, str]:
    """Split a flattened Solidity file into {BlockName: block_source}."""
    matches = list(_TOP_DECL_RE.finditer(source))
    if len(matches) <= 1:
        return {}
    blocks: dict[str, str] = {}
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(source)
        name = m.group(2)
        blocks[name] = source[start:end]
    return blocks


@dataclass
class DiffReport:
    diff_text: str = ""
    added_lines_count: int = 0
    removed_lines_count: int = 0
    added_code_lines: list[str] = field(default_factory=list)
    removed_code_lines: list[str] = field(default_factory=list)
    modified_library_lines: list[str] = field(default_factory=list)
    pragma_changed: bool = False
    file_changes: list[str] = field(default_factory=list)


def _match_files(old_files: dict[str, str], new_files: dict[str, str]) -> list[tuple[str | None, str]]:
    old_by_base: dict[str, list[str]] = {}
    for p in old_files:
        old_by_base.setdefault(p.rsplit("/", 1)[-1], []).append(p)

    used_old: set[str] = set()
    pairs: list[tuple[str | None, str]] = []

    for new_p in sorted(new_files.keys()):
        if new_p in old_files:
            used_old.add(new_p)
            pairs.append((new_p, new_p))
            continue

        base = new_p.rsplit("/", 1)[-1]
        candidates = [c for c in old_by_base.get(base, []) if c not in used_old]
        if candidates:
            used_old.add(candidates[0])
            pairs.append((candidates[0], new_p))
            continue

        # Similarity match for renames/moves
        new_norm = _code_equality_key(new_files[new_p])
        best_old: str | None = None
        best_ratio = 0.0
        for old_p in old_files:
            if old_p in used_old:
                continue
            sm = difflib.SequenceMatcher(None, _code_equality_key(old_files[old_p]), new_norm)
            if sm.quick_ratio() >= 0.8 and sm.ratio() >= 0.8 and sm.ratio() > best_ratio:
                best_ratio = sm.ratio()
                best_old = old_p
        if best_old:
            used_old.add(best_old)
        pairs.append((best_old, new_p))

    return pairs


def compute_normalized_diff(
    old_files: dict[str, str],
    new_files: dict[str, str],
    old_label: str = "old",
    new_label: str = "new",
) -> DiffReport:
    """Compute normalized per-file unified diff ignoring CRLF, whitespace, comments, SPDX/pragma, and import order."""
    report = DiffReport()
    pairs = _match_files(old_files, new_files)
    diff_chunks: list[str] = []

    for old_p, new_p in pairs:
        old_src = old_files.get(old_p, "") if old_p else ""
        new_src = new_files[new_p]

        _, old_pragmas = normalize_source_lines(old_src) if old_src else ([], [])
        _, new_pragmas = normalize_source_lines(new_src)
        if old_src and old_pragmas != new_pragmas:
            report.pragma_changed = True

        if old_src and _code_equality_key(old_src) == _code_equality_key(new_src):
            continue

        old_norm_lines, _ = normalize_source_lines(old_src) if old_src else ([], [])
        new_norm_lines, _ = normalize_source_lines(new_src)
        old_clean = [ln for ln in strip_comments("\n".join(old_norm_lines)).splitlines() if ln.strip()]
        new_clean = [ln for ln in strip_comments("\n".join(new_norm_lines)).splitlines() if ln.strip()]

        if old_clean == new_clean:
            continue

        lib_flag = is_library(new_p, new_src)

        # Handle flattened single-file contracts with vendored blocks
        if not lib_flag and old_src and len(new_files) == 1 and len(old_files) == 1:
            old_blocks = split_flattened_blocks(old_src)
            new_blocks = split_flattened_blocks(new_src)
            if old_blocks and new_blocks:
                filtered_old: list[str] = []
                filtered_new: list[str] = []
                for bname, bcode in new_blocks.items():
                    obcode = old_blocks.get(bname, "")
                    if bname in CANONICAL_LIBRARY_BLOCKS:
                        if obcode and _code_equality_key(obcode) == _code_equality_key(bcode):
                            continue
                        # Vendored block changed materially -> treat as modified_library
                        if obcode:
                            diff_b = list(
                                difflib.unified_diff(
                                    [l for l in strip_comments(obcode).splitlines() if l.strip()],
                                    [l for l in strip_comments(bcode).splitlines() if l.strip()],
                                    n=2,
                                )
                            )
                            for ln in diff_b:
                                if ln.startswith("+") and not ln.startswith("+++"):
                                    report.modified_library_lines.append(ln[1:])
                        continue
                    filtered_new.extend([l for l in strip_comments(bcode).splitlines() if l.strip()])
                    if obcode:
                        filtered_old.extend([l for l in strip_comments(obcode).splitlines() if l.strip()])
                old_clean = filtered_old
                new_clean = filtered_new
                if old_clean == new_clean and not report.modified_library_lines:
                    continue

        file_diff = list(
            difflib.unified_diff(
                [l + "\n" for l in old_clean],
                [l + "\n" for l in new_clean],
                fromfile=f"a/{old_p or new_p} ({old_label[:10]})",
                tofile=f"b/{new_p} ({new_label[:10]})",
                n=3,
            )
        )
        if file_diff:
            report.file_changes.append(new_p)
            diff_chunks.append("".join(file_diff))
            for ln in file_diff:
                if ln.startswith("+") and not ln.startswith("+++"):
                    report.added_lines_count += 1
                    if lib_flag:
                        report.modified_library_lines.append(ln[1:].rstrip())
                    else:
                        report.added_code_lines.append(ln[1:].rstrip())
                elif ln.startswith("-") and not ln.startswith("---"):
                    report.removed_lines_count += 1
                    if not lib_flag:
                        report.removed_code_lines.append(ln[1:].rstrip())

    report.diff_text = "\n".join(diff_chunks)
    return report


_GUARD_PATTERNS = (
    ("Removed nonReentrant guard", re.compile(r"\bnonReentrant\b"), 4),
    ("Removed access modifier (onlyOwner/onlyRole/auth)", re.compile(r"\b(onlyOwner|onlyRole|onlyAdmin|onlyGovernance|auth)\b"), 4),
    ("Removed pause guard (whenNotPaused)", re.compile(r"\bwhenNotPaused\b"), 3),
    ("Removed initializer/reinitializer guard", re.compile(r"\b(initializer|reinitializer)\b"), 3),
    ("Removed _disableInitializers() from constructor", re.compile(r"_disableInitializers\s*\("), 3),
    ("Removed oracle staleness check (updatedAt)", re.compile(r"\bupdatedAt\b"), 3),
    ("Removed SafeERC20 usage", re.compile(r"\bsafeTransfer(From)?\b"), 3),
)

_STATE_VAR_RE = re.compile(
    r"^\s*(?:uint\d*|int\d*|address|bool|bytes\d*|mapping\s*\([^)]+\)|[A-Z][A-Za-z0-9_]*)\s+"
    r"(?:public|private|internal)?\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*(?:=|;)"
)


def _extract_state_vars(code: str) -> list[str]:
    vars_found: list[str] = []
    depth = 0
    for line in strip_comments(code).splitlines():
        if depth == 1:
            m = _STATE_VAR_RE.match(line)
            if m and not any(k in line for k in ("constant ", "immutable ", "return ")):
                vars_found.append(m.group(1))
        depth += line.count("{") - line.count("}")
    return vars_found


@dataclass
class ScoreResult:
    score: int
    signals: list[str]
    matched_added_lines: list[str] = field(default_factory=list)
    removed_guard_lines: list[str] = field(default_factory=list)
    pragma_changed: bool = False


def score_upgrade(old_files: dict[str, str], new_files: dict[str, str]) -> ScoreResult:
    """
    Score ONLY what changed in non-library files (plus materially modified library blocks).
    """
    diff = compute_normalized_diff(old_files, new_files)
    added_text = "\n".join(diff.added_code_lines)
    removed_text = "\n".join(diff.removed_code_lines)
    mod_lib_text = "\n".join(diff.modified_library_lines)

    score = 0
    signals: list[str] = []
    matched_lines: list[str] = []
    removed_guards: list[str] = []

    if mod_lib_text and any(k in mod_lib_text for k in ("delegatecall", "selfdestruct", ".call{", "tx.origin")):
        score += 4
        signals.append("modified_library: vendored library block modified with low-level call (+4)")
        matched_lines.extend(diff.modified_library_lines[:10])

    # Removed guards
    for label, pat, pts in _GUARD_PATTERNS:
        if pat.search(removed_text) and not pat.search(added_text):
            score += pts
            signals.append(f"{label} (+{pts})")
            for ln in diff.removed_code_lines:
                if pat.search(ln):
                    removed_guards.append(ln)

    # Added risky patterns (line-by-line or hunk-level)
    def _add_match(points: int, msg: str, pat: re.Pattern[str]) -> None:
        nonlocal score
        if pat.search(added_text):
            score += points
            signals.append(f"{msg} (+{points})")
            for ln in diff.added_code_lines:
                if pat.search(ln) and ln not in matched_lines:
                    matched_lines.append(ln)

    if re.search(r"\b(totalAssets|convertToShares|convertToAssets|previewDeposit|previewRedeem)\b", added_text):
        if "_decimalsOffset" not in added_text and "DEAD_SHARES" not in added_text:
            _add_match(4, "ERC-4626 share/asset math added/changed without virtual offset", re.compile(r"\b(totalAssets|convertToShares|convertToAssets|previewDeposit|previewRedeem)\b"))

    if "latestRoundData" in added_text and "updatedAt" not in added_text:
        _add_match(3, "Chainlink latestRoundData() added without updatedAt check", re.compile(r"latestRoundData"))

    if re.search(r"\b(getReserves|slot0)\s*\(", added_text):
        _add_match(4, "Spot AMM getReserves()/slot0() added", re.compile(r"\b(getReserves|slot0)\s*\("))

    if re.search(r"\b(uniswapV3SwapCallback|receiveFlashLoan|onFlashLoan|onERC721Received)\b", added_text) and "nonReentrant" not in added_text:
        _add_match(3, "External callback added without nonReentrant", re.compile(r"\b(uniswapV3SwapCallback|receiveFlashLoan|onFlashLoan|onERC721Received)\b"))

    _add_match(4, "New delegatecall() in added code", re.compile(r"\bdelegatecall\s*\("))
    _add_match(4, "New selfdestruct() in added code", re.compile(r"\bselfdestruct\s*\("))
    _add_match(2, "New raw .call{value:...} in added code", re.compile(r"\.call\s*\{[^}]*value\s*:"))

    # New external/public state-changing function with no access control
    _ACCESS_GUARD_RE = re.compile(r"\b(onlyOwner|onlyRole|onlyAdmin|onlyGovernance|auth|initializer|reinitializer|nonReentrant)\b")
    for idx, ln in enumerate(diff.added_code_lines):
        m_fn = re.search(r"function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)\s*(?:external|public)\b", ln)
        if not m_fn:
            continue
        fn_name = m_fn.group(1)
        if re.search(r"\b(view|pure)\b", ln) or _ACCESS_GUARD_RE.search(ln):
            continue
        # Check the next few lines of the function body for inline msg.sender / _checkOwner auth
        body_slice = "\n".join(diff.added_code_lines[idx : idx + 6])
        if re.search(r"\b(msg\.sender\s*==|require\s*\(\s*msg\.sender|_checkOwner|_checkRole)\b", body_slice):
            continue
        score += 4
        signals.append(f"New unguarded external/public function {fn_name}() (+4)")
        matched_lines.append(ln)
        break

    if re.search(r"function\s+_authorizeUpgrade\b|upgradeTo(AndCall)?\s*\(", added_text):
        score += 2
        signals.append("Changed _authorizeUpgrade / upgradeTo logic (+2)")

    # Storage layout shift check across non-library files
    for old_p, new_p in _match_files(old_files, new_files):
        if not old_p or is_library(new_p, new_files[new_p]):
            continue
        old_vars = _extract_state_vars(old_files[old_p])
        new_vars = _extract_state_vars(new_files[new_p])
        if old_vars and new_vars[: len(old_vars)] != old_vars and len(new_vars) >= len(old_vars):
            score += 3
            signals.append(f"Potential storage layout shift in {new_p.rsplit('/', 1)[-1]} (+3)")
            break

    # unchecked {} only when paired with arithmetic on user-supplied / amount params
    if re.search(r"\bunchecked\s*\{", added_text) and re.search(r"\b(amount|shares|assets|value)\b.*[+\-*/]", added_text):
        score += 1
        signals.append("unchecked{} arithmetic on amount/shares/value (+1)")

    return ScoreResult(
        score=score,
        signals=signals,
        matched_added_lines=matched_lines[:40],
        removed_guard_lines=removed_guards[:10],
        pragma_changed=diff.pragma_changed,
    )


def score_whole_source(sol_files: dict[str, str]) -> ScoreResult:
    """
    Score non-library files for fresh-verified contracts.
    Returns score 0 if no non-library code exists (never falls back to scoring libraries).
    """
    custom = {p: c for p, c in sol_files.items() if not is_library(p, c)}
    if not custom:
        return ScoreResult(score=0, signals=[])

    # If single flattened file, strip canonical library blocks before scoring
    if len(custom) == 1:
        only_path, only_src = next(iter(custom.items()))
        blocks = split_flattened_blocks(only_src)
        if blocks:
            kept = [b for name, b in blocks.items() if name not in CANONICAL_LIBRARY_BLOCKS]
            if not kept:
                return ScoreResult(score=0, signals=[])
            custom = {only_path: "\n".join(kept)}

    code = strip_comments("\n".join(custom.values()))
    if not code.strip():
        return ScoreResult(score=0, signals=[])

    score = 0
    signals: list[str] = []

    if re.search(r"\b(totalAssets|convertToShares|previewDeposit)\b", code):
        if "_decimalsOffset" not in code and "DEAD_SHARES" not in code:
            score += 3
            signals.append("ERC-4626 share math without virtual offset/dead shares (+3)")

    if "latestRoundData" in code and "updatedAt" not in code:
        score += 3
        signals.append("Chainlink latestRoundData() without updatedAt check (+3)")

    if re.search(r"\b(getReserves|slot0)\s*\(", code) and re.search(
        r"\b(borrow|collateral|liquidat|shares|totalAssets|convertToShares|oracle|loan|debt)\b",
        code,
        flags=re.IGNORECASE,
    ):
        score += 4
        signals.append("Spot AMM getReserves()/slot0() near pricing logic (+4)")

    if re.search(
        r"function\s+(uniswapV3SwapCallback|receiveFlashLoan|onFlashLoan|onERC721Received)\s*\(",
        code,
    ) and "nonReentrant" not in code:
        score += 3
        signals.append("External swap/flashloan callback without nonReentrant (+3)")

    if re.search(r"function\s+initialize\s*\(", code) and "initializer" not in code:
        score += 4
        signals.append("initialize() missing initializer modifier (+4)")

    if "selfdestruct(" in code:
        score += 3
        signals.append("selfdestruct() present (+3)")

    if re.search(r"\.\s*transferFrom\s*\(", code) and not re.search(
        r"\b(SafeERC20|doTransferIn|doTransferOut|_safeTransfer|safeTransferFrom|safeTransfer)\b",
        code,
    ):
        score += 2
        signals.append("Raw transferFrom() without SafeERC20 (+2)")

    return ScoreResult(score=score, signals=signals)


def extract_selectors_and_opcodes(bytecode_hex: str) -> tuple[set[str], set[str]]:
    """
    Scan EVM runtime bytecode cleanly (skipping PUSH1..PUSH32 immediate bytes)
    to extract 4-byte function selectors and dangerous opcodes.
    """
    raw = bytecode_hex[2:] if bytecode_hex.startswith("0x") else bytecode_hex
    if not raw or len(raw) < 4:
        return set(), set()
    try:
        data = bytes.fromhex(raw)
    except ValueError:
        return set(), set()

    selectors: set[str] = set()
    opcodes: set[str] = set()
    i = 0
    n = len(data)
    while i < n:
        op = data[i]
        if op == 0x63 and i + 4 < n:  # PUSH4
            sel = "0x" + data[i + 1 : i + 5].hex()
            # Dispatcher typically compares with EQ (0x14) or GT/LT nearby
            if sel != "0x00000000" and sel != "0xffffffff":
                tail = data[i + 5 : min(n, i + 10)]
                if 0x14 in tail or 0x63 in tail:
                    selectors.add(sel)
            i += 5
            continue
        if 0x60 <= op <= 0x7F:  # PUSH1..PUSH32
            i += 1 + (op - 0x5F)
            continue
        if op == 0xF4:
            opcodes.add("DELEGATECALL")
        elif op == 0xF5:
            opcodes.add("CREATE2")
        elif op == 0xFF:
            opcodes.add("SELFDESTRUCT")
        i += 1

    return selectors, opcodes


def diff_bytecode(old_code: str, new_code: str) -> dict[str, Any]:
    """Compute selector & opcode delta between unverified old/new runtime bytecode."""
    old_sels, old_ops = extract_selectors_and_opcodes(old_code)
    new_sels, new_ops = extract_selectors_and_opcodes(new_code)
    added_sels = sorted(new_sels - old_sels)
    removed_sels = sorted(old_sels - new_sels)
    sig_names = lookup_4byte_signatures(added_sels + removed_sels)
    return {
        "old_size_bytes": len(old_code.removeprefix("0x")) // 2,
        "new_size_bytes": len(new_code.removeprefix("0x")) // 2,
        "added_selectors": [f"{s} ({sig_names[s]})" if s in sig_names else s for s in added_sels[:20]],
        "removed_selectors": [f"{s} ({sig_names[s]})" if s in sig_names else s for s in removed_sels[:20]],
        "new_dangerous_opcodes": sorted(new_ops - old_ops),
    }
