# DeFi Recon Radar

High-precision, serverless DeFi recon, EIP-1967 / Beacon proxy upgrade diffing, pre-execution Timelock watcher, USD value filter, and optional Gemini AI pre-audit Telegram engine built for **Private Responsible Disclosure**.

## Architecture

- **`src/rpc.py`**: Multi-endpoint JSON-RPC failover pool (`RpcPool`) with adaptive chunk halving, random secondary cross-checking, and loud failure (`ScanResult`).
- **`src/classify.py`**: Archive-slot & `eth_getCode` classifier separating `REAL_UPGRADE`, `DEPLOY_INIT` (suppressed + clone-flood collapsed), `REEMIT_SAME`, `BEACON_PROXY_SET`, `BEACON_REPOINT`, `BEACON_IMPL_UPGRADE`, and `UNKNOWN_RETRY`.
- **`src/sources.py`**: Multi-provider Solidity fetcher: **Sourcify v2** → **Etherscan V2** → **Blockscout v2** (with Cloudflare HTML challenge detection and 72h `pending_sources` retry queue).
- **`src/diffing.py` & `src/filters.py`**: Normalized per-file diffing (CRLF/BOM/comments/SPDX/pragma/import-order insensitive), vendored library & flattened-block classifier, diff-only risk scoring (`score_upgrade`), and `PUSH4` bytecode selector diffing.
- **`src/timelock.py`**: Pre-execution `CallScheduled` decoder for `upgradeTo`, `upgradeToAndCall`, `ProxyAdmin.upgrade`, and `upgradeAndCall`.
- **`src/value.py`**: Target USD exposure estimator taking `max(Multicall3 holdings, proxy tokenSupply, DeFiLlama protocol TVL)`.
- **`src/radar.py`**: Stateless DeFiLlama `/protocols` scanner using `change_1h` / `change_1d` (no per-run `tvl_snapshots`).
- **`src/outbox.py` & `src/health.py`**: Persistent Telegram delivery outbox, gap-check interval tracker, and 6h rate-limited `RADAR DEGRADED` alerts.

## Alert Classes

| Class | Meaning |
|---|---|
| `UPGRADE_QUEUED` | `TimelockController.CallScheduled` carrying an upgrade selector — days/hours of lead time before execution |
| `REAL_UPGRADE` | Live EIP-1967 slot changed (`old != 0`, `old != new`) passing `MIN_TARGET_USD` and `MIN_SIGNAL_SCORE` |
| `SOURCE_PENDING` | Live upgrade whose new implementation is not verified yet (queued for 72h retry + bytecode delta shown) |
| `UPGRADE_VERIFIED` | Previously `SOURCE_PENDING` upgrade whose Solidity source just verified (diff attached) |
| `BEACON_IMPL_UPGRADE` / `BEACON_REPOINT` | Beacon implementation changed or beacon proxy repointed |
| `SILENT_UPGRADE` / `METAMORPHIC_REDEPLOY` | Watched proxy slot changed without an event, or runtime code hash changed within 1h |
| `FRESH_VERIFIED` | Newly verified non-spam contract on Sourcify v2 scoring `>= MIN_SIGNAL_SCORE` |

## Configuration & Secrets

All secrets live in GitHub Actions Secrets or an untracked local `.env`:
- **Required**: `BOT_TOKEN`, `CHAT_ID`
- **Recommended**: `ETHERSCAN_API_KEY`
- **Optional**: `GEMINI_API_KEY`, `GEMINI_MODEL`, `ENVIO_API_TOKEN`, `SAFE_API_KEY`, `HEALTHCHECK_URL`, `RPC_URLS_1`, `RPC_URLS_10`, `RPC_URLS_8453`, `RPC_URLS_42161`

Key env-overridable thresholds (`src/config.py`):
- `MIN_SIGNAL_SCORE` (default `4`)
- `MIN_TARGET_USD` (default `500000`)
- `UNPRICED_POLICY` (`digest` default, or `alert`)
- `SURGE_1D_PCT` (`35`), `SURGE_1H_PCT` (`15`)
- `FIRST_RUN_LOOKBACK_HOURS` (`24`), `MAX_CATCHUP_HOURS` (`72`)

## Fast path

The 30-minute GitHub Actions job stays the Python daily scan (proxy diffs, timelocks, the checkpointed 4-chain run). Two modules sit next to it:

- `watcher/` (Go) subscribes to BSC new heads, reads receipts, and sends Telegram review hints. `go run . run` from `watcher/`. A second HTTP and websocket URL is the fallback (`RPC_URLS_56`, `BSC_WSS_URLS`, or the public defaults).
- `filters/` (Rust) is `radar-filters`. It reads one JSON request on stdin and writes review hints. Build with `cargo build --release` in `filters/`. Python calls it when the binary is present (`RADAR_FILTERS_BIN`).

```bash
cd filters && cargo build --release
cd ../watcher && go test ./...
cd .. && PYTHONPATH=. pytest -q
```

Hits are review hints, not findings. The watcher does not send transactions.

## Running Tests & Backtest

```bash
pip install -r requirements.txt
bash scripts/check_no_secrets.sh
PYTHONPATH=. pytest -q
PYTHONPATH=. python -m scripts.preflight --chains all
PYTHONPATH=. python scripts/backtest.py --chains 1,10,8453,42161 --hours 24
```

## Design References (Borrowed Monitor Techniques)
- **Slot as source of truth** (`Upgraded` event treated as hint): `src/classify.py`
- **BeaconUpgraded & beacon `implementation()` handling**: `src/classify.py`
- **Persistent cursor + overlap ranges** (OpenZeppelin Monitor `BlockWatcherService` pattern): `src/proxy_diff.py`, `src/health.py`
- **Pre-execution `CallScheduled` timelock alerts** (Hexagate/Hypernative/SmartAlert pattern): `src/timelock.py`
- **Bytecode selector diff & 1h code-hash metamorphic recheck** (OAK-M03): `src/diffing.py`, `src/proxy_diff.py`
- **USD exposure routing** (Hexagate/Hypernative severity filtering): `src/value.py`
- **Independent multi-provider ground-truth backtest**: `tests/gt_oracle.py`, `scripts/backtest.py`
