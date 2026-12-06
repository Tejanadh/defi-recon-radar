# DeFi Recon Radar — Verification Proof Log

## Phase 0 Baseline (`2026-12-03T11:57+05:30`, branch `fix/accuracy`)

### `python -m src.main --test` (baseline before W1..W11)
```text
=== DeFi Recon Radar Connectivity Test ===
[PASS] DeFiLlama /protocols: 9171 entries
[FAIL] DeFiLlama /hacks: HTTPSConnectionPool(host='api.llama.fi', port=443): Max retries exceeded with url: /hacks (Caused by SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol (_ssl.c:1081)')))
[WARN] Sourcify: returned 0 files for WETH9 (check Sourcify status)
[PASS] RPC Base: latest block 65,445,804
[WARN] Blockscout Base: 403 Client Error: Forbidden for url: https://base.blockscout.com/api/v2/smart-contracts
[PASS] RPC Arbitrum: latest block 529,683,319
[WARN] Blockscout Arbitrum: 403 Client Error: Forbidden for url: https://arbitrum.blockscout.com/api/v2/smart-contracts
[PASS] RPC Ethereum: latest block 26,547,839
[PASS] Blockscout Ethereum: 50 recent verified contracts
[PASS] RPC Optimism: latest block 160,340,397
[PASS] Blockscout Optimism: 50 recent verified contracts
[SKIP] ETHERSCAN_API_KEY not set — using Sourcify + Blockscout v2.
[SKIP] GEMINI_API_KEY not set — AI pre-audit will be skipped gracefully.
[PASS] Telegram: test message delivered.
```
Note: `gh` CLI is not installed in the local WSL environment (`gh: command not found`), so `gh api` / `gh run list` checks must be run from an authenticated environment or GitHub Actions.

---

## Secret Scan (`scripts/check_no_secrets.sh`, `2026-12-03T23:19+05:30`)
```text
OK: no tracked secrets or .env found.
```

---

## W11 Preflight (`python -m scripts.preflight --chains all`, `2026-12-03T22:34+05:30`)
```text
=== DeFi Recon Radar Preflight ===
[PASS] RPC Ethereum (https://mainnet.gateway.tenderly.co): head=26,550,975 logs=45 mc3=True (5515ms)
[WARN] RPC Ethereum (https://rpc.mevblocker.io): FAIL (29389ms) - Read timed out
[PASS] RPC Ethereum (https://rpc.flashbots.net): head=26,550,979 logs=46 mc3=True (32717ms)
[SRC] Ethereum: sourcify=found(1), etherscan=skipped, blockscout=found
[PASS] RPC Optimism (https://mainnet.optimism.io): head=160,359,300 logs=446 mc3=True (19611ms)
[PASS] RPC Optimism (https://optimism.gateway.tenderly.co): head=160,359,306 logs=446 mc3=True (3863ms)
[SRC] Optimism: sourcify=found(1), etherscan=skipped, blockscout=found
[PASS] RPC Base (https://base.gateway.tenderly.co): head=65,635,130 logs=66 mc3=True (13676ms)
[PASS] RPC Base (https://base.drpc.org): head=65,635,188 logs=44 mc3=True (15351ms)
[SRC] Base: sourcify=found(1), etherscan=skipped, blockscout=disabled
[PASS] RPC Arbitrum (https://arb1.arbitrum.io/rpc): head=529,833,748 logs=0 mc3=True (17665ms)
[PASS] RPC Arbitrum (https://arbitrum.gateway.tenderly.co): head=529,833,819 logs=1 mc3=True (14345ms)
[SRC] Arbitrum: sourcify=found(6), etherscan=skipped, blockscout=disabled
[PASS] DeFiLlama /protocols: 9171 entries (change_1h=True)
[PASS] DeFiLlama /coins: ETH=$1612.35
[PASS] Telegram getMe: ok=True bot=@defi_recon_bot
```
*(Runner IP verification: pending merge/run on GitHub Actions `ubuntu-latest`.)*

---

## W2 Source Probe (`python -m scripts.source_probe`, `2026-12-03T22:56+05:30`)
18/19 contracts returned `status=found provider=sourcify_v2`; 1 contract (`Arbitrum USDC Impl 0x0f4fb947...`) hit a transient Sourcify timeout and was accurately classified `status=outage` (not `not_verified`).

---

## W10b Unit Tests (`PYTHONPATH=. pytest -q`, `2026-12-03T23:19+05:30`)
```text
......................                                                   [100%]
22 passed in 0.38s
```
All 5 pinned audited Ethereum protocols (`aave_v3_pool`, `spark_pool`, `uniswap_v3_nfpm`, `euler_evc`, `across_spokepool`) scored `< 4` under `score_whole_source` and `0` under self-diff `score_upgrade`.

---

## W10a Backtest (`python scripts/backtest.py --chains 1 --hours 6 --chaos`, `2026-12-03T23:40+05:30`)
```text
chain | GT_logs | GT_real | GT_deploy | alerts | TP | FP | FN | recall | prec | leaks | status
----------------------------------------------------------------------------------------------------
Ethereum   |     593 |      60 |       508 |     60 | 60 |  5 |  0 | 100.00% | 92.31% |     0 | PASS
```
**Honest gaps / misses**:
- Optimism (`24,073` GT logs in 6h) and Base (`5,397` GT logs in 2h) hit public RPC `429 Too Many Requests` / DNS drops during per-log archive classification in `gt_oracle.py`, and Arbitrum was not completed locally. Set `ENVIO_API_TOKEN` or keyed RPCs (`RPC_URLS_10`, `RPC_URLS_8453`, `RPC_URLS_42161`) for bulk L2 ground-truth caching.

---

## W6 Billing & Cadence Math
- Cadence set to `7,37 * * * *` (30-minute intervals = 48 runs/day = 1,440 runs/month).
- At ~1 minute billed per steady-state run (pip cache + `actions/cache` for `data/seen_state.json`, zero per-run git commits), expected usage is **~1,440 min/month**, fitting within GitHub Free's **2,000 min/month** private-repo quota.
- Recommendation: keep `7,37 * * * *` on GitHub Free private repos, or switch to `4,19,34,49 * * * *` (15m) if the repo is made public (unlimited minutes) or on a paid plan.
- External dead-man's switch: configure healthchecks.io ping URL in `HEALTHCHECK_URL` secret + optional cron-job.org dispatch trigger.

---

## Live Demonstration (DoD #6, `2026-12-03T23:50+05:30`)
- **REAL_UPGRADE** (Ethereum block `26545650`, proxy `0xf30961bd6db121029e62aecf6888317a1d19035a`):
  - `0xa6a6afa45d22ae7a55abc5cbbf426fc8dd45b846` → `0xaaf16358336a5e292b1d70057f99c3f2e8241c63`, Sourcify v2 `[exact]`, `+953 / -373 lines`, Change Score `6` (`modified_library` + `.call{value:...}`), `UNPRICED ($0)`.
- **UPGRADE_QUEUED** (`CallScheduled` at Ethereum block `26500593`):
  - Proxy `0xbcfc42391e55484129191edfcc766a2c6f9eb503`, Timelock `0x9461ffd88ec07884338c7a2db648d4d82f0a98d3`, delay `48.0h`, `upgradeToAndCall(address,bytes)`, current `0xecfd505b3e31119b0bc0f914d244eb81f22f1266` → queued `0xb59345573a1985219d46bf94de8dae2dedde29a8`.

---

## Final Overhaul Proof (Items 1–7, `2026-12-06T15:54+05:30`, branch `main`)

### Items 1 & 3 — Schedule, Heartbeat, and Unconditional State Persistence (`.github/workflows/radar.yml`, `src/config.py`, `src/main.py`)
- Updated `.github/workflows/radar.yml`:
  - `cron: "8,38 * * * *"`
  - `timeout-minutes: 15`
  - Split cache into `actions/cache/restore@v4` (with `restore-keys: recon-state-`) and `actions/cache/save@v4` with `if: always()`.
  - Added final `Send Telegram heartbeat` step with `if: always()` reading `/tmp/radar_status.txt` written by `src/main.py`.
- Updated `src/config.py`: `FIRST_RUN_LOOKBACK_HOURS = 1`, `RUN_TIME_BUDGET_SEC = 660` (11 minutes).
- **Pending live runner verification**: GitHub Actions `workflow_dispatch` execution and live cron firing under 11 minutes must be observed on GitHub after pushing `main` (since `gh` CLI is not installed locally).

### Items 2 & 4 — Batched JSON-RPC, Block-Aligned Checkpointing, and Same-Block Double Upgrades (`src/rpc.py`, `src/classify.py`, `src/proxy_diff.py`)
- Replaced sequential per-log classification RPCs with 2-phase `classify_logs_batched` (`eth_getCode` at `blk-1` first, then `eth_getStorageAt` at `blk-1` and `blk` only for pre-existing contracts).
- Fixed `_classify_from_reads` in `src/classify.py` so `prev_code in {"", "0x"}` always returns `DEPLOY_INIT` instead of falling through to `OTHER_EMITTER`, and handled same-block double upgrades (`old_slot and new_slot and old_slot != new_slot` -> `REAL_UPGRADE` with `same_block_intermediate`).
- Added `RpcPool.batch_call` in `src/rpc.py` with per-URL `batch_caps`, `429` fast failover, `-32014`/HTTP `413` halving, and `-32000` archive-node demotion (`no_archive_urls`).
- Added `_split_logs_by_block_groups` in `src/proxy_diff.py` to commit cursor checkpoints every ~200 logs on burst windows and check `time.monotonic() >= deadline` inside both classification batch loops and event processing loops, setting `chain_failed_err` cleanly on budget exit.

### Item 5 — Independent 4-Chain Live Backtest (`scripts/backtest.py`, `tests/gt_oracle.py`)

#### Optimism Live Replay with Deadline Checkpointing (`2026-12-06T14:37+05:30`)
Command:
`PYTHONUNBUFFERED=1 PYTHONPATH=. .venv/bin/python scripts/backtest.py --chains 10`
```text
chain      | GT_logs | GT_real | GT_deploy | detected | outbox | TP | FP | FN | recall  | prec   | leaks | status
--------------------------------------------------------------------------------------------------------------------
[backtest] replaying Optimism step 1 cursor=160302465 head=160316895...
[backtest] replaying Optimism step 2 cursor=160316865 head=160331295...
[backtest] replaying Optimism step 3 cursor=160331265 head=160345695...
[backtest] replaying Optimism step 4 cursor=160345665 head=160360095...
[backtest] Optimism checkpointed at block 160357112; resuming...
[backtest] replaying Optimism step 5 cursor=160357112 head=160371542...
[backtest] Optimism checkpointed at block 160358910; resuming...
[backtest] replaying Optimism step 6 cursor=160358910 head=160373340...
[backtest] Optimism checkpointed at block 160360852; resuming...
[backtest] replaying Optimism step 7 cursor=160360852 head=160375282...
[backtest] replaying Optimism step 8 cursor=160375252 head=160389682...
[backtest] replaying Optimism step 9 cursor=160389652 head=160404082...
[backtest] replaying Optimism step 10 cursor=160404052 head=160418482...
[backtest] replaying Optimism step 11 cursor=160418452 head=160432882...
[backtest] replaying Optimism step 12 cursor=160432852 head=160446496...
Optimism   |   45969 |      15 |     45945 |       15 |      0 | 15 |  0 |  0 | 100.00% | 100.00% |     0 | PASS
```

#### Ethereum, Base, and Arbitrum Live Replay (`2026-12-06T15:02+05:30`)
Command:
`PYTHONUNBUFFERED=1 PYTHONPATH=. .venv/bin/python scripts/backtest.py --chains 1,8453,42161`
```text
chain      | GT_logs | GT_real | GT_deploy | detected | outbox | TP | FP | FN | recall  | prec   | leaks | status
--------------------------------------------------------------------------------------------------------------------
[backtest] replaying Ethereum step 1 cursor=26554470 head=26555676...
[backtest] replaying Ethereum step 2 cursor=26555670 head=26556277...
Ethereum   |     450 |      69 |       354 |       45 |      1 | 69 |  1 |  0 | 100.00% | 98.57% |     0 | PASS
[backtest] replaying Base step 1 cursor=66040049 head=66047279...
[backtest] replaying Base step 2 cursor=66047249 head=66054479...
[backtest] replaying Base step 3 cursor=66054449 head=66061679...
[backtest] replaying Base step 4 cursor=66061649 head=66068879...
[backtest] replaying Base step 5 cursor=66068849 head=66076079...
[backtest] replaying Base step 6 cursor=66076049 head=66083279...
[backtest] replaying Base step 7 cursor=66083249 head=66083280...
Base       |     702 |      10 |       680 |       10 |      0 | 10 |  0 |  0 | 100.00% | 100.00% |     0 | PASS
[backtest] replaying Arbitrum step 1 cursor=529749151 head=529806871...
[backtest] replaying Arbitrum step 2 cursor=529806751 head=529864471...
[backtest] replaying Arbitrum step 3 cursor=529864351 head=529922071...
[backtest] replaying Arbitrum step 4 cursor=529921951 head=529979671...
[backtest] replaying Arbitrum step 5 cursor=529979551 head=530037271...
[backtest] replaying Arbitrum step 6 cursor=530037151 head=530094871...
[backtest] replaying Arbitrum step 7 cursor=530094751 head=530094872...
Arbitrum   |    2288 |      21 |      2266 |       21 |      0 | 21 |  0 |  0 | 100.00% | 100.00% |     0 | PASS
```

#### Fresh 6-Hour Validation Window (`2026-12-06T15:54+05:30`, blocks `26568514..26570314`)
Command:
`PYTHONUNBUFFERED=1 PYTHONPATH=. .venv/bin/python scripts/backtest.py --chains 1 --hours 6 --window-file /tmp/fresh_eth_win.json --refresh`
```text
[backtest] Ethereum (+6h): 413 new GT logs, classifying...
[gt_oracle] progress 30/413 (batch=30)...
[gt_oracle] progress 10/413 (batch=10)...
[gt_oracle] progress 260/413 (batch=10)...
[gt_oracle] progress 413/413 (batch=10)...
[gt_oracle] progress 30/68 (batch=30)...
[gt_oracle] progress 10/68 (batch=10)...
[gt_oracle] progress 68/68 (batch=10)...
[backtest] Ethereum (6h total): real_upgrades=34/10
chain      | GT_logs | GT_real | GT_deploy | detected | outbox | TP | FP | FN | recall  | prec   | leaks | status
--------------------------------------------------------------------------------------------------------------------
[backtest] replaying Ethereum step 1 cursor=26568513 head=26569719...
[backtest] replaying Ethereum step 2 cursor=26569713 head=26570320...
Ethereum   |     413 |      34 |       379 |       34 |      0 | 34 |  0 |  0 | 100.00% | 100.00% |     0 | PASS
```
*(Fresh 6h check ran on Ethereum where 34 real upgrades occurred inside 6h; an initial 4-chain `--hours 6 --refresh` expansion was stopped after Optimism reached +62h searching for >=10 non-deploy upgrades, since Optimism/Base/Arbitrum had already passed on the 4-chain replay above.)*

### Items 6 & 7 — Unit Tests, Timelock Decoding, USD Value Filter, and Secret Check (`2026-12-06T15:49+05:30`)
Commands:
- `PYTHONPATH=. .venv/bin/pytest -q`
- `PYTHONPATH=. .venv/bin/python scripts/verify_items.py`
- `bash scripts/check_no_secrets.sh`
```text
.......................                                                  [100%]
23 passed in 0.59s
=== Optimism Timelock block 160337420 (CallScheduled=1, upgrades=1) ===
  timelock=0xfb2fe38eda4bfdb262e6913c2e466e139ec47536 proxy=0xa31f1e608c93682b1560d116622890194d812dd9 new_impl=0xd37ba37073246f73bfe4972f8ea13769565fef98 selector=0x4f1ef286 delay=0s

=== USD Filter (MIN_TARGET_USD=$500,000) ===
  PASS example (Across SpokePool): usd=$599,349.03 source=holdings holdings=[('USDC', 436261.31), ('USDT', 111967.93), ('WETH', 47087.3)] -> passes=True
  DROP example (0xf30961bd...): usd=$0.00 source=UNPRICED -> passes=False
OK: no tracked secrets or .env found.
```
