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

---

## Fast path proof (`2026-12-08T11:39:54Z`)

Detection only. These commands read public BSC data and local fixtures. No transactions were sent. Hits below are review hints.

Latency reading used here: `head_lag_ms` is local receipt time minus the block timestamp. `deployment_lag_ms`, `bytecode_lag_ms`, and `source_lag_ms` are measured from the start of processing that block, after it is already in hand. `block_age_sec` on a 2024 block is the age of that block at replay time.

### Secret scan, Python, Rust, Go

`bash scripts/check_no_secrets.sh`

```text
OK: no tracked secrets or .env found.
```

`PYTHONPATH=. .venv/bin/python -m pytest -q`

```text
..................................                                       [100%]
34 passed in 0.49s
```

`cd filters && cargo test --offline`

```text
running 8 tests
test tests::bytecode_access_is_unknown ... ok
test tests::checked_transfer_is_quiet ... ok
test tests::cadc_rename_stays_quiet ... ok
test tests::guarded_set_owner_notes_access_present ... ok
test tests::delegatecall_to_caller_set_storage ... ok
test tests::uniswap_v2_factory_guard_is_quiet ... ok
test tests::unguarded_initialize_is_flagged ... ok
test tests::new_withdraw_without_access_check ... ok

test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```

`cd watcher && go test ./...` after adding the report `block` field:

```text
ok  	github.com/Tejanadh/defi-recon-radar/watcher	0.026s
```

### Known-safe set

`../filters/target/release/radar-filters < watcher/testdata/uniswap_v2_initialize.json`

```text
{"hits":[],"suppress_upgrade":false,"review_hint":true}
```

`./radar-watch replay --fixture testdata/cadc_rename.json --filters ../filters/target/release/radar-filters`

```text
{
  "block": 12,
  "alerts": null,
  "suppressed": [
    {
      "kind": "beacon_upgrade",
      "chain": "bsc",
      "block": 12,
      "tx_hash": "0xcc",
      "what_changed": "beacon_upgrade 0x3333333333333333333333333333333333333333 -\u003e 0x4444444444444444444444444444444444444444",
      "patterns": [],
      "addresses": [
        "0x5555555555555555555555555555555555555555"
      ],
      "old_impl": "0x3333333333333333333333333333333333333333",
      "new_impl": "0x4444444444444444444444444444444444444444",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "not flagged",
      "suppressed": true,
      "suppress_reason": "rename or deprecation; flagged function already existed",
      "deployment_lag_ms": 0,
      "bytecode_lag_ms": 0,
      "source_lag_ms": 0
    }
  ],
  "traced": true,
  "code_reads": 2,
  "head_lag_ms": 0,
  "block_age_sec": 67629974,
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
```

Factory-guarded `initialize` produced no hits. The CADC beacon rename produced no alert. `block_age_sec` on this fixture is the age of its timestamp, and the processing lags are 0.

### Synthetic withdraw shape

`./radar-watch replay --fixture testdata/withdraw_upgrade.json --filters ../filters/target/release/radar-filters`

```text
{
  "block": 43123456,
  "alerts": [
    {
      "kind": "implementation_upgrade",
      "chain": "bsc",
      "block": 43123456,
      "tx_hash": "0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c",
      "what_changed": "implementation_upgrade 0x6666666666666666666666666666666666666666 -\u003e 0x7777777777777777777777777777777777777777",
      "patterns": [
        {
          "pattern": "implementation_change",
          "detail": "ERC-1967 implementation or beacon 0x6666…6666 -\u003e 0x7777…7777",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "",
          "function": ""
        },
        {
          "pattern": "new_authorization",
          "detail": "new selector 0xf3fef3a3 withdraw(); visible access check is absent",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "absent",
          "function": "withdraw"
        },
        {
          "pattern": "missing_access_control",
          "detail": "deposit() writes owner, admin, implementation, or balances with no caller check",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "absent",
          "function": "deposit"
        },
        {
          "pattern": "missing_access_control",
          "detail": "withdraw() writes owner, admin, implementation, or balances with no caller check",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "absent",
          "function": "withdraw"
        },
        {
          "pattern": "reentrancy_hint",
          "detail": "withdraw() makes an external call or token transfer before a related state write",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "",
          "function": "withdraw"
        },
        {
          "pattern": "unchecked_return",
          "detail": "withdraw() ignores the success of a low-level call, delegatecall, transfer, or transferFrom",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "",
          "function": "withdraw"
        }
      ],
      "addresses": [
        "0x8888888888888888888888888888888888888888"
      ],
      "old_impl": "0x6666666666666666666666666666666666666666",
      "new_impl": "0x7777777777777777777777777777777777777777",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "absent",
      "suppressed": false,
      "deployment_lag_ms": 0,
      "bytecode_lag_ms": 0,
      "source_lag_ms": 0
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 2,
  "head_lag_ms": 0,
  "block_age_sec": 67627715,
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
```

Block `43123456` is the fixture placeholder. The on-chain Radiant block is `43172925` below. `deposit()` is flagged because the fixture writes `balances` with no caller check. That is a review hint for this shape.

### Radiant upgrade replay (public read)

`./radar-watch replay --tx 0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c --filters ../filters/target/release/radar-filters`

```text
{
  "block": 43172925,
  "alerts": [
    {
      "kind": "implementation_upgrade",
      "chain": "bsc",
      "block": 43172925,
      "tx_hash": "0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c",
      "what_changed": "implementation_upgrade  -\u003e 0xf0c0a1a19886791c2dd6af71307496b1e16aa232",
      "patterns": [
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0xd50cf00b6e600dd036ba8ef475677d816d6c4281"
      ],
      "new_impl": "0xf0c0a1a19886791c2dd6af71307496b1e16aa232",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 356,
      "bytecode_lag_ms": 772,
      "source_lag_ms": 1406
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 1,
  "head_lag_ms": 0,
  "block_age_sec": 67631320,
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
```

The upgrade is flagged. Proxy `0xd50cf00b6e600dd036ba8ef475677d816d6c4281`. New implementation from the `Upgraded` topic: `0xf0c0a1a19886791c2dd6af71307496b1e16aa232`. Processing after the block was fetched: deployment 356 ms, bytecode 772 ms, source check 1406 ms. Those three are inside 30 seconds, 2 minutes, and 5 minutes. `block_age_sec` 67631320 is about 2.1 years and is the age of the October 2024 block. Sourcify did not show verified source, so the pattern is unverified bytecode with caller checks marked unknown.

The previous implementation slot was not filled. Direct `eth_getStorageAt` of the ERC-1967 implementation slot at block `43172924` returned:

```text
https://bsc-dataseed.binance.org {"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": "missing trie node"}}
https://bsc-rpc.publicnode.com HTTP Error 403: Forbidden
```

### Live BSC head

`./radar-watch once --seconds 40 --filters ../filters/target/release/radar-filters`

```text
{
  "block": 138140267,
  "alerts": null,
  "suppressed": null,
  "traced": false,
  "code_reads": 0,
  "head_lag_ms": 198,
  "block_age_sec": 0,
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
```

Block `138140267` was delivered with `head_lag_ms` 198, inside the 30 second head target. `code_reads` 0 and `traced` false: no receipt in that block passed the value filter, and no upgrade event was present, so this run did not time a bytecode alert or a verified-source alert on a fresh deployment. The empty-alert flags stay true because there was no alert to time. The timed bytecode and source-check numbers are the Radiant replay above.

A follow-up head read on `https://bsc-dataseed.binance.org` at local unix `1796729981` was block `138140269`, timestamp `1796729982`, `lag_ms` -616. The workstation clock was behind that later head. The watcher records a negative lag as 0. The `once` result above was a positive 198 ms, so it was not clamped.

### Reading

The output supports these three checks:

- The Radiant upgrade in block `43172925` is flagged, with the new implementation and an unverified-bytecode review hint.
- The Uniswap V2 factory-guarded initializer and the CADC rename stay quiet.
- The live head arrived in 198 ms. Once that class of block is in hand, the Radiant bytecode read finished in 772 ms and the source check in 1406 ms.

A fresh BSC deployment’s bytecode alert and verified-source alert were not timed in the live head, because block `138140267` had nothing that passed the filter.

---

## Fast path proof (`2026-12-08T12:09:04Z`)

The section above is not a pass. An empty block was marked inside the latency windows, and the 356 / 772 / 1406 ms figures are the Radiant replay after block `43172925` was already fetched. This section replaces that latency claim. Replay milliseconds below are not live latency.

### 1. Empty block is not a latency pass

`watcher/process.go` leaves `deployment_within_30s`, `bytecode_within_2m`, and `source_within_5m` unset when `alerts` is empty, and sets `latency` to `not measured`. `live_slo` is set only for a live head.

```text
cd /home/tejanadh/defi-recon-radar/watcher && go test -count=1 -v -run 'TestValueFilterSkipsCodeAndTrace|TestCADCRenameStaysQuiet'
=== RUN   TestValueFilterSkipsCodeAndTrace
--- PASS: TestValueFilterSkipsCodeAndTrace (0.00s)
=== RUN   TestCADCRenameStaysQuiet
--- PASS: TestCADCRenameStaysQuiet (0.00s)
PASS
ok  	github.com/Tejanadh/defi-recon-radar/watcher	0.007s
```

`TestValueFilterSkipsCodeAndTrace` fails if those three flags are non-nil, if `latency` is not `not measured`, or if `live_slo` is set on a non-live block. The live watcher printed the same latency string for a head with no alert:

```text
head block=138143224 lag_ms=0 alerts=0 latency=not measured
```

### 2. Live BSC alert, timed from head arrival

Command (already finished; not restarted):

```text
cd /home/tejanadh/defi-recon-radar/watcher && ./radar-watch once --until-alert --seconds 720 --filters ../filters/target/release/radar-filters
```

Exit 0 after 230.50s. It stopped on the first alert whose new implementation had verified source. The arrival stamp is when the callback starts handling that head, not when the block was produced. Adding `head_lag_ms` to the post-arrival clocks is the time from the block timestamp.

Bytecode-only sample, block `138143245`. Head lag was 2155 ms, and the bytecode read finished 1159 ms after arrival. Verified-source latency was not measured (`source_within_5m` null). `new_impl` here is the beacon from `BeaconUpgraded`, and the old implementation was not recovered (`code_reads` 1):

```text
{
  "block": 138143245,
  "alerts": [
    {
      "kind": "beacon_upgrade",
      "chain": "bsc",
      "block": 138143245,
      "tx_hash": "0xed26a5aad6663e043262d8f549f3590b2afb2f2f0ad65f69aa0ae12dd46b0ddf",
      "what_changed": "beacon_upgrade  -> 0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5",
      "patterns": [
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0x615685d83596b8405c8639defee3b005c87b7b89"
      ],
      "new_impl": "0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 707,
      "bytecode_lag_ms": 1159,
      "source_lag_ms": 0
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 1,
  "head_lag_ms": 2155,
  "block_age_sec": 2,
  "latency": "bytecode measured; verified-source latency not measured",
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": null,
  "live_slo": true
}
```

Verified-source alert. Block `138143631`, proxy `0xde118cd19bb7eb6fa4f020afae64cf76728bc97f`, new implementation `0x8abb13360b87be5eeb1b98647a016add927a136c`, `code_reads` 1. From head arrival: 694 ms to notice it, 1101 ms to bytecode, 1738 ms to the verified-source pattern. `head_lag_ms` is 43031 and `block_age_sec` is 43, so the head was already late when handling started. From the block timestamp that is about 43.7 seconds to notice it, about 44 seconds to bytecode, and about 45 seconds to the verified-source pattern. Noticing it misses the 30 second target. Bytecode and verified source still land inside 2 minutes and 5 minutes. `live_slo` false is the right signal. The watcher had fallen behind while handling earlier beacon upgrades.

```text
{
  "block": 138143631,
  "alerts": [
    {
      "kind": "implementation_upgrade",
      "chain": "bsc",
      "block": 138143631,
      "tx_hash": "0x8cbeb16b9b13d47e96824f6988d23feb68aaf8c8f137cd37e239e2c478f8b4c8",
      "what_changed": "implementation_upgrade  -> 0x8abb13360b87be5eeb1b98647a016add927a136c",
      "patterns": [
        {
          "pattern": "new_authorization",
          "detail": "new selector 0x3659cfe6 upgradeTo(); visible access check is absent",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "absent",
          "function": "upgradeTo"
        },
        {
          "pattern": "new_authorization",
          "detail": "new selector 0x4f1ef286 upgradeToAndCall(); visible access check is absent",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "absent",
          "function": "upgradeToAndCall"
        },
        {
          "pattern": "new_authorization",
          "detail": "new selector 0x4d44560d withdrawDepositTo(); visible access check is present",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "present",
          "function": "withdrawDepositTo"
        }
      ],
      "addresses": [
        "0xde118cd19bb7eb6fa4f020afae64cf76728bc97f"
      ],
      "new_impl": "0x8abb13360b87be5eeb1b98647a016add927a136c",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "absent",
      "suppressed": false,
      "deployment_lag_ms": 694,
      "bytecode_lag_ms": 1101,
      "source_lag_ms": 1738,
      "source_measured": true
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 1,
  "head_lag_ms": 43031,
  "block_age_sec": 43,
  "latency": "measured",
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": false
}
```

The old implementation is absent on this alert. Public BSC state did not return it, so this is not an old-versus-new selector diff. The filter text says `upgradeTo`, `upgradeToAndCall`, and `withdrawDepositTo` are new selectors. That is not proven. Those names were read off the new implementation only.

The release filter now refuses that wording unless old source or old bytecode supplies a baseline. `cargo test --offline` in `filters/`: 11 passed. `verified_upgrade_without_old_code_does_not_call_selectors_new` covers the empty-baseline case. `verified_name_is_new_only_when_old_bytecode_lacks_it` still flags a name whose selector is absent from old bytecode. The JSON above is the earlier run, before that change.

### 3. Radiant replay, archive slot recovered

This is a replay. `deployment_lag_ms` 0 and `bytecode_lag_ms` 647 start after block `43172925` was fetched. They are not live latency. `block_age_sec` 67633004 is the age of the October 2024 block. `source_within_5m` is null because the new implementation is not verified.

```text
cd /home/tejanadh/defi-recon-radar/watcher && go build -o radar-watch . && ./radar-watch replay --tx 0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c --http https://bnb.api.onfinality.io/public,https://bsc-dataseed.binance.org --filters ../filters/target/release/radar-filters
```

Exit 0. `eth_getStorageAt` of the ERC-1967 implementation slot at block `43172924` on `https://bnb.api.onfinality.io/public` returned the old implementation `0x210097f2737f6cb1baae49182ebc47e0b8a3fc70`. `code_reads` is 2. The bytecode selector diff ran and reported 5 new selectors. Names were not recovered.

Filters that fired:

- `implementation_change` (ERC-1967 implementation changed; `forces_alert` false)
- `missing_access_control` as unknown, because the new bytecode is unverified (`forces_alert` false)
- `new_selector_bytecode`: 5 new selectors (`forces_alert` true)

Filters that did not fire, because there is no verified source to scan: `new_authorization`, `initializer_gap`, `delegatecall_target`, `reentrancy_hint`, `unchecked_return`.

```text
{
  "block": 43172925,
  "alerts": [
    {
      "kind": "implementation_upgrade",
      "chain": "bsc",
      "block": 43172925,
      "tx_hash": "0xd97b93f633aee356d992b49193e60a571b8c466bf46aaf072368f975dc11841c",
      "what_changed": "implementation_upgrade 0x210097f2737f6cb1baae49182ebc47e0b8a3fc70 -> 0xf0c0a1a19886791c2dd6af71307496b1e16aa232",
      "patterns": [
        {
          "pattern": "implementation_change",
          "detail": "ERC-1967 implementation or beacon 0x2100…fc70 -> 0xf0c0…a232",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "",
          "function": ""
        },
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        },
        {
          "pattern": "new_selector_bytecode",
          "detail": "5 new selector(s) in unverified bytecode; names unknown until source is verified",
          "review_hint": true,
          "forces_alert": true,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0xd50cf00b6e600dd036ba8ef475677d816d6c4281"
      ],
      "old_impl": "0x210097f2737f6cb1baae49182ebc47e0b8a3fc70",
      "new_impl": "0xf0c0a1a19886791c2dd6af71307496b1e16aa232",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 0,
      "bytecode_lag_ms": 647,
      "source_lag_ms": 0
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 2,
  "head_lag_ms": 0,
  "block_age_sec": 67633004,
  "latency": "bytecode measured; verified-source latency not measured",
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": null,
  "live_slo": null
}
```

### 4. Real CADC upgrade stayed quiet

Chain data, not the block-12 fixture. Ethereum block `26580361`, tx `0x8d7a8f7728f865c158861c73458a6e3d353ac3388f76e306ad976ef0efa57178`, proxy `0xcadc0acd4b445166f12d2c07eac6e2544fbe2eef`. The log is `Upgraded` (non-indexed), so the watcher records `implementation_upgrade`. It is not a `BeaconUpgraded` event. The EIP-1967 implementation slot is empty on this proxy; the old implementation `0x0c9b0169a23087a5edb566d4b1ea39b6b276332a` came from `implementation()` at block `26580360`. New implementation `0x1e3d248ddef38daa90d93a398084b2cb1c983ae8`.

```text
cd /home/tejanadh/defi-recon-radar/watcher && ./radar-watch replay --tx 0x8d7a8f7728f865c158861c73458a6e3d353ac3388f76e306ad976ef0efa57178 --chain-id 1 --chain ethereum --http https://eth.drpc.org,https://rpc.mevblocker.io --filters ../filters/target/release/radar-filters
```

Exit 0. `alerts` is null. `latency` is `not measured` and the three latency flags are null, because a suppressed upgrade is not an alert. `cancelAuthorization` was not reported. The 1139 ms and 1408 ms figures are replay processing after the block was fetched.

```text
{
  "block": 26580361,
  "alerts": null,
  "suppressed": [
    {
      "kind": "implementation_upgrade",
      "chain": "ethereum",
      "block": 26580361,
      "tx_hash": "0x8d7a8f7728f865c158861c73458a6e3d353ac3388f76e306ad976ef0efa57178",
      "what_changed": "implementation_upgrade 0x0c9b0169a23087a5edb566d4b1ea39b6b276332a -> 0x1e3d248ddef38daa90d93a398084b2cb1c983ae8",
      "patterns": [],
      "addresses": [
        "0xcadc0acd4b445166f12d2c07eac6e2544fbe2eef"
      ],
      "old_impl": "0x0c9b0169a23087a5edb566d4b1ea39b6b276332a",
      "new_impl": "0x1e3d248ddef38daa90d93a398084b2cb1c983ae8",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "not flagged",
      "suppressed": true,
      "suppress_reason": "rename or deprecation; flagged function already existed",
      "deployment_lag_ms": 0,
      "bytecode_lag_ms": 1139,
      "source_lag_ms": 1408,
      "source_measured": true
    }
  ],
  "traced": true,
  "code_reads": 2,
  "head_lag_ms": 0,
  "block_age_sec": 60853,
  "latency": "not measured",
  "deployment_within_30s": null,
  "bytecode_within_2m": null,
  "source_within_5m": null,
  "live_slo": null
}
```

`watcher/testdata/cadc_rename.json` is a unit-test fixture only: block 12, proxy `0x5555…5555`, bytecode `0x6000`. `TestCADCRenameStaysQuiet` covers that fixture. It is not the chain replay above.

### 5. Base catch-up does not fail the run

Unit test with a fake head. Base cursor starts at `67083359`, two million blocks behind. The test expects Base `ok` true, the error text to contain `remaining gap`, the cursor to advance without jumping to the head, and Ethereum log fetches to still run. Optimism and Arbitrum are not in this fixture; they share the same chain loop, which no longer aborts the run on that note.

```text
cd /home/tejanadh/defi-recon-radar && .venv/bin/python -m pytest tests/test_cursor.py::test_oversized_base_gap_scans_a_chunk_and_other_chains_continue -v --tb=short
============================= test session starts ==============================
platform linux -- Python 3.14.4, pytest-9.2.0, pluggy-1.7.0 -- /home/tejanadh/defi-recon-radar/.venv/bin/python
cachedir: .pytest_cache
rootdir: /home/tejanadh/defi-recon-radar
collecting ... collected 1 item

tests/test_cursor.py::test_oversized_base_gap_scans_a_chunk_and_other_chains_continue PASSED [100%]

============================== 1 passed in 0.07s ===============================
```

### Reading

Not a full pass. Processing after the watcher picked up BSC block `138143631` was fast, and the head was already 43 seconds late. From the block timestamp, noticing the upgrade took about 43.7 seconds, which misses the 30 second target. Bytecode and the verified-source pattern were about 44 and 45 seconds, inside 2 minutes and 5 minutes. `live_slo` false is the right signal. Block `138143245` was closer (head lag 2155 ms, bytecode 1159 ms after arrival) and did not measure verified-source latency.

The `138143631` alert has no old implementation. Calling `upgradeTo`, `upgradeToAndCall`, and `withdrawDepositTo` new selectors is not proven.

What the commands did show:

- Empty heads say `latency=not measured` and leave the three flags unset.
- Radiant recovered old implementation `0x210097f2737f6cb1baae49182ebc47e0b8a3fc70` and diffed 5 new bytecode selectors. The source filters did not run. The 647 ms figure is replay time.
- The real CADC upgrade on Ethereum block `26580361`, proxy `0xcadc0acd4b445166f12d2c07eac6e2544fbe2eef`, stayed quiet. The event is `Upgraded`, not `BeaconUpgraded`.
- Base catch-up scans one chunk and leaves the other chains running, in the local code and in `test_oversized_base_gap_scans_a_chunk_and_other_chains_continue`.

Nothing was committed, so the scheduled GitHub runs are still on the old code. No transaction was sent.

---

## Fast path proof (`2026-12-08`, queue and notice clock)

Not a full pass. The socket read no longer waits on block fetches, but the processing queue still fell behind. Noticing the verified-source upgrade was about 41.8 seconds after the block timestamp.

The saved JSON for block `138143631` is unchanged.

### Selector baseline

`new_auth_selectors` still returns nothing when both the old source selectors and the old bytecode selectors are empty.

```text
cd /home/tejanadh/defi-recon-radar/filters && cargo test --offline --quiet
running 11 tests
...........
test result: ok. 11 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```

### Notice clock and queue

`deployment_within_30s` is false when head lag plus the post-arrival notice time is over 30 seconds. `head_lag_ms` stays its own field. Heads are stamped when the websocket message is read and queued. A growing queue logs `head queue len` and the oldest queued block. A stop that leaves heads queued logs `head queue stop` instead of dropping them silently.

```text
cd /home/tejanadh/defi-recon-radar/watcher && go test -count=1 ./...
ok  	github.com/Tejanadh/defi-recon-radar/watcher	0.008s
```

### Live run

```text
cd /home/tejanadh/defi-recon-radar/watcher && ./radar-watch once --until-alert --seconds 900 --filters ../filters/target/release/radar-filters
```

Exit 0. The read loop kept up: `head_lag_ms` on the alerts below is 0. The processing queue did not. It grew from 2 to 97. `deployment_lag_ms` includes that wait, because the arrival stamp is the socket read and the notice stamp is after the queued block is handled.

An early beacon upgrade was still inside 30 seconds. Block `138145752`, proxy `0x37cadd22e1df2fc09d87adcb253386b88c07ad94`, beacon `0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5`, `code_reads` 1. Notice 1057 ms, bytecode 1516 ms. Verified source was not measured.

```text
head queue len=2 oldest=138145736
"block": 138145752
"deployment_lag_ms": 1057
"bytecode_lag_ms": 1516
"head_lag_ms": 0
"deployment_within_30s": true
"source_within_5m": null
```

The run then queued faster than it processed. A later unverified beacon, block `138146426`, was noticed in 39607 ms, and `deployment_within_30s` is false.

The verified-source alert is block `138146432`, tx `0xaff99197c5f0147855735a86096f4d4404b38c94f52537bd2ed901bbcb048245`. One beacon, `0xe3330adba5c61a3d7cd638756957d9cf27a6d3c3`, proxy `0x417f4b7e4e189cbfea9033a9bbd0334a52cc5f72`, had verified source and no pattern hits (`patterns` is empty). `code_reads` is 2. Head lag 0. Notice time 41778 ms. Bytecode 42263 ms. Verified-source fetch 42725 ms. From the block timestamp that is about 41.8 seconds to notice it, about 42.3 seconds to bytecode, and about 42.7 seconds to the source fetch. Noticing it misses 30 seconds. Bytecode and the source fetch are inside 2 minutes and 5 minutes. `deployment_within_30s` is false. There is no review-hint pattern on that verified source. The same block also has an unverified beacon alert for `0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5`.

```text
{
  "block": 138146432,
  "alerts": [
    {
      "kind": "beacon_upgrade",
      "chain": "bsc",
      "block": 138146432,
      "tx_hash": "0xaff99197c5f0147855735a86096f4d4404b38c94f52537bd2ed901bbcb048245",
      "what_changed": "beacon_upgrade  -> 0xe3330adba5c61a3d7cd638756957d9cf27a6d3c3",
      "patterns": [],
      "addresses": [
        "0x417f4b7e4e189cbfea9033a9bbd0334a52cc5f72"
      ],
      "new_impl": "0xe3330adba5c61a3d7cd638756957d9cf27a6d3c3",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "not flagged",
      "suppressed": false,
      "deployment_lag_ms": 41778,
      "bytecode_lag_ms": 42263,
      "source_lag_ms": 42725,
      "source_measured": true
    },
    {
      "kind": "beacon_upgrade",
      "chain": "bsc",
      "block": 138146432,
      "tx_hash": "0xaff99197c5f0147855735a86096f4d4404b38c94f52537bd2ed901bbcb048245",
      "what_changed": "beacon_upgrade  -> 0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5",
      "patterns": [
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0xb620f6c36657370e10f5b3cddec189b73fe4e889"
      ],
      "new_impl": "0xa3c8edc3dae4aa4c43954b2c9f3d46195567fcf5",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 41778,
      "bytecode_lag_ms": 43335,
      "source_lag_ms": 0
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 2,
  "head_lag_ms": 0,
  "block_age_sec": 0,
  "latency": "measured",
  "deployment_within_30s": false,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
head queue stop len=97 oldest=138146433
```

### Reading

The 30 second target was missed. The head message itself was not 43 seconds late this time (`head_lag_ms` 0). The watcher fell behind in the processing queue, which reached 97 blocks, and noticing block `138146432` took 41778 ms. Bytecode and the verified-source fetch were inside 2 minutes and 5 minutes. The verified source produced no pattern hits. Nothing was committed, so the scheduled GitHub runs are still on the old code. No transaction was sent.

---

## Fast path proof (`2026-12-08`, parallel heads)

The saved JSON for blocks `138143631` and `138146432` is unchanged.

Four workers process queued heads. Each head keeps the arrival stamp from its websocket read. Contract-creation value comes from `eth_getBlockByNumber` with full transactions, not from one `eth_getTransactionByHash` per create. `bytecode_within_2m` and `source_within_5m` add `head_lag_ms` to the post-arrival times. `live_slo` is false when noticing the deployment or upgrade is over 30 seconds from the block timestamp.

`new_auth_selectors` still returns nothing when both old baselines are empty.

```text
cd /home/tejanadh/defi-recon-radar/filters && cargo test --offline --quiet
running 11 tests
...........
test result: ok. 11 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s

cd /home/tejanadh/defi-recon-radar/watcher && go test -count=1 ./...
ok  	github.com/Tejanadh/defi-recon-radar/watcher	0.014s
```

### Live run

```text
cd /home/tejanadh/defi-recon-radar/watcher && ./radar-watch once --until-alert --seconds 900 --filters ../filters/target/release/radar-filters
```

Exit 0. Largest queue length was 8 (`head queue len=8 oldest=138148218`). It did not keep growing. The stop after the alert logged the one head still queued: `head queue stop len=1 oldest=138148946`.

Block `138148929`, tx `0xa97e412592e02794abfdea65e4685332b35bd6e12512e101bebd9afc90653d0c`, address `0x8677495b56e9fbabeb9dd2cd5eda63de61145b3c`, `code_reads` 3. `head_lag_ms` is 0. From the block timestamp: notice 4184 ms, bytecode on the verified implementation 6028 ms, verified-source fetch 6585 ms. Those are inside 30 seconds, 2 minutes, and 5 minutes. `deployment_within_30s`, `bytecode_within_2m`, `source_within_5m`, and `live_slo` are true. The verified implementation `0xf3a1e2546a12ff01d0386161d43f1441553d0c7d` has an empty pattern list. No selector is called new. The same transaction also deployed the proxy and changed its admin.

```text
{
  "block": 138148929,
  "alerts": [
    {
      "kind": "deployment",
      "chain": "bsc",
      "block": 138148929,
      "tx_hash": "0xa97e412592e02794abfdea65e4685332b35bd6e12512e101bebd9afc90653d0c",
      "what_changed": "new contract deployment",
      "patterns": [
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0x8677495b56e9fbabeb9dd2cd5eda63de61145b3c"
      ],
      "value_note": "proxy+admin",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 4184,
      "bytecode_lag_ms": 4478,
      "source_lag_ms": 0
    },
    {
      "kind": "implementation_upgrade",
      "chain": "bsc",
      "block": 138148929,
      "tx_hash": "0xa97e412592e02794abfdea65e4685332b35bd6e12512e101bebd9afc90653d0c",
      "what_changed": "implementation_upgrade  -> 0xf3a1e2546a12ff01d0386161d43f1441553d0c7d",
      "patterns": [],
      "addresses": [
        "0x8677495b56e9fbabeb9dd2cd5eda63de61145b3c"
      ],
      "new_impl": "0xf3a1e2546a12ff01d0386161d43f1441553d0c7d",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "not flagged",
      "suppressed": false,
      "deployment_lag_ms": 4184,
      "bytecode_lag_ms": 6028,
      "source_lag_ms": 6585,
      "source_measured": true
    },
    {
      "kind": "proxy_admin_change",
      "chain": "bsc",
      "block": 138148929,
      "tx_hash": "0xa97e412592e02794abfdea65e4685332b35bd6e12512e101bebd9afc90653d0c",
      "what_changed": "proxy_admin_change  -> 0xcedb755576a0f36b4f87a68393e1a5bc0ba02db1",
      "patterns": [
        {
          "pattern": "missing_access_control",
          "detail": "unverified bytecode; caller checks cannot be read",
          "review_hint": true,
          "forces_alert": false,
          "access_check": "unknown",
          "function": ""
        }
      ],
      "addresses": [
        "0x8677495b56e9fbabeb9dd2cd5eda63de61145b3c"
      ],
      "new_impl": "0xcedb755576a0f36b4f87a68393e1a5bc0ba02db1",
      "value_note": "proxy",
      "review_hint": true,
      "access_check": "unknown",
      "suppressed": false,
      "deployment_lag_ms": 4184,
      "bytecode_lag_ms": 7064,
      "source_lag_ms": 0
    }
  ],
  "suppressed": null,
  "traced": true,
  "code_reads": 3,
  "head_lag_ms": 0,
  "block_age_sec": 0,
  "latency": "measured",
  "deployment_within_30s": true,
  "bytecode_within_2m": true,
  "source_within_5m": true,
  "live_slo": true
}
head queue len=8 oldest=138148218
head queue stop len=1 oldest=138148946
```

### Reading

Noticing block `138148929` took 4184 ms from the block timestamp. Bytecode on the verified implementation took 6028 ms. The verified-source fetch took 6585 ms. The largest queue length was 8, and it did not keep growing. `head_lag_ms` was 0. The verified implementation's pattern list is empty, so this is not a new-selector finding. No transaction was sent.
