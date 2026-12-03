"""Check state['scanned_ranges'] for any block holes (W5)."""

from __future__ import annotations

import sys

from src.config import EVM_CHAINS
from src.health import find_gaps
from src.state import load_state


def main() -> int:
    state = load_state()
    has_gap = False
    for cid, cfg in EVM_CHAINS.items():
        gaps = find_gaps(state, cid)
        if gaps:
            print(f"[FAIL] {cfg.name} ({cid}) has {len(gaps)} gap(s): {gaps[:5]}")
            has_gap = True
        else:
            print(f"[PASS] {cfg.name} ({cid}): 0 gaps")
    return 1 if has_gap else 0


if __name__ == "__main__":
    sys.exit(main())
