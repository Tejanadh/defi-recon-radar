"""Target USD value estimation via Multicall3 holdings, token supply, and DeFiLlama TVL."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

_PRICE_CACHE: dict[str, tuple[float, float]] = {}  # key -> (price, ts)

import requests

from src.config import (
    DEFILLAMA_COINS_URL,
    DEFILLAMA_PROTOCOL_URL,
    EVM_CHAINS,
    HTTP_HEADERS,
    HTTP_TIMEOUT,
    MULTICALL3_ADDRESS,
)
from src.rpc import RpcError, RpcPool

# Major liquid tokens per chain: (symbol, address, decimals)
MAJOR_TOKENS: dict[int, list[tuple[str, str, int]]] = {
    1: [
        ("WETH", "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2", 18),
        ("USDC", "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48", 6),
        ("USDT", "0xdAC17F958D2ee523a2206206994597C13D831ec7", 6),
        ("DAI", "0x6B175474E89094C44Da98b954EedeAC495271d0F", 18),
        ("WBTC", "0x2260FAC5E5542a773Aa44fBCfeDf7C193bc2C599", 8),
        ("cbBTC", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf", 8),
        ("wstETH", "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0", 18),
        ("weETH", "0xCd5fE23C85820F7B72D0926FC9b05b43E359b7ee", 18),
        ("USDe", "0x4c9EDD5852cd905f086C759E8383e09bff1E68B3", 18),
        ("sUSDe", "0x9D39A5DE30e57443BfF2A8307A4256c8797A3497", 18),
        ("crvUSD", "0xf939E0A03FB07F59A73314E73794Be0E57ac1b4E", 18),
        ("GHO", "0x40D16FC0246aD3160Ccc09B8D0D3A2cD28aE6C2f", 18),
        ("LINK", "0x514910771AF9Ca656af840dff83E8264EcF986CA", 18),
        ("AAVE", "0x7Fc66500c84A76Ad7e9c93437bFc5Ac33E2DDaE9", 18),
        ("UNI", "0x1f9840a85d5aF5bf1D1762F925BDADdC4201F984", 18),
    ],
    10: [
        ("WETH", "0x4200000000000000000000000000000000000006", 18),
        ("USDC", "0x0b2C639c533813f4Aa9D7837CAf62653d097Ff85", 6),
        ("USDC.e", "0x7F5c764cBc14f9669B88837ca1490cCa17c31607", 6),
        ("USDT", "0x94b008aA00579c1307B0EF2c499aD98a8ce58e58", 6),
        ("DAI", "0xDA10009cBd5D07dd0CeCc66161FC93D7c9000da1", 18),
        ("WBTC", "0x68f180fcCe6836688e9084f035309E29Bf0A2095", 8),
        ("wstETH", "0x1F32b1c2345538c0c6f582fCB022739c4A194Ebb", 18),
        ("OP", "0x4200000000000000000000000000000000000042", 18),
    ],
    8453: [
        ("WETH", "0x4200000000000000000000000000000000000006", 18),
        ("USDC", "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
        ("USDbC", "0xd9aAEc86B65D86f6A7B5B1b0c42FFA531710b6CA", 6),
        ("DAI", "0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb", 18),
        ("cbBTC", "0xcbB7C0000aB88B473b1f5aFd9ef808440eed33Bf", 8),
        ("cbETH", "0x2Ae3F1Ec7F1F5012CFEab0185bfc7aa3cf0DEc22", 18),
        ("wstETH", "0xc1CBa3fCea344f92D9239c08C0568f6F2F0ee452", 18),
        ("weETH", "0x04C0599Ae5A44757c0af6F9eC3b93da8976c150A", 18),
    ],
    42161: [
        ("WETH", "0x82aF49447D8a07e3bd95BD0d56f35241523fBab1", 18),
        ("USDC", "0xaf88d065e77c8cC2239327C5EDb3A432268e5831", 6),
        ("USDC.e", "0xFF970A61A04b1cA14834A43f5dE4533eBDDB5CC8", 6),
        ("USDT", "0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9", 6),
        ("DAI", "0xDA10009cBd5D07dd0CeCc66161FC93D7c9000da1", 18),
        ("WBTC", "0x2f2a2543B76A4166549F7aaB2e75Bef0aefC5B0f", 8),
        ("wstETH", "0x5979D7b546E38E414F7E9822514be443A4800529", 18),
        ("ARB", "0x912CE59144191C1204E64559FE8253a0e49E6548", 18),
    ],
}

# Multicall3 aggregate3((address,bool,bytes)[]) selector = 0x82ad56cb
_AGGREGATE3_SEL = "82ad56cb"
_BALANCE_OF_SEL = "70a08231"
_TOTAL_SUPPLY_SEL = "18160ddd"
_DECIMALS_SEL = "313ce567"


@dataclass
class ValueResult:
    usd_value: float
    value_source: str  # "holdings" | "token_supply" | "protocol_tvl" | "UNPRICED"
    unpriced: bool
    top_holdings: list[tuple[str, float]] = field(default_factory=list)
    protocol_name: str = ""
    audits: str = ""
    audit_links: list[str] = field(default_factory=list)
    listed_at: int | None = None


def _encode_aggregate3(calls: list[tuple[str, str]]) -> str:
    """ABI-encode Multicall3.aggregate3((address target, bool allowFailure, bytes callData)[])"""
    # Top-level offset to array = 0x20
    parts: list[str] = [
        f"{32:064x}",
        f"{len(calls):064x}",
    ]
    # Offsets for each tuple relative to start of tuple array elements
    encoded_tuples: list[str] = []
    for target, cd_hex in calls:
        cd = bytes.fromhex(cd_hex.removeprefix("0x"))
        pad_len = ((len(cd) + 31) // 32) * 32
        cd_padded = cd.ljust(pad_len, b"\x00").hex()
        tup = (
            target.lower().removeprefix("0x").rjust(64, "0")
            + f"{1:064x}"  # allowFailure = true
            + f"{96:064x}"  # offset to bytes within tuple
            + f"{len(cd):064x}"
            + cd_padded
        )
        encoded_tuples.append(tup)

    # Compute byte offsets of each tuple
    cur_offset = len(calls) * 32
    offsets: list[str] = []
    for tup in encoded_tuples:
        offsets.append(f"{cur_offset:064x}")
        cur_offset += len(tup) // 2

    return "0x" + _AGGREGATE3_SEL + "".join(parts) + "".join(offsets) + "".join(encoded_tuples)


def _decode_aggregate3(hex_result: str) -> list[tuple[bool, bytes]]:
    raw = bytes.fromhex(hex_result.removeprefix("0x"))
    if len(raw) < 64:
        return []
    arr_off = int.from_bytes(raw[0:32], "big")
    count = int.from_bytes(raw[arr_off : arr_off + 32], "big")
    elem_base = arr_off + 32
    results: list[tuple[bool, bytes]] = []
    for i in range(count):
        tup_off = elem_base + int.from_bytes(raw[elem_base + i * 32 : elem_base + (i + 1) * 32], "big")
        success = int.from_bytes(raw[tup_off : tup_off + 32], "big") != 0
        bytes_off = tup_off + int.from_bytes(raw[tup_off + 32 : tup_off + 64], "big")
        blen = int.from_bytes(raw[bytes_off : bytes_off + 32], "big")
        data = raw[bytes_off + 32 : bytes_off + 32 + blen]
        results.append((success, data))
    return results


def fetch_llama_prices(keys: list[str], ttl_sec: int = 300) -> dict[str, float]:
    """Fetch DeFiLlama coin prices with short in-memory TTL cache, skipping confidence < 0.9."""
    if not keys:
        return {}
    now = time.monotonic()
    prices: dict[str, float] = {}
    missing: list[str] = []
    for k in keys:
        lk = k.lower()
        cached = _PRICE_CACHE.get(lk)
        if cached and (now - cached[1]) < ttl_sec:
            prices[lk] = cached[0]
        else:
            missing.append(k)
    if not missing:
        return prices

    try:
        url = DEFILLAMA_COINS_URL.format(coins=",".join(missing))
        resp = requests.get(url, headers=HTTP_HEADERS, timeout=12)
        resp.raise_for_status()
        coins = (resp.json() or {}).get("coins") or {}
    except Exception:
        return prices

    for k, meta in coins.items():
        if not isinstance(meta, dict):
            continue
        conf = float(meta.get("confidence", 1.0) or 0.0)
        price = meta.get("price")
        if conf >= 0.9 and isinstance(price, (int, float)) and price > 0:
            prices[k.lower()] = float(price)
            _PRICE_CACHE[k.lower()] = (float(price), now)
    return prices


def _match_protocol(
    chain_id: int,
    proxy_address: str,
    protocols: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    if not protocols:
        return None
    target = proxy_address.lower()
    for p in protocols:
        if not isinstance(p, dict):
            continue
        raw_addr = str(p.get("address") or "").lower()
        if target in raw_addr:
            return p
    return None


def _fetch_audit_info(slug: str) -> tuple[str, list[str]]:
    if not slug:
        return "", []
    try:
        resp = requests.get(
            DEFILLAMA_PROTOCOL_URL.format(slug=slug),
            headers=HTTP_HEADERS,
            timeout=10,
        )
        if resp.status_code != 200:
            return "", []
        data = resp.json()
        audits = str(data.get("audits") or "").strip()
        links = data.get("audit_links") or []
        return audits, [str(x) for x in links if x][:3]
    except Exception:
        return "", []


def estimate_usd_value(
    pool: RpcPool,
    chain_id: int,
    proxy_address: str,
    protocols: list[dict[str, Any]] | None = None,
) -> ValueResult:
    """Compute max(holdings_usd, token_supply_usd, protocol_tvl_usd)."""
    cfg = EVM_CHAINS.get(chain_id)
    llama_chain = cfg.llama_key if cfg else "ethereum"
    tokens = MAJOR_TOKENS.get(chain_id, [])
    proxy_padded = proxy_address.lower().removeprefix("0x").rjust(64, "0")

    # 1. Native ETH + Multicall3 token balances
    holdings_usd = 0.0
    holdings_list: list[tuple[str, float]] = []

    price_keys = [f"coingecko:ethereum", f"{llama_chain}:{proxy_address.lower()}"]
    price_keys.extend(f"{llama_chain}:{addr.lower()}" for _sym, addr, _dec in tokens)
    prices = fetch_llama_prices(price_keys)

    try:
        eth_bal_hex = pool.call("eth_getBalance", [proxy_address, "latest"])
        eth_bal = int(eth_bal_hex, 16) / 1e18
        eth_price = prices.get("coingecko:ethereum", 0.0)
        eth_usd = eth_bal * eth_price
        if eth_usd > 0:
            holdings_usd += eth_usd
            holdings_list.append(("ETH", round(eth_usd, 2)))
    except RpcError:
        pass

    if tokens:
        calls = [(addr, "0x" + _BALANCE_OF_SEL + proxy_padded) for _sym, addr, _dec in tokens]
        # Also append totalSupply() and decimals() on proxy itself
        calls.append((proxy_address, "0x" + _TOTAL_SUPPLY_SEL))
        calls.append((proxy_address, "0x" + _DECIMALS_SEL))
        try:
            mc_res = pool.eth_call(MULTICALL3_ADDRESS, _encode_aggregate3(calls))
            decoded = _decode_aggregate3(mc_res)
        except Exception:
            decoded = []

        for idx, (sym, addr, dec) in enumerate(tokens):
            if idx >= len(decoded):
                break
            ok, raw = decoded[idx]
            if not ok or len(raw) < 32:
                continue
            bal = int.from_bytes(raw[:32], "big") / (10**dec)
            if bal <= 0:
                continue
            px = prices.get(f"{llama_chain}:{addr.lower()}", 0.0)
            usd = bal * px
            if usd > 0:
                holdings_usd += usd
                holdings_list.append((sym, round(usd, 2)))

        # 2. Proxy-as-token value (vault share / LP / receipt token)
        supply_usd = 0.0
        if len(decoded) >= len(tokens) + 2:
            ok_sup, raw_sup = decoded[len(tokens)]
            ok_dec, raw_dec = decoded[len(tokens) + 1]
            proxy_px = prices.get(f"{llama_chain}:{proxy_address.lower()}", 0.0)
            if ok_sup and len(raw_sup) >= 32 and proxy_px > 0:
                dec = int.from_bytes(raw_dec[:32], "big") if (ok_dec and len(raw_dec) >= 32 and int.from_bytes(raw_dec[:32], "big") <= 36) else 18
                supply = int.from_bytes(raw_sup[:32], "big") / (10**dec)
                supply_usd = supply * proxy_px
    else:
        supply_usd = 0.0

    # 3. DeFiLlama protocol TVL match
    tvl_usd = 0.0
    proto_name = ""
    audits = ""
    audit_links: list[str] = []
    listed_at: int | None = None
    matched_proto = _match_protocol(chain_id, proxy_address, protocols)
    if matched_proto:
        try:
            tvl_usd = float(matched_proto.get("tvl") or 0.0)
        except (TypeError, ValueError):
            tvl_usd = 0.0
        proto_name = str(matched_proto.get("name") or "")
        slug = str(matched_proto.get("slug") or "")
        if matched_proto.get("listedAt"):
            try:
                listed_at = int(float(matched_proto["listedAt"]))
            except (TypeError, ValueError):
                listed_at = None
        audits, audit_links = _fetch_audit_info(slug)

    holdings_list.sort(key=lambda x: x[1], reverse=True)
    best_val = max(holdings_usd, supply_usd, tvl_usd)
    if best_val <= 0:
        return ValueResult(
            usd_value=0.0,
            value_source="UNPRICED",
            unpriced=True,
            top_holdings=[],
            protocol_name=proto_name,
            audits=audits,
            audit_links=audit_links,
            listed_at=listed_at,
        )

    if tvl_usd >= holdings_usd and tvl_usd >= supply_usd:
        source = "protocol_tvl"
    elif supply_usd >= holdings_usd:
        source = "token_supply"
    else:
        source = "holdings"

    return ValueResult(
        usd_value=round(best_val, 2),
        value_source=source,
        unpriced=False,
        top_holdings=holdings_list[:3],
        protocol_name=proto_name,
        audits=audits,
        audit_links=audit_links,
        listed_at=listed_at,
    )
