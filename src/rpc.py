"""Resilient multi-endpoint EVM JSON-RPC pool with chunk halving and cross-checking."""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Any

import requests

from src.config import (
    BEACON_UPGRADED_TOPIC0,
    EVM_CHAINS,
    HTTP_HEADERS,
    UPGRADED_TOPIC0,
)

FAILOVER_RPC_CODES = {-32005, -32011, -32600, -32602, -32701, 35}


class RpcError(RuntimeError):
    """Raised when all RPC endpoints fail for a request."""


@dataclass
class ScanResult:
    chain_id: int
    from_block: int
    to_block: int
    ok: bool
    error: str = ""
    logs_count: int = 0
    degraded_notes: list[str] = field(default_factory=list)


def _is_range_too_large(err_msg: str, code: int | None) -> bool:
    low = err_msg.lower()
    if code in {-32005, -32602} and any(
        k in low for k in ("range", "block", "limit", "exceed", "too many", "maximum", "1000")
    ):
        return True
    return any(
        k in low
        for k in (
            "block range",
            "range is too large",
            "exceed maximum block",
            "maximum 1000 blocks",
            "too many results",
            "query returned more than",
            "log response size exceeded",
        )
    )


class RpcPool:
    """Ordered failover RPC pool with adaptive chunking and random cross-checking."""

    def __init__(
        self,
        chain_id: int,
        urls: tuple[str, ...] | list[str] | None = None,
        chunks: tuple[int, ...] | list[int] | None = None,
        timeout: float = 12.0,
        max_attempts: int = 3,
        cross_check_rate: float = 0.1,
    ) -> None:
        cfg = EVM_CHAINS.get(chain_id)
        if urls is not None:
            self.urls = list(urls)
        elif cfg is not None:
            self.urls = list(cfg.rpc_urls)
        else:
            raise ValueError(f"Unknown chain_id {chain_id} and no RPC urls supplied")

        if chunks is not None:
            base_chunks = list(chunks)
        elif cfg is not None:
            base_chunks = list(cfg.rpc_chunks)
        else:
            base_chunks = [1000] * len(self.urls)

        while len(base_chunks) < len(self.urls):
            base_chunks.append(base_chunks[-1] if base_chunks else 1000)

        self.chain_id = chain_id
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.cross_check_rate = cross_check_rate
        self.max_chunks: dict[str, int] = {
            url: max(10, int(c)) for url, c in zip(self.urls, base_chunks)
        }
        self.degraded_notes: list[str] = []

    def _single_rpc_call(self, url: str, method: str, params: list[Any]) -> Any:
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        resp = requests.post(url, json=payload, headers=HTTP_HEADERS, timeout=self.timeout)
        if resp.status_code in {429} or resp.status_code >= 500:
            raise RpcError(f"HTTP {resp.status_code} from {url}")
        if resp.status_code >= 400:
            raise RpcError(f"HTTP {resp.status_code} from {url}: {resp.text[:160]}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise RpcError(f"Non-JSON response from {url}") from exc

        if not isinstance(data, dict):
            raise RpcError(f"Invalid JSON-RPC payload from {url}")

        if "error" in data and data["error"]:
            err = data["error"]
            code = err.get("code") if isinstance(err, dict) else None
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            exc = RpcError(f"RPC error ({method}, code={code}): {msg}")
            exc.rpc_code = code  # type: ignore[attr-defined]
            exc.rpc_msg = str(msg)  # type: ignore[attr-defined]
            raise exc

        return data.get("result")

    def call(self, method: str, params: list[Any]) -> Any:
        errors: list[str] = []
        for url in self.urls:
            for attempt in range(self.max_attempts):
                try:
                    return self._single_rpc_call(url, method, params)
                except (requests.RequestException, RpcError) as exc:
                    errors.append(f"{url}: {exc}")
                    code = getattr(exc, "rpc_code", None)
                    # Immediate failover on non-transient RPC policy codes
                    if code in FAILOVER_RPC_CODES:
                        break
                    if attempt < self.max_attempts - 1:
                        backoff = (0.4 * (2**attempt)) + random.uniform(0.0, 0.25)
                        time.sleep(backoff)
        raise RpcError(f"All RPC endpoints failed for {method} on chain {self.chain_id}: {'; '.join(errors[-3:])}")

    def block_number(self) -> int:
        res = self.call("eth_blockNumber", [])
        return int(res, 16)

    def get_storage_at(self, address: str, slot: str, block_number: int | str = "latest") -> str:
        tag = hex(block_number) if isinstance(block_number, int) else block_number
        res = self.call("eth_getStorageAt", [address, slot, tag])
        return str(res or "")

    def get_code(self, address: str, block_number: int | str = "latest") -> str:
        tag = hex(block_number) if isinstance(block_number, int) else block_number
        res = self.call("eth_getCode", [address, tag])
        return str(res or "0x")

    def eth_call(self, to: str, data: str, block_number: int | str = "latest") -> str:
        tag = hex(block_number) if isinstance(block_number, int) else block_number
        res = self.call("eth_call", [{"to": to, "data": data}, tag])
        return str(res or "0x")

    def get_logs_chunk(
        self,
        from_block: int,
        to_block: int,
        topics: list[Any],
    ) -> list[dict[str, Any]]:
        """
        Fetch address-less eth_getLogs over [from_block, to_block], automatically halving
        sub-ranges on 'range too large' errors and failing over across endpoints.
        """
        if from_block > to_block:
            return []

        errors: list[str] = []
        for idx, url in enumerate(self.urls):
            chunk = self.max_chunks.get(url, 1000)
            cursor = from_block
            collected: list[dict[str, Any]] = []
            endpoint_failed = False

            while cursor <= to_block:
                end = min(cursor + chunk - 1, to_block)
                filter_obj = {
                    "fromBlock": hex(cursor),
                    "toBlock": hex(end),
                    "topics": topics,
                }
                ok = False
                for attempt in range(self.max_attempts):
                    try:
                        res = self._single_rpc_call(url, "eth_getLogs", [filter_obj])
                        logs = res if isinstance(res, list) else []
                        collected.extend(logs)

                        # Cross-check 1 in 10 chunks against secondary endpoint if available
                        if (
                            idx == 0
                            and len(self.urls) > 1
                            and self.cross_check_rate > 0
                            and random.random() < self.cross_check_rate
                        ):
                            self._cross_check_chunk(self.urls[1], filter_obj, len(logs))

                        ok = True
                        break
                    except (requests.RequestException, RpcError) as exc:
                        code = getattr(exc, "rpc_code", None)
                        msg = getattr(exc, "rpc_msg", str(exc))
                        if _is_range_too_large(msg, code) and chunk > 10:
                            chunk = max(10, chunk // 2)
                            self.max_chunks[url] = chunk
                            end = min(cursor + chunk - 1, to_block)
                            filter_obj["toBlock"] = hex(end)
                            continue
                        errors.append(f"{url}: {exc}")
                        if code in FAILOVER_RPC_CODES:
                            break
                        if attempt < self.max_attempts - 1:
                            time.sleep((0.4 * (2**attempt)) + random.uniform(0.0, 0.2))

                if not ok:
                    endpoint_failed = True
                    break
                cursor = end + 1

            if not endpoint_failed:
                return collected

        raise RpcError(
            f"All RPC endpoints failed eth_getLogs [{from_block}..{to_block}] "
            f"on chain {self.chain_id}: {'; '.join(errors[-3:])}"
        )

    def _cross_check_chunk(
        self,
        secondary_url: str,
        filter_obj: dict[str, Any],
        primary_count: int,
    ) -> None:
        try:
            res = self._single_rpc_call(secondary_url, "eth_getLogs", [filter_obj])
            sec_count = len(res) if isinstance(res, list) else 0
            if sec_count != primary_count:
                note = (
                    f"Cross-check log count mismatch on chain {self.chain_id} "
                    f"[{filter_obj['fromBlock']}..{filter_obj['toBlock']}]: "
                    f"primary={primary_count}, secondary={sec_count}"
                )
                self.degraded_notes.append(note)
        except Exception:
            # Secondary timeout during optional cross-check does not invalidate primary
            pass


def fetch_upgrade_logs(
    pool: RpcPool,
    from_block: int,
    to_block: int,
) -> list[dict[str, Any]]:
    """Fetch address-less EIP-1967 Upgraded OR BeaconUpgraded logs."""
    return pool.get_logs_chunk(
        from_block,
        to_block,
        topics=[[UPGRADED_TOPIC0, BEACON_UPGRADED_TOPIC0]],
    )
