"""Source probe script (W2): verify source retrieval across all 4 chains."""

from __future__ import annotations

import sys
from src.config import EVM_CHAINS
from src.sources import fetch_recent_sourcify_contracts, fetch_verified_sources_detailed

KNOWN_CONTRACTS: dict[int, list[tuple[str, str]]] = {
    1: [
        ("USDC Proxy", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"),
        ("USDC Impl", "0x43506849D7C04F9138D1A2050bbF3A0c054402dd"),
        ("WETH9", "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"),
        ("Aave V3 Pool Proxy", "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"),
    ],
    10: [
        ("USDC Proxy", "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85"),
        ("USDC Impl", "0xdEd3b9a8DBeDC2F9CB725B55d0E686A81E6d06dC"),
        ("WETH", "0x4200000000000000000000000000000000000006"),
        ("OP Token", "0x4200000000000000000000000000000000000042"),
    ],
    8453: [
        ("USDC Proxy", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"),
        ("USDC Impl", "0x2Ce6311ddAE708829bc0784C967b7d77D19FD779"),
        ("WETH", "0x4200000000000000000000000000000000000006"),
        ("cbETH", "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22"),
    ],
    42161: [
        ("USDC Proxy", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831"),
        ("USDC Impl", "0x0f4fb9474303d10905AB86aA8d5A10Fe44a91712"),
        ("WETH", "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1"),
        ("ARB Token", "0x912CE59144191C1204E64559FE8253a0e49E6548"),
    ],
}


def main() -> int:
    all_ok = True
    for cid, cfg in EVM_CHAINS.items():
        targets = list(KNOWN_CONTRACTS[cid])
        recent, _, _ = fetch_recent_sourcify_contracts(cid, limit=1)
        if recent and recent[0].get("address"):
            targets.append(("Recent Sourcify", recent[0]["address"]))
        print(f"=== Chain {cfg.name} ({cid}) ===")
        for label, addr in targets:
            res = fetch_verified_sources_detailed(cid, addr)
            print(f"  {label:20s} {addr}: status={res.status} provider={res.provider or '-'} files={len(res.files)}")
            if res.status != "found":
                all_ok = False
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
