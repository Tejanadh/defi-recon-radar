# DeFi Recon Radar

Zero-cost, 24/7 serverless DeFi recon, EIP-1967 proxy upgrade diffing, post-hack contagion monitoring, and optional Gemini AI pre-audit Telegram engine built for **Private Responsible Disclosure & Founder Outreach**.

Runs every 15 minutes via GitHub Actions (`*/15 * * * *`) using 100% free public APIs.

## Architecture

- **`src/radar.py`**: Polls DeFiLlama `/protocols` for:
  - **Fresh Launches** (`listedAt` within 72h, `$200k <= TVL <= $30M`) on Base, Arbitrum, Ethereum, Solana, Optimism, and BSC.
  - **Rapid TVL Inflows** (`$300k–$40M` TVL jumping `>= 35%` since previous snapshot).
  - Extracts website, category, DeFiLlama link, and founder Twitter/X handle for direct outreach.
- **`src/proxy_diff.py`**: Polls public RPCs (Base, Arbitrum, Ethereum) for EIP-1967 `Upgraded(address)` logs (`topic0: 0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b`), fetches verified old vs. new Solidity files from Sourcify, and generates a `difflib.unified_diff`.
- **`src/hacks.py`**: Polls DeFiLlama `/hacks` for exploits in the last 14 days to track active attack vectors and feed contagion context into AI triage.
- **`src/ai_triage.py`**: Optional (`GEMINI_API_KEY`) 2-stage security pre-audit via Gemini REST API (`gemini-2.5-flash` by default, configurable via `GEMINI_MODEL`):
  1. Maps value entry/exit points and core invariants.
  2. Checks ERC-4626 inflation/rounding, oracle staleness/decimals, access control regressions, callback reentrancy, and 14-day hack contagion patterns, outputting concise hypotheses, a Foundry verification test idea, and a read-only `cast` command.
- **`src/telegram.py`**: Formats HTML Telegram alerts with `deth.net` instant VS Code source links, founder X handles, diff snippets, and AI pre-audit summaries.
- **`data/seen_state.json`**: Committed back by GitHub Actions after each run so zero duplicate alerts fire.

## Setup

1. Create a **private** GitHub repository and push this directory.
2. Add GitHub Actions Secrets (**Settings → Secrets and variables → Actions**):
   - `BOT_TOKEN` (required): Telegram bot token from `@BotFather`.
   - `CHAT_ID` (required): Your Telegram user/group/channel ID.
   - `GEMINI_API_KEY` (optional): Free key from Google AI Studio.
   - `GEMINI_MODEL` (optional): Defaults to `gemini-2.5-flash`.
3. Local connectivity test:
   ```bash
   pip install -r requirements.txt
   python3 -m src.main --test
   ```
