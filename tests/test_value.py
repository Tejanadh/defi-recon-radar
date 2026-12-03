"""Tests for W8 USD value estimation (holdings, protocol TVL, UNPRICED)."""

from unittest.mock import patch

from src.value import estimate_usd_value


class _FakePool:
    def __init__(self, eth_wei=0):
        self.eth_wei = eth_wei

    def call(self, method, params):
        if method == "eth_getBalance":
            return hex(self.eth_wei)
        return "0x"

    def eth_call(self, to, data, blk="latest"):
        return "0x"


def test_value_unpriced_and_protocol_tvl_and_eth_holdings():
    # Empty fresh proxy -> UNPRICED
    with patch("src.value.fetch_llama_prices", return_value={}):
        res_empty = estimate_usd_value(_FakePool(0), 1, "0x" + "11" * 20, protocols=[])
        assert res_empty.unpriced is True and res_empty.value_source == "UNPRICED"

    # Protocol TVL match (Aave V3 Pool)
    aave_addr = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
    protos = [{"name": "Aave V3", "slug": "aave-v3", "address": f"ethereum:{aave_addr}", "tvl": 12_000_000_000}]
    with (
        patch("src.value.fetch_llama_prices", return_value={"coingecko:ethereum": 2000.0}),
        patch("src.value._fetch_audit_info", return_value=("2", ["https://aave.com/audits"])),
    ):
        res_aave = estimate_usd_value(_FakePool(0), 1, aave_addr, protocols=protos)
        assert res_aave.unpriced is False
        assert res_aave.value_source == "protocol_tvl"
        assert res_aave.usd_value == 12_000_000_000.0

    # ETH holdings path (500 ETH * $2000 = $1M)
    with patch("src.value.fetch_llama_prices", return_value={"coingecko:ethereum": 2000.0}):
        res_eth = estimate_usd_value(_FakePool(500 * 10**18), 1, "0x" + "22" * 20, protocols=[])
        assert res_eth.unpriced is False
        assert res_eth.value_source == "holdings"
        assert res_eth.usd_value == 1_000_000.0
