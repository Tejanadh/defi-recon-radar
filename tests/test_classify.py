"""Tests for EIP-1967 / Beacon upgrade classification and clone-flood collapse."""

from src.classify import ClassifiedEvent, classify_logs_batched, classify_upgrade_log, collapse_deploy_floods
from src.config import (
    BEACON_UPGRADED_TOPIC0,
    EIP1967_BEACON_SLOT,
    EIP1967_IMPL_SLOT,
    UPGRADED_TOPIC0,
)
from src.rpc import RpcError


class _FakePool:
    def __init__(self, chain_id, storage, code, calls=None, fail_storage=False):
        self.chain_id = chain_id
        self.storage = storage
        self.code = code
        self.calls = calls or {}
        self.fail_storage = fail_storage

    def get_storage_at(self, addr, slot, blk):
        if self.fail_storage:
            raise RpcError("archive node unavailable")
        return self.storage.get((addr.lower(), slot, blk), "0x" + "00" * 32)

    def get_code(self, addr, blk):
        return self.code.get((addr.lower(), blk), "0x60806040")

    def eth_call(self, to, data, blk):
        return self.calls.get((to.lower(), blk), "0x" + "00" * 32)

    def batch_call(self, calls, batch_size=15):
        out = []
        for method, params in calls:
            if method == "eth_getCode":
                blk = int(params[1], 16) if isinstance(params[1], str) else int(params[1])
                out.append(self.get_code(params[0], blk))
            elif method == "eth_getStorageAt":
                blk = int(params[2], 16) if isinstance(params[2], str) else int(params[2])
                out.append(self.get_storage_at(params[0], params[1], blk))
            else:
                out.append("0x")
        return out


def _pad(addr):
    return "0x" + addr.lower().removeprefix("0x").rjust(64, "0")


def _log(emitter, topic0, arg, blk, idx=0):
    return {
        "address": emitter,
        "topics": [topic0, _pad(arg)],
        "data": "0x",
        "blockNumber": hex(blk),
        "transactionHash": "0x" + "ab" * 32,
        "logIndex": hex(idx),
    }


def test_real_upgrade_vs_deploy_init_vs_reemit():
    proxy = "0xf30961bd6db121029e62aecf6888317a1d19035a"
    old_i = "0xa6a6afa400000000000000000000000000000001"
    new_i = "0xaaf1635800000000000000000000000000000002"

    pool = _FakePool(
        1,
        storage={
            (proxy, EIP1967_IMPL_SLOT, 26545649): _pad(old_i),
            (proxy, EIP1967_IMPL_SLOT, 26545650): _pad(new_i),
            # Deployment
            ("0x" + "99" * 20, EIP1967_IMPL_SLOT, 99): "0x" + "00" * 32,
            ("0x" + "99" * 20, EIP1967_IMPL_SLOT, 100): _pad(new_i),
            # Re-emit
            ("0x" + "88" * 20, EIP1967_IMPL_SLOT, 99): _pad(new_i),
            ("0x" + "88" * 20, EIP1967_IMPL_SLOT, 100): _pad(new_i),
        },
        code={("0x" + "99" * 20, 99): "0x"},
    )

    assert classify_upgrade_log(pool, _log(proxy, UPGRADED_TOPIC0, new_i, 26545650)).classification == "REAL_UPGRADE"
    assert classify_upgrade_log(pool, _log("0x" + "99" * 20, UPGRADED_TOPIC0, new_i, 100)).classification == "DEPLOY_INIT"
    assert classify_upgrade_log(pool, _log("0x" + "88" * 20, UPGRADED_TOPIC0, new_i, 100)).classification == "REEMIT_SAME"

    # Same-block double upgrade: logged_addr is intermediate, final new_slot != old_slot
    inter_i = "0x" + "77" * 20
    ev_double = classify_upgrade_log(pool, _log(proxy, UPGRADED_TOPIC0, inter_i, 26545650))
    assert ev_double.classification == "REAL_UPGRADE"
    assert ev_double.evidence.get("same_block_intermediate") is True


def test_classify_logs_batched_deploy_init_and_upgrade():
    proxy = "0xf30961bd6db121029e62aecf6888317a1d19035a"
    fresh_proxy = "0x" + "99" * 20
    old_i = "0xa6a6afa400000000000000000000000000000001"
    new_i = "0xaaf1635800000000000000000000000000000002"

    pool = _FakePool(
        10,
        storage={
            (proxy, EIP1967_IMPL_SLOT, 199): _pad(old_i),
            (proxy, EIP1967_IMPL_SLOT, 200): _pad(new_i),
        },
        code={(fresh_proxy, 99): "0x"},
    )
    events = classify_logs_batched(
        pool,
        [
            _log(fresh_proxy, UPGRADED_TOPIC0, new_i, 100, idx=0),
            _log(proxy, UPGRADED_TOPIC0, new_i, 200, idx=1),
        ],
    )
    assert [e.classification for e in events] == ["DEPLOY_INIT", "REAL_UPGRADE"]


def test_rpc_error_maps_to_unknown_retry_never_deploy():
    pool = _FakePool(1, storage={}, code={}, fail_storage=True)
    ev = classify_upgrade_log(pool, _log("0x" + "11" * 20, UPGRADED_TOPIC0, "0x" + "22" * 20, 100))
    assert ev.classification == "UNKNOWN_RETRY"


def test_beacon_impl_upgrade_and_repoint():
    beacon = "0x" + "bb" * 20
    old_i = "0x" + "01" * 20
    new_i = "0x" + "02" * 20
    b_proxy = "0x" + "cc" * 20
    b2 = "0x" + "dd" * 20

    pool = _FakePool(
        1,
        storage={
            (b_proxy, EIP1967_BEACON_SLOT, 199): _pad(beacon),
            (b_proxy, EIP1967_BEACON_SLOT, 200): _pad(b2),
        },
        code={},
        calls={
            (beacon, 99): _pad(old_i),
            (beacon, 100): _pad(new_i),
            (beacon, 199): _pad(old_i),
            (b2, 200): _pad(new_i),
        },
    )

    ev_impl = classify_upgrade_log(pool, _log(beacon, UPGRADED_TOPIC0, new_i, 100))
    assert ev_impl.classification == "BEACON_IMPL_UPGRADE"
    assert ev_impl.old_impl == old_i and ev_impl.new_impl == new_i

    ev_repoint = classify_upgrade_log(pool, _log(b_proxy, BEACON_UPGRADED_TOPIC0, b2, 200))
    assert ev_repoint.classification == "BEACON_REPOINT"
    assert ev_repoint.old_impl == old_i and ev_repoint.new_impl == new_i


def test_clone_flood_collapse():
    spam_impl = "0x" + "aa" * 20
    events = [
        ClassifiedEvent("DEPLOY_INIT", 1, f"0x{i:040x}", "", spam_impl, 100, "0x1", i, UPGRADED_TOPIC0)
        for i in range(1, 8)
    ]
    non_deploy, digest = collapse_deploy_floods(events, threshold=5)
    assert non_deploy == []
    assert len(digest) == 1
    assert digest[0]["collapsed"] is True and digest[0]["count"] == 7
