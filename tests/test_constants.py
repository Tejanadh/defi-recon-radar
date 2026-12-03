"""Recompute all topic0 hashes, selectors, and EIP-1967 storage slots with keccak."""

from eth_hash.auto import keccak

from src.config import (
    ADMIN_CHANGED_TOPIC0,
    BEACON_IMPL_SELECTOR,
    BEACON_UPGRADED_TOPIC0,
    CALL_EXECUTED_TOPIC0,
    CALL_SCHEDULED_TOPIC0,
    CANCELLED_TOPIC0,
    EIP1967_ADMIN_SLOT,
    EIP1967_BEACON_SLOT,
    EIP1967_IMPL_SLOT,
    QUEUE_TX_TOPIC0,
    UPGRADED_TOPIC0,
)


def _topic0(sig: str) -> str:
    return "0x" + keccak(sig.encode("utf-8")).hex()


def _eip1967_slot(name: str) -> str:
    val = int.from_bytes(keccak(name.encode("utf-8")), "big") - 1
    return "0x" + val.to_bytes(32, "big").hex()


def test_topic0_hashes():
    assert UPGRADED_TOPIC0 == _topic0("Upgraded(address)")
    assert BEACON_UPGRADED_TOPIC0 == _topic0("BeaconUpgraded(address)")
    assert ADMIN_CHANGED_TOPIC0 == _topic0("AdminChanged(address,address)")
    assert CALL_SCHEDULED_TOPIC0 == _topic0(
        "CallScheduled(bytes32,uint256,address,uint256,bytes,bytes32,uint256)"
    )
    assert CALL_EXECUTED_TOPIC0 == _topic0("CallExecuted(bytes32,uint256,address,uint256,bytes)")
    assert CANCELLED_TOPIC0 == _topic0("Cancelled(bytes32)")
    assert QUEUE_TX_TOPIC0 == _topic0(
        "QueueTransaction(bytes32,address,uint256,string,bytes,uint256)"
    )


def test_eip1967_slots_and_selectors():
    assert EIP1967_IMPL_SLOT == _eip1967_slot("eip1967.proxy.implementation")
    assert EIP1967_ADMIN_SLOT == _eip1967_slot("eip1967.proxy.admin")
    assert EIP1967_BEACON_SLOT == _eip1967_slot("eip1967.proxy.beacon")
    assert BEACON_IMPL_SELECTOR == _topic0("implementation()")[:10]
