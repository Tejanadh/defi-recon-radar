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

# Secrets (from GitHub Actions Secrets or local untracked .env)
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("CHAT_ID", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
ETHERSCAN_API_KEY = os.getenv("ETHERSCAN_API_KEY", "").strip()
SAFE_API_KEY = os.getenv("SAFE_API_KEY", "").strip()
ENVIO_API_TOKEN = os.getenv("ENVIO_API_TOKEN", "").strip()
HEALTHCHECK_URL = os.getenv("HEALTHCHECK_URL", "").strip()

# Free API Endpoints
DEFILLAMA_PROTOCOLS_URL = "https://api.llama.fi/protocols"
DEFILLAMA_PROTOCOL_URL = "https://api.llama.fi/protocol/{slug}"
DEFILLAMA_HACKS_URL = "https://api.llama.fi/hacks"
DEFILLAMA_COINS_URL = "https://coins.llama.fi/prices/current/{coins}"
SOURCIFY_V2_CONTRACT_URL = "https://sourcify.dev/server/v2/contract/{chain_id}/{address}"
SOURCIFY_V2_RECENT_URL = "https://sourcify.dev/server/v2/contracts/{chain_id}"
ETHERSCAN_V2_URL = "https://api.etherscan.io/v2/api"
FOURBYTE_LOOKUP_URL = "https://api.4byte.sourcify.dev/signature-database/v1/lookup"

HTTP_TIMEOUT = 15
HTTP_HEADERS = {"User-Agent": "defi-recon-radar/2.0 (+responsible-disclosure)"}

# Scoring & Value Thresholds
MIN_SIGNAL_SCORE = int(os.getenv("MIN_SIGNAL_SCORE", "4"))
MIN_TARGET_USD = float(os.getenv("MIN_TARGET_USD", "500000"))
UNPRICED_POLICY = os.getenv("UNPRICED_POLICY", "digest").strip().lower() or "digest"
MIN_CUSTOM_LOC = int(os.getenv("MIN_CUSTOM_LOC", "90"))
MAX_FRESH_VERIFIED_PER_CHAIN = 10

# DeFiLlama Discovery Thresholds
TARGET_CHAINS = {
    "base",
    "arbitrum",
    "ethereum",
    "solana",
    "optimism",
    "bsc",
    "binance",
}
FRESH_MAX_AGE_HOURS = 72
FRESH_MIN_TVL_USD = 200_000
FRESH_MAX_TVL_USD = 30_000_000
SURGE_MIN_TVL_USD = 300_000
SURGE_MAX_TVL_USD = 40_000_000
SURGE_1D_PCT = float(os.getenv("SURGE_1D_PCT", "35"))
SURGE_1H_PCT = float(os.getenv("SURGE_1H_PCT", "15"))
SURGE_COOLDOWN_HOURS = 12

# Contagion Feed
HACKS_LOOKBACK_DAYS = 14
CONTAGION_CHAINS: set[str] = {
    "solana",
    "ethereum",
    "base",
    "arbitrum",
    "optimism",
    "polygon",
    "bsc",
    "binance",
    "bnb chain",
    "avalanche",
    "blast",
    "linea",
    "scroll",
    "zksync",
    "mantle",
    "sonic",
    "berachain",
    "apechain",
}
CONTAGION_MIN_LOSS_USD = float(os.getenv("CONTAGION_MIN_LOSS_USD", "100000"))

# Cursor & Catch-up Policy
FIRST_RUN_LOOKBACK_HOURS = int(os.getenv("FIRST_RUN_LOOKBACK_HOURS", "1"))
MAX_CATCHUP_HOURS = int(os.getenv("MAX_CATCHUP_HOURS", "72"))
RUN_TIME_BUDGET_SEC = int(os.getenv("RUN_TIME_BUDGET_SEC", "660"))
MAX_OUTBOX_PER_RUN = int(os.getenv("MAX_OUTBOX_PER_RUN", "15"))

# EIP-1967, Beacon & Timelock Constants (verified by tests/test_constants.py)
UPGRADED_TOPIC0 = "0xbc7cd75a20ee27fd9adebab32041f755214dbc6bffa90cc0225b39da2e5c2d3b"
BEACON_UPGRADED_TOPIC0 = "0x1cf3b03a6cf19fa2baba4df148e9dcabedea7f8a5c07840e207e5c089be95d3e"
ADMIN_CHANGED_TOPIC0 = "0x7e644d79422f17c01e4894b5f4f588d331ebfa28653d42ae832dc59e38c9798f"

CALL_SCHEDULED_TOPIC0 = "0x4cf4410cc57040e44862ef0f45f3dd5a5e02db8eb8add648d4b0e236f1d07dca"
CALL_EXECUTED_TOPIC0 = "0xc2617efa69bab66782fa219543714338489c4e9e178271560a91b82c3f612b58"
CANCELLED_TOPIC0 = "0xbaa1eb22f2a492ba1a5fea61b8df4d27c6c8b5f3971e63bb58fa14ff72eedb70"
QUEUE_TX_TOPIC0 = "0x76e2796dc3a81d57b0e8504b647febcbeeb5f4af818e164f11eef8131a6a763f"

EIP1967_IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc"
EIP1967_ADMIN_SLOT = "0xb53127684a568b3173ae13b9f8a6016e243e63b6e8ee1178d6a717850b5d6103"
EIP1967_BEACON_SLOT = "0xa3f0ad74e5423aebfd80d3ef4346578335a9a72aeaee59ff6cb3582b35133d50"

BEACON_IMPL_SELECTOR = "0x5c60da1b"
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
MULTICALL3_ADDRESS = "0xcA11bde05977b3631167028862bE2a173976CA11"


@dataclass(frozen=True)
class ChainConfig:
    chain_id: int
    name: str
    llama_key: str
    rpc_urls: tuple[str, ...]
    rpc_chunks: tuple[int, ...]
    deth_url_template: str
    explorer_url_template: str
    blockscout_api_base: str
    confirmations: int
    block_time_sec: float


def _env_rpc_urls(chain_id: int, defaults: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(f"RPC_URLS_{chain_id}", "").strip()
    if raw:
        urls = tuple(u.strip() for u in raw.split(",") if u.strip())
        if urls:
            return urls
    return defaults


EVM_CHAINS: dict[int, ChainConfig] = {
    1: ChainConfig(
        chain_id=1,
        name="Ethereum",
        llama_key="ethereum",
        rpc_urls=_env_rpc_urls(
            1,
            (
                "https://mainnet.gateway.tenderly.co",
                "https://rpc.mevblocker.io",
                "https://rpc.flashbots.net",
            ),
        ),
        rpc_chunks=(2000, 500, 1000),
        deth_url_template="https://etherscan.deth.net/address/{address}",
        explorer_url_template="https://etherscan.io/address/{address}",
        blockscout_api_base="https://eth.blockscout.com/api/v2",
        confirmations=6,
        block_time_sec=12.0,
    ),
    10: ChainConfig(
        chain_id=10,
        name="Optimism",
        llama_key="optimism",
        rpc_urls=_env_rpc_urls(
            10,
            (
                "https://mainnet.optimism.io",
                "https://optimism.gateway.tenderly.co",
            ),
        ),
        rpc_chunks=(2000, 2000),
        deth_url_template="https://optimistic.etherscan.deth.net/address/{address}",
        explorer_url_template="https://optimistic.etherscan.io/address/{address}",
        blockscout_api_base="https://explorer.optimism.io/api/v2",
        confirmations=30,
        block_time_sec=2.0,
    ),
    8453: ChainConfig(
        chain_id=8453,
        name="Base",
        llama_key="base",
        rpc_urls=_env_rpc_urls(
            8453,
            (
                "https://base.gateway.tenderly.co",
                "https://base.drpc.org",
            ),
        ),
        rpc_chunks=(1000, 100),
        deth_url_template="https://basescan.deth.net/address/{address}",
        explorer_url_template="https://basescan.org/address/{address}",
        blockscout_api_base="",
        confirmations=30,
        block_time_sec=2.0,
    ),
    42161: ChainConfig(
        chain_id=42161,
        name="Arbitrum",
        llama_key="arbitrum",
        rpc_urls=_env_rpc_urls(
            42161,
            (
                "https://arb1.arbitrum.io/rpc",
                "https://arbitrum.gateway.tenderly.co",
            ),
        ),
        rpc_chunks=(2000, 2000),
        deth_url_template="https://arbiscan.deth.net/address/{address}",
        explorer_url_template="https://arbiscan.io/address/{address}",
        blockscout_api_base="",
        confirmations=120,
        block_time_sec=0.25,
    ),
}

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
