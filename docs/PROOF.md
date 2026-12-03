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
