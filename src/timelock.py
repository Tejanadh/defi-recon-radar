"""Pre-execution TimelockController (CallScheduled / CallExecuted / Cancelled) upgrade watcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from src.config import (
    CALL_EXECUTED_TOPIC0,
    CALL_SCHEDULED_TOPIC0,
    CANCELLED_TOPIC0,
    EIP1967_IMPL_SLOT,
)
from src.classify import extract_address_from_word
from src.rpc import RpcError, RpcPool

UPGRADE_SELECTORS: dict[str, str] = {
    "0x3659cfe6": "upgradeTo(address)",
    "0x4f1ef286": "upgradeToAndCall(address,bytes)",
    "0x99a88ec4": "upgrade(address,address)",
    "0x9623609d": "upgradeAndCall(address,address,bytes)",
    "0xd784d426": "setImplementation(address)",
}


@dataclass
class DecodedTimelockUpgrade:
    chain_id: int
    timelock_address: str
    op_id: str
    target: str
    proxy_address: str
    new_impl: str
    selector: str
    signature: str
    delay_sec: int
    block_number: int
    tx_hash: str
    calldata_hex: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _word_at(raw_bytes: bytes, byte_offset: int) -> bytes:
    if byte_offset + 32 > len(raw_bytes):
        return b""
    return raw_bytes[byte_offset : byte_offset + 32]


def _addr_from_bytes32(word: bytes) -> str:
    if len(word) != 32:
        return ""
    addr = "0x" + word[12:].hex()
    if addr == "0x0000000000000000000000000000000000000000":
        return ""
    return addr


def decode_call_scheduled_log(chain_id: int, log: dict[str, Any]) -> DecodedTimelockUpgrade | None:
    """
    Decode OZ TimelockController CallScheduled(bytes32 id, uint256 index, address target,
    uint256 value, bytes data, bytes32 predecessor, uint256 delay).
    Returns DecodedTimelockUpgrade only if calldata matches an upgrade selector.
    """
    topics = log.get("topics") or []
    if not topics or str(topics[0]).lower() != CALL_SCHEDULED_TOPIC0:
        return None

    op_id = str(topics[1]).lower() if len(topics) >= 2 else ""
    timelock_addr = str(log.get("address") or "").lower()
    tx_hash = str(log.get("transactionHash") or "").lower()
    block_num = int(str(log.get("blockNumber") or "0x0"), 16)

    data_hex = str(log.get("data") or "0x").removeprefix("0x")
    try:
        raw = bytes.fromhex(data_hex)
    except ValueError:
        return None

    if len(raw) < 5 * 32:
        return None

    target = _addr_from_bytes32(_word_at(raw, 0))
    # word 1 = value
    data_offset = int.from_bytes(_word_at(raw, 64), "big")
    # word 3 = predecessor
    delay_sec = int.from_bytes(_word_at(raw, 128), "big")

    if data_offset + 32 > len(raw):
        return None
    calldata_len = int.from_bytes(_word_at(raw, data_offset), "big")
    cd_start = data_offset + 32
    cd_end = cd_start + calldata_len
    if cd_end > len(raw) or calldata_len < 4:
        return None

    calldata = raw[cd_start:cd_end]
    selector = "0x" + calldata[:4].hex()
    if selector not in UPGRADE_SELECTORS:
        return None

    args = calldata[4:]
    if len(args) < 32:
        return None

    if selector in {"0x99a88ec4", "0x9623609d"}:
        # ProxyAdmin.upgrade(proxy, impl) / upgradeAndCall(proxy, impl, data)
        if len(args) < 64:
            return None
        proxy_addr = _addr_from_bytes32(args[0:32])
        new_impl = _addr_from_bytes32(args[32:64])
    else:
        proxy_addr = target
        new_impl = _addr_from_bytes32(args[0:32])

    if not proxy_addr or not new_impl:
        return None

    return DecodedTimelockUpgrade(
        chain_id=chain_id,
        timelock_address=timelock_addr,
        op_id=op_id,
        target=target,
        proxy_address=proxy_addr,
        new_impl=new_impl,
        selector=selector,
        signature=UPGRADE_SELECTORS[selector],
        delay_sec=delay_sec,
        block_number=block_num,
        tx_hash=tx_hash,
        calldata_hex="0x" + calldata.hex(),
    )


def scan_timelock_range(
    pool: RpcPool,
    from_block: int,
    to_block: int,
    state: dict[str, Any],
) -> tuple[list[DecodedTimelockUpgrade], int]:
    """
    Scan [from_block, to_block] for CallScheduled, CallExecuted, and Cancelled.
    Returns (decoded_upgrade_calls, total_call_scheduled_logs).
    """
    logs = pool.get_logs_chunk(
        from_block,
        to_block,
        topics=[[CALL_SCHEDULED_TOPIC0, CALL_EXECUTED_TOPIC0, CANCELLED_TOPIC0]],
    )
    ops_map: dict[str, dict[str, Any]] = state.setdefault("timelock_ops", {})
    upgrades: list[DecodedTimelockUpgrade] = []
    scheduled_count = 0

    for log in logs:
        topics = log.get("topics") or []
        if not topics:
            continue
        t0 = str(topics[0]).lower()
        op_id = str(topics[1]).lower() if len(topics) >= 2 else ""
        op_key = f"{pool.chain_id}:{op_id}" if op_id else ""

        if t0 == CALL_SCHEDULED_TOPIC0:
            scheduled_count += 1
            decoded = decode_call_scheduled_log(pool.chain_id, log)
            if decoded is not None:
                # Read current implementation slot for diffing
                try:
                    cur_impl = extract_address_from_word(
                        pool.get_storage_at(decoded.proxy_address, EIP1967_IMPL_SLOT, decoded.block_number)
                    )
                except RpcError:
                    cur_impl = ""
                decoded.extra["current_impl"] = cur_impl
                if op_key:
                    ops_map[op_key] = {
                        "status": "scheduled",
                        "proxy": decoded.proxy_address,
                        "new_impl": decoded.new_impl,
                        "delay_sec": decoded.delay_sec,
                        "block_number": decoded.block_number,
                    }
                upgrades.append(decoded)
        elif t0 in {CALL_EXECUTED_TOPIC0, CANCELLED_TOPIC0} and op_key and op_key in ops_map:
            ops_map[op_key]["status"] = "executed" if t0 == CALL_EXECUTED_TOPIC0 else "cancelled"

    return upgrades, scheduled_count
