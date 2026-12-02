"""Configuration constants and environment bindings for DeFi Recon Radar."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATE_FILE = BASE_DIR / "data" / "seen_state.json"


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env if present without overriding existing env vars."""
    if not env_path.exists():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


_load_dotenv(BASE_DIR / ".env")

# Telegram, AI & Explorer credentials (injected via GitHub Actions Secrets or local .env)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
ETHERSCAN_API_KEY = os.getenv("ETHERSCAN_API_KEY", "").strip()

# Free API Endpoints
DEFILLAMA_PROTOCOLS_URL = "https://api.llama.fi/protocols"
DEFILLAMA_HACKS_URL = "https://api.llama.fi/hacks"
SOURCIFY_FILES_URL = "https://sourcify.dev/server/files/any/{chain_id}/{address}"
SOURCIFY_HEALTH_URL = "https://sourcify.dev/server/health"
ETHERSCAN_V2_URL = "https://api.etherscan.io/v2/api"

HTTP_TIMEOUT = 20
HTTP_HEADERS = {"User-Agent": "defi-recon-radar/1.1 (+responsible-disclosure)"}

# Radar Discovery Thresholds (Private Responsible Disclosure Focus)
TARGET_CHAINS = {
    "base",
    "arbitrum",
    "ethereum",
    "solana",
    "optimism",
    "bsc",
    "binance",  # DeFiLlama legacy alias for BSC
}

FRESH_MAX_AGE_HOURS = 72
FRESH_MIN_TVL_USD = 200_000
FRESH_MAX_TVL_USD = 30_000_000

SURGE_MIN_TVL_USD = 300_000
SURGE_MAX_TVL_USD = 40_000_000
SURGE_PCT_THRESHOLD = 0.35  # >= 35% jump since previous snapshot
SURGE_COOLDOWN_HOURS = 12
SNAPSHOT_MIN_TVL_USD = 50_000

# Fresh Verified Contract Filtering Thresholds
MIN_CUSTOM_LOC = 90
MIN_SIGNAL_SCORE_FRESH = 4
MAX_FRESH_VERIFIED_PER_CHAIN = 5

# Contagion Feed
HACKS_LOOKBACK_DAYS = 14

# EIP-1967 Proxy Upgrade Constants
UPGRADED_TOPIC0 = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
EIP1967_IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


@dataclass(frozen=True)
class ChainConfig:
    chain_id: int
    name: str
    rpc_url: str
    deth_url_template: str
    explorer_url_template: str
    blockscout_api_base: str
    fallback_lookback_blocks: int
    max_scan_blocks: int
    log_chunk_size: int


EVM_CHAINS: dict[int, ChainConfig] = {
    8453: ChainConfig(
        chain_id=8453,
        name="Base",
        rpc_url=os.getenv("BASE_RPC_URL", "https://base-rpc.publicnode.com"),
        deth_url_template="https://basescan.deth.net/address/{address}",
        explorer_url_template="https://basescan.org/address/{address}",
        blockscout_api_base="https://base.blockscout.com/api/v2",
        fallback_lookback_blocks=450,  # ~15 mins at 2s/block
        max_scan_blocks=1500,
        log_chunk_size=500,
    ),
    42161: ChainConfig(
        chain_id=42161,
        name="Arbitrum",
        rpc_url=os.getenv("ARB_RPC_URL", "https://arb1.arbitrum.io/rpc"),
        deth_url_template="https://arbiscan.deth.net/address/{address}",
        explorer_url_template="https://arbiscan.io/address/{address}",
        blockscout_api_base="https://arbitrum.blockscout.com/api/v2",
        fallback_lookback_blocks=2400,  # ~10 mins at 0.25s/block
        max_scan_blocks=4500,
        log_chunk_size=1500,
    ),
    1: ChainConfig(
        chain_id=1,
        name="Ethereum",
        rpc_url=os.getenv("ETH_RPC_URL", "https://ethereum-rpc.publicnode.com"),
        deth_url_template="https://etherscan.deth.net/address/{address}",
        explorer_url_template="https://etherscan.io/address/{address}",
        blockscout_api_base="https://eth.blockscout.com/api/v2",
        fallback_lookback_blocks=75,  # ~15 mins at 12s/block
        max_scan_blocks=250,
        log_chunk_size=100,
    ),
    10: ChainConfig(
        chain_id=10,
        name="Optimism",
        rpc_url=os.getenv("OP_RPC_URL", "https://optimism-rpc.publicnode.com"),
        deth_url_template="https://optimistic.etherscan.deth.net/address/{address}",
        explorer_url_template="https://optimistic.etherscan.io/address/{address}",
        blockscout_api_base="https://optimism.blockscout.com/api/v2",
        fallback_lookback_blocks=450,  # ~15 mins at 2s/block
        max_scan_blocks=1500,
        log_chunk_size=500,
    ),
}

# Mapping from DeFiLlama chain prefix/name to EVM chain_id for optional Sourcify/Etherscan checks
LLAMA_CHAIN_TO_ID: dict[str, int] = {
    "base": 8453,
    "arbitrum": 42161,
    "ethereum": 1,
    "optimism": 10,
    "bsc": 56,
    "binance": 56,
}

DETH_URL_TEMPLATES: dict[int, str] = {
    1: "https://etherscan.deth.net/address/{address}",
    10: "https://optimistic.etherscan.deth.net/address/{address}",
    56: "https://bscscan.deth.net/address/{address}",
    8453: "https://basescan.deth.net/address/{address}",
    42161: "https://arbiscan.deth.net/address/{address}",
}

CHAIN_NAMES_BY_ID: dict[int, str] = {
    1: "Ethereum",
    10: "Optimism",
    56: "BSC",
    8453: "Base",
    42161: "Arbitrum",
}

MAX_UPGRADES_PER_CHAIN_PER_RUN = 20
