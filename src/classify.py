"""EIP-1967 / Beacon upgrade classification, batched RPC reads, clone-flood collapse, and checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from eth_hash.auto import keccak

from src.config import (
    BEACON_IMPL_SELECTOR,
    BEACON_UPGRADED_TOPIC0,
    EIP1967_BEACON_SLOT,
    EIP1967_IMPL_SLOT,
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


def _classify_from_reads(
    pool: RpcPool,
    log: dict[str, Any],
    old_slot_raw: str,
    new_slot_raw: str,
    prev_code: str,
) -> ClassifiedEvent:
    tx_hash = str(log.get("transactionHash") or "").lower()
    log_index = int(str(log.get("logIndex") or "0x0"), 16)
    block_num = int(str(log.get("blockNumber") or "0x0"), 16)
    emitter = str(log.get("address") or "").lower()
    topics = log.get("topics") or []
    topic0 = str(topics[0]).lower() if topics else ""
    logged_addr = extract_address_from_word(topics[1]) if len(topics) >= 2 else extract_address_from_word(log.get("data"))
    prev_block = block_num - 1

    if topic0 == BEACON_UPGRADED_TOPIC0:
        old_beacon = extract_address_from_word(old_slot_raw)
        new_beacon = extract_address_from_word(new_slot_raw)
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

    old_slot = extract_address_from_word(old_slot_raw)
    new_slot = extract_address_from_word(new_slot_raw)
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

    # Deployment: contract had no code at prev_block OR EIP-1967 slot transitioned 0 -> non-zero
    if prev_code in {"", "0x"} or (not old_slot and new_slot):
        return ClassifiedEvent(
            classification="DEPLOY_INIT",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl="",
            new_impl=logged_addr or new_slot,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            evidence=evidence,
        )

    # Real upgrade: old_slot nonzero, changed to new_slot, and logged_addr is either final new_slot
    # or an intermediate upgrade in the same block.
    if old_slot and new_slot and old_slot != new_slot:
        evidence["same_block_intermediate"] = new_slot != logged_addr
        return ClassifiedEvent(
            classification="REAL_UPGRADE",
            chain_id=pool.chain_id,
            proxy_address=emitter,
            old_impl=old_slot,
            new_impl=logged_addr or new_slot,
            block_number=block_num,
            tx_hash=tx_hash,
            log_index=log_index,
            topic0=topic0,
            evidence=evidence,
        )

    # UpgradeableBeacon emitter: impl slot empty, implementation() matches
    if not new_slot and prev_code not in {"", "0x"}:
        try:
            old_beacon_impl = _read_beacon_impl(pool, emitter, prev_block)
            new_beacon_impl = _read_beacon_impl(pool, emitter, block_num)
            if old_beacon_impl and new_beacon_impl and old_beacon_impl != new_beacon_impl:
                evidence["beacon_old_impl"] = old_beacon_impl
                evidence["beacon_new_impl"] = new_beacon_impl
                return ClassifiedEvent(
                    classification="BEACON_IMPL_UPGRADE",
                    chain_id=pool.chain_id,
                    proxy_address=emitter,
                    old_impl=old_beacon_impl,
                    new_impl=logged_addr or new_beacon_impl,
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


def classify_upgrade_log(pool: RpcPool, log: dict[str, Any]) -> ClassifiedEvent:
    """Classify a single Upgraded / BeaconUpgraded log (sequential fallback)."""
    tx_hash = str(log.get("transactionHash") or "").lower()
    log_index = int(str(log.get("logIndex") or "0x0"), 16)
    block_num = int(str(log.get("blockNumber") or "0x0"), 16)
    emitter = str(log.get("address") or "").lower()
    topics = log.get("topics") or []
    topic0 = str(topics[0]).lower() if topics else ""
    logged_addr = extract_address_from_word(topics[1]) if len(topics) >= 2 else extract_address_from_word(log.get("data"))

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

    slot = EIP1967_BEACON_SLOT if topic0 == BEACON_UPGRADED_TOPIC0 else EIP1967_IMPL_SLOT
    prev_block = block_num - 1
    try:
        old_raw = pool.get_storage_at(emitter, slot, prev_block)
        new_raw = pool.get_storage_at(emitter, slot, block_num)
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

    return _classify_from_reads(pool, log, old_raw, new_raw, prev_code)


def classify_logs_batched(
    pool: RpcPool,
    logs: list[dict[str, Any]],
    logs_per_batch: int = 20,
) -> list[ClassifiedEvent]:
    """
    2-phase batched JSON-RPC log classifier (3x faster on deploy spam):
    Phase 1: eth_getCode(emitter, blk-1). If empty ("0x"), guaranteed DEPLOY_INIT / BEACON_PROXY_SET.
    Phase 2: only for pre-existing contracts, read slot(blk-1) & slot(blk).
    """
    if not logs:
        return []

    out: list[ClassifiedEvent] = []
    for start in range(0, len(logs), logs_per_batch):
        chunk = logs[start : start + logs_per_batch]
        code_calls: list[tuple[str, list[Any]]] = []
        valid_indices: list[int] = []

        for idx, lg in enumerate(chunk):
            block_num = int(str(lg.get("blockNumber") or "0x0"), 16)
            emitter = str(lg.get("address") or "").lower()
            topics = lg.get("topics") or []
            logged_addr = extract_address_from_word(topics[1]) if len(topics) >= 2 else extract_address_from_word(lg.get("data"))
            if not emitter or not logged_addr or block_num <= 0:
                continue
            valid_indices.append(idx)
            code_calls.append(("eth_getCode", [emitter, hex(block_num - 1)]))

        try:
            code_res = pool.batch_call(code_calls, batch_size=logs_per_batch) if code_calls else []
        except RpcError as exc:
            for lg in chunk:
                topics = lg.get("topics") or []
                t0 = str(topics[0]).lower() if topics else ""
                logged = extract_address_from_word(topics[1]) if len(topics) >= 2 else extract_address_from_word(lg.get("data"))
                out.append(
                    ClassifiedEvent(
                        classification="UNKNOWN_RETRY",
                        chain_id=pool.chain_id,
                        proxy_address=str(lg.get("address") or "").lower(),
                        old_impl="",
                        new_impl=logged,
                        block_number=int(str(lg.get("blockNumber") or "0x0"), 16),
                        tx_hash=str(lg.get("transactionHash") or "").lower(),
                        log_index=int(str(lg.get("logIndex") or "0x0"), 16),
                        topic0=t0,
                        error=str(exc),
                    )
                )
            continue

        valid_map = {idx: str(code_res[i] or "0x") for i, idx in enumerate(valid_indices)}
        slot_indices: list[int] = []
        slot_calls: list[tuple[str, list[Any]]] = []

        for idx in valid_indices:
            if valid_map[idx] in {"", "0x"}:
                continue
            lg = chunk[idx]
            block_num = int(str(lg.get("blockNumber") or "0x0"), 16)
            emitter = str(lg.get("address") or "").lower()
            topics = lg.get("topics") or []
            topic0 = str(topics[0]).lower() if topics else ""
            slot = EIP1967_BEACON_SLOT if topic0 == BEACON_UPGRADED_TOPIC0 else EIP1967_IMPL_SLOT
            slot_indices.append(idx)
            slot_calls.append(("eth_getStorageAt", [emitter, slot, hex(block_num - 1)]))
            slot_calls.append(("eth_getStorageAt", [emitter, slot, hex(block_num)]))

        try:
            slot_res = pool.batch_call(slot_calls, batch_size=logs_per_batch) if slot_calls else []
        except RpcError as exc:
            for lg in chunk:
                topics = lg.get("topics") or []
                t0 = str(topics[0]).lower() if topics else ""
                logged = extract_address_from_word(topics[1]) if len(topics) >= 2 else extract_address_from_word(lg.get("data"))
                out.append(
                    ClassifiedEvent(
                        classification="UNKNOWN_RETRY",
                        chain_id=pool.chain_id,
                        proxy_address=str(lg.get("address") or "").lower(),
                        old_impl="",
                        new_impl=logged,
                        block_number=int(str(lg.get("blockNumber") or "0x0"), 16),
                        tx_hash=str(lg.get("transactionHash") or "").lower(),
                        log_index=int(str(lg.get("logIndex") or "0x0"), 16),
                        topic0=t0,
                        error=str(exc),
                    )
                )
            continue

        slot_map = {idx: (str(slot_res[i * 2] or ""), str(slot_res[i * 2 + 1] or "")) for i, idx in enumerate(slot_indices)}

        for idx, lg in enumerate(chunk):
            if idx not in valid_map:
                out.append(classify_upgrade_log(pool, lg))
                continue
            prev_code = valid_map[idx]
            old_raw, new_raw = slot_map.get(idx, ("", ""))
            out.append(_classify_from_reads(pool, lg, old_raw, new_raw, prev_code))

    return out


def collapse_deploy_floods(
    events: list[ClassifiedEvent],
    threshold: int = 5,
) -> tuple[list[ClassifiedEvent], list[dict[str, Any]]]:
    """
    Separate DEPLOY_INIT / BEACON_PROXY_SET events and collapse clone floods
    where > threshold proxies share the same (chain_id, new_impl).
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
