"""Call the Rust pattern filters. Hits are review hints, not findings.

The binary is built with `cargo build --release` in `filters/`. The daily
Python job keeps running when the binary is absent; it just omits pattern hits.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

from src.config import BASE_DIR, MIN_SIGNAL_SCORE

_DEFAULT_BIN = BASE_DIR / "filters" / "target" / "release" / "radar-filters"


def filters_binary() -> Path | None:
    override = os.getenv("RADAR_FILTERS_BIN", "").strip()
    path = Path(override) if override else _DEFAULT_BIN
    if path.is_file() and os.access(path, os.X_OK):
        return path
    return None


def run_pattern_filters(payload: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    """Return the Rust JSON object, or an empty result if the binary is not built."""
    binary = filters_binary()
    if binary is None:
        return {"hits": [], "suppress_upgrade": False, "available": False}
    try:
        proc = subprocess.run(
            [str(binary)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"hits": [], "suppress_upgrade": False, "available": False}
    if proc.returncode != 0 or not proc.stdout.strip():
        return {"hits": [], "suppress_upgrade": False, "available": False}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"hits": [], "suppress_upgrade": False, "available": False}
    if not isinstance(data, dict):
        return {"hits": [], "suppress_upgrade": False, "available": False}
    data["available"] = True
    data.setdefault("hits", [])
    data.setdefault("suppress_upgrade", False)
    return data


def apply_pattern_filters(
    old_files: dict[str, str],
    new_files: dict[str, str],
    old_bytecode: str = "",
    new_bytecode: str = "",
    old_impl: str = "",
    new_impl: str = "",
    contract_name: str = "",
) -> tuple[list[dict[str, Any]], bool, int]:
    """Run filters. Forcing hits lift the score to MIN_SIGNAL_SCORE.

    An implementation-slot note does not force an alert by itself. A rename or
    deprecation with no new forcing hit sets suppress_upgrade.
    """
    result = run_pattern_filters(
        {
            "old_source": old_files,
            "new_source": new_files,
            "old_bytecode": old_bytecode,
            "new_bytecode": new_bytecode,
            "old_impl": old_impl,
            "new_impl": new_impl,
            "contract_name": contract_name,
        }
    )
    hits = [h for h in result.get("hits") or [] if isinstance(h, dict)]
    forcing = [h for h in hits if h.get("forces_alert")]
    extra = MIN_SIGNAL_SCORE if forcing else 0
    return hits, bool(result.get("suppress_upgrade")), extra
