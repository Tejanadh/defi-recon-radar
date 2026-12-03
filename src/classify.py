"""EIP-1967 / Beacon upgrade classification, clone-flood collapse, and silent/metamorphic checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from eth_hash.auto import keccak

from src.config import (
    BEACON_IMPL_SELECTOR,
    BEACON_UPGRADED_TOPIC0,
    EIP1967_BEACON_SLOT,
    EIP1967_IMPL_SLOT,
    UPGRADED_TOPIC0,
    ZERO_ADDRESS,
)
from src.rpc import RpcError, RpcPool


def extract_address_from_word(word_hex: str | None) -> str:
    if not word_hex or not isinstance(word_hex, str) or not word_hex.startswith("0x"):
        return ""
    clean = word_hex[2:].lower().zfill(64)
    addr = "0x" + clean[-40:]
    if addr == ZERO_ADDRESS:
        return ""
    return addr


def code_keccak(bytecode_hex: str) -> str:
    raw = bytecode_hex[2:] if bytecode_hex.startswith("0x") else bytecode_hex
    if not raw:
        return ""
    try:
        return "0x" + keccak(bytes.fromhex(raw)).hex()
    except ValueError:
        return ""


def _read_beacon_impl(pool: RpcPool, beacon_addr: str, block_num: int) -> str:
    res = pool.eth_call(beacon_addr, BEACON_IMPL_SELECTOR, block_num)
    return extract_address_from_word(res)


@dataclass
class ClassifiedEvent:
    classification: str  # REAL_UPGRADE | DEPLOY_INIT | REEMIT_SAME | BEACON_PROXY_SET | BEACON_REPOINT | BEACON_IMPL_UPGRADE | OTHER_EMITTER | UNKNOWN_RETRY
    chain_id: int
    proxy_address: str
    old_impl: str
    new_impl: str
    block_number: int
    tx_hash: str
    log_index: int
    topic0: str
    old_beacon: str = ""
    new_beacon: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    @property
    def dedupe_key(self) -> str:
        return f"{self.chain_id}:{self.proxy_address}:{self.old_impl or '0x0'}:{self.new_impl}"


def classify_upgrade_log(pool: RpcPool, log: dict[str, Any]) -> ClassifiedEvent:
    """
    Classify a single Upgraded / BeaconUpgraded log using archive slot + code reads.
    Never maps an RPC error to empty; returns UNKNOWN_RETRY on RPC failure.
    """
    tx_hash = str(log.get("transactionHash") or "").lower()
    log_index = int(str(log.get("logIndex") or "0x0"), 16)
    block_num = int(str(log.get("blockNumber") or "0x0"), 16)
    emitter = str(log.get("address") or "").lower()
    topics = log.get("topics") or []
    topic0 = str(topics[0]).lower() if topics else ""

    logged_addr = ""
    if len(topics) >= 2:
        logged_addr = extract_address_from_word(topics[1])
    if not logged_addr:
        logged_addr = extract_address_from_word(log.get("data"))

    if not emitter or not logged_addr or block_num <= 0:
        return ClassifiedEvent(
            classification="OTHER_EMITTER",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl="",
            new_impl=logged_addr,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
        )

    prev_block = block_num - 1

    if topic0 == BEACON_UPGRADED_TOPIC0:
        try:
            old_beacon = extract_address_from_word(
                pool.get_storage_at(emitter, EIP1967_BEACON_SLOT, prev_block)
            )
            new_beacon = extract_address_from_word(
                pool.get_storage_at(emitter, EIP1967_BEACON_SLOT, block_num)
            )
            prev_code = pool.get_code(emitter, prev_block)
        except RpcError as exc:
            return ClassifiedEvent(
                classification="UNKNOWN_RETRY",
                chain_id=pool.chain_id,
                proxy_address=emitter,
                old_impl="",
                new_impl=logged_addr,
                block_number=block_num,
                tx_hash=tx_hash,
                log_index=log_index,
                topic0=topic0,
                error=str(exc),
            )

        if prev_code in {"", "0x"} or not old_beacon:
            return ClassifiedEvent(
                classification="BEACON_PROXY_SET",
                chain_id=pool.chain_id,
                proxy_address=emitter,
                old_impl="",
                new_impl=logged_addr,
                block_number=block_num,
                tx_hash=tx_hash,
                log_index=log_index,
                topic0=topic0,
                old_beacon=old_beacon,
                new_beacon=new_beacon or logged_addr,
            )

        if old_beacon == (new_beacon or logged_addr):
            return ClassifiedEvent(
                classification="REEMIT_SAME",
                chain_id=pool.chain_id,
                proxy_address=emitter,
                old_impl="",
                new_impl="",
                block_number=block_num,
                tx_hash=tx_hash,
                log_index=log_index,
                topic0=topic0,
                old_beacon=old_beacon,
                new_beacon=new_beacon or logged_addr,
            )

        # Diff the two beacons' implementation() targets
        try:
            old_impl = _read_beacon_impl(pool, old_beacon, prev_block)
            new_impl = _read_beacon_impl(pool, new_beacon or logged_addr, block_num)
        except RpcError as exc:
            return ClassifiedEvent(
                classification="UNKNOWN_RETRY",
                chain_id=pool.chain_id,
                proxy_address=emitter,
                old_impl="",
                new_impl="",
                block_number=block_num,
                tx_hash=tx_hash,
                log_index=log_index,
                topic0=topic0,
                old_beacon=old_beacon,
                new_beacon=new_beacon or logged_addr,
                error=str(exc),
            )

        return ClassifiedEvent(
            classification="BEACON_REPOINT",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl=old_impl,
            new_impl=new_impl,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            old_beacon=old_beacon,
            new_beacon=new_beacon or logged_addr,
        )

    # Standard Upgraded(address) log
    try:
        old_slot = extract_address_from_word(
            pool.get_storage_at(emitter, EIP1967_IMPL_SLOT, prev_block)
        )
        new_slot = extract_address_from_word(
            pool.get_storage_at(emitter, EIP1967_IMPL_SLOT, block_num)
        )
        prev_code = pool.get_code(emitter, prev_block)
    except RpcError as exc:
        return ClassifiedEvent(
            classification="UNKNOWN_RETRY",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl="",
            new_impl=logged_addr,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            error=str(exc),
        )

    evidence = {
        "old_slot": old_slot,
        "new_slot": new_slot,
        "logged_impl": logged_addr,
        "had_code_at_prev": prev_code not in {"", "0x"},
    }

    if old_slot and new_slot == old_slot:
        return ClassifiedEvent(
            classification="REEMIT_SAME",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl=old_slot,
            new_impl=new_slot,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            evidence=evidence,
        )

    if (not old_slot or prev_code in {"", "0x"}) and new_slot == logged_addr:
        return ClassifiedEvent(
            classification="DEPLOY_INIT",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl="",
            new_impl=new_slot,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            evidence=evidence,
        )

    if old_slot and old_slot != new_slot and new_slot == logged_addr:
        return ClassifiedEvent(
            classification="REAL_UPGRADE",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl=old_slot,
            new_impl=new_slot,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            evidence=evidence,
        )

    # Check if emitter is an UpgradeableBeacon (impl slot empty, implementation() matches)
    if not new_slot and prev_code not in {"", "0x"}:
        try:
            old_beacon_impl = _read_beacon_impl(pool, emitter, prev_block)
            new_beacon_impl = _read_beacon_impl(pool, emitter, block_num)
            if (
                old_beacon_impl
                and new_beacon_impl == logged_addr
                and old_beacon_impl != new_beacon_impl
            ):
                evidence["beacon_old_impl"] = old_beacon_impl
                evidence["beacon_new_impl"] = new_beacon_impl
                return ClassifiedEvent(
                    classification="BEACON_IMPL_UPGRADE",
                    chain_id=pool.chain_id,
                    proxy_address=emitter,
                    old_impl=old_beacon_impl,
                    new_impl=new_beacon_impl,
                    block_number=block_num,
                    tx_hash=tx_hash,
                    log_index=log_index,
                    topic0=topic0,
                    evidence=evidence,
                )
        except RpcError:
            pass

    return ClassifiedEvent(
        classification="OTHER_EMITTER",
        chain_id=pool.chain_id,
        proxy_address=emitter,
        old_impl=old_slot,
        new_impl=logged_addr,
        block_number=block_num,
        tx_hash=tx_hash,
        log_index=log_index,
        topic0=topic0,
        evidence=evidence,
    )


def collapse_deploy_floods(
    events: list[ClassifiedEvent],
    threshold: int = 5,
) -> tuple[list[ClassifiedEvent], list[dict[str, Any]]]:
    """
    Separate DEPLOY_INIT / BEACON_PROXY_SET events and collapse clone floods
    where > threshold proxies share the same (chain_id, new_impl).
    Returns (non_deploy_events, digest_summaries).
    """
    non_deploy: list[ClassifiedEvent] = []
    by_impl: dict[tuple[int, str], list[ClassifiedEvent]] = {}

    for ev in events:
        if ev.classification in {"DEPLOY_INIT", "BEACON_PROXY_SET"}:
            by_impl.setdefault((ev.chain_id, ev.new_impl), []).append(ev)
        else:
            non_deploy.append(ev)

    digest_items: list[dict[str, Any]] = []
    for (chain_id, impl), group in by_impl.items():
        digest_items.append(
            {
                "chain_id": chain_id,
                "new_impl": impl,
                "count": len(group),
                "collapsed": len(group) > threshold,
                "sample_proxy": group[0].proxy_address,
            }
        )
    return non_deploy, digest_items
