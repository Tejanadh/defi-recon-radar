"""Tests for W7 CallScheduled timelock ABI decoder."""

from src.config import CALL_SCHEDULED_TOPIC0
from src.timelock import decode_call_scheduled_log


def _encode_call_scheduled(target: str, calldata: bytes, delay: int) -> str:
    w_target = target.lower().removeprefix("0x").rjust(64, "0")
    w_value = f"{0:064x}"
    w_offset = f"{160:064x}"  # 5 * 32
    w_pred = f"{0:064x}"
    w_delay = f"{delay:064x}"
    pad_len = ((len(calldata) + 31) // 32) * 32
    w_len = f"{len(calldata):064x}"
    w_data = calldata.ljust(pad_len, b"\x00").hex()
    return "0x" + w_target + w_value + w_offset + w_pred + w_delay + w_len + w_data


def test_decode_upgrade_to_and_call_and_proxy_admin():
    target_eth = "0xbcfc42391e55484129191edfcc766a2c6f9eb503"
    new_impl = "0x1111111111111111111111111111111111111111"
    cd1 = bytes.fromhex("4f1ef286" + new_impl[2:].rjust(64, "0") + f"{64:064x}" + f"{0:064x}")
    log1 = {
        "address": "0x" + "99" * 20,
        "topics": [CALL_SCHEDULED_TOPIC0, "0x" + "aa" * 32, "0x" + "00" * 32],
        "data": _encode_call_scheduled(target_eth, cd1, delay=86400),
        "blockNumber": hex(26500593),
        "transactionHash": "0x" + "12" * 32,
    }
    dec1 = decode_call_scheduled_log(1, log1)
    assert dec1 is not None
    assert dec1.target == target_eth
    assert dec1.proxy_address == target_eth
    assert dec1.new_impl == new_impl
    assert dec1.selector == "0x4f1ef286"
    assert dec1.delay_sec == 86400

    # ProxyAdmin.upgrade(proxy, newImpl)
    proxy_op = "0xa31f1e608c93682b1560d116622890194d812dd9"
    cd2 = bytes.fromhex("99a88ec4" + proxy_op[2:].rjust(64, "0") + new_impl[2:].rjust(64, "0"))
    log2 = {
        "address": "0x" + "88" * 20,
        "topics": [CALL_SCHEDULED_TOPIC0, "0x" + "bb" * 32, "0x" + "00" * 32],
        "data": _encode_call_scheduled("0x" + "77" * 20, cd2, delay=172800),
        "blockNumber": hex(160337420),
        "transactionHash": "0x" + "34" * 32,
    }
    dec2 = decode_call_scheduled_log(10, log2)
    assert dec2 is not None
    assert dec2.proxy_address == proxy_op
    assert dec2.new_impl == new_impl
    assert dec2.selector == "0x99a88ec4"
