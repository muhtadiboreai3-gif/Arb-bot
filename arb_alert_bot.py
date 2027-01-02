#!/usr/bin/env python3
"""arb-alert v5: read-only CEX↔DEX arbitrage alerts.

Not universal coverage: CCXT capabilities vary by exchange; DexScreener indexes only
supported pairs/chains; CoinGecko only verifies listed contracts; Kyber quotes configured
EVM chains and Jupiter provides quote-only Solana routes. No trade, signing, or transfer methods are implemented.
Telegram alerts include the coin ticker and verified buy/sell venues.
"""
from __future__ import annotations
import base64, hashlib, hmac, json, os, re, sys, time, threading

from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse
import requests
from requests.adapters import HTTPAdapter
from lbank_v3 import LBankV3
from external_source_utils import parse_genesis_rows
from goplus_security import apply_token_tax, parse_goplus_security
from honeypot_is import parse_honeypot_result
from tokensniffer_security import parse_tokensniffer_result
from price_sanity import compare_reference_price
from advanced_scanners import triangular_ticker_leads
from alert_intelligence import format_scan_diagnostic, select_triangular_alerts
from sqlite_ledger import record_scan, record_opportunity, record_paper_trade, poll_commands
from paper_observer import observe_scan, pending_symbols
from announcement_monitor import fetch_official_announcements
from openocean_quotes import parse_openocean_quote, supported_openocean_chain
from evm_quote_providers import chain_id_for, parse_1inch_quote, parse_zeroex_price
from velora_quotes import chain_id_for as velora_chain_id, parse_velora_price
import market_ws
try:
    import ccxt
except ImportError:
    ccxt = None

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(line_buffering=True)


def env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else str(default)


def envf(name: str, default: float) -> float:
    try: return float(env(name, str(default)))
    except (TypeError, ValueError): return float(default)


def json_env(name: str, default: Any) -> Any:
    raw = os.getenv(name, "").strip()
    if not raw: return default
    try: return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        print(f"invalid JSON in {name}; safe defaults used", file=sys.stderr)
        return default


# Built-in EVM routes use KyberSwap; Solana quotes use Jupiter. Other chains need explicit config.
DEFAULT_CHAIN_CONFIG = {
    "bsc": {"name":"BSC", "dex_chain_id":"bsc", "coingecko_platform_id":"binance-smart-chain", "kyber_chain":"bsc", "rpc":"https://bsc-dataseed.binance.org", "stable_address":"0x55d398326f99059fF775485246999027B3197955", "stable_decimals":18},
    "base": {"name":"Base", "dex_chain_id":"base", "coingecko_platform_id":"base", "kyber_chain":"base", "rpc":"https://mainnet.base.org", "stable_address":"0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", "stable_decimals":6},
    "polygon": {"name":"Polygon", "dex_chain_id":"polygon", "coingecko_platform_id":"polygon-pos", "kyber_chain":"polygon", "rpc":"https://polygon-bor-rpc.publicnode.com", "stable_address":"0xc2132D05D31c914a87C6611C10748AEb04B58e8F", "stable_decimals":6},
    "arbitrum": {"name":"Arbitrum", "dex_chain_id":"arbitrum", "coingecko_platform_id":"arbitrum-one", "kyber_chain":"arbitrum", "rpc":"https://arb1.arbitrum.io/rpc", "stable_address":"0xFd086bC7CD5C481DCC9C85EBE478A1C0b69FCbb9", "stable_decimals":6},
    "optimism": {"name":"Optimism", "dex_chain_id":"optimism", "coingecko_platform_id":"optimistic-ethereum", "kyber_chain":"optimism", "rpc":"https://mainnet.optimism.io", "stable_address":"0x94b008aA00579c1307B0EF2c499aD98a8ce58e58", "stable_decimals":6},
    "avalanche": {"name":"Avalanche", "dex_chain_id":"avalanche", "coingecko_platform_id":"avalanche", "kyber_chain":"avalanche", "rpc":"https://api.avax.network/ext/bc/C/rpc", "stable_address":"0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7", "stable_decimals":6},
    "ethereum": {"name":"Ethereum", "dex_chain_id":"ethereum", "coingecko_platform_id":"ethereum", "kyber_chain":"ethereum", "rpc":"https://ethereum-rpc.publicnode.com", "stable_address":"0xdAC17F958D2ee523a2206206994597C13D831ec7", "stable_decimals":6},
    "linea": {"name":"Linea", "dex_chain_id":"linea", "coingecko_platform_id":"linea", "kyber_chain":"linea", "rpc":"https://rpc.linea.build", "stable_address":"0xA219439258ca9da29E9Cc4cE5596924745e12B93", "stable_decimals":6},
    "solana": {"name":"Solana", "dex_chain_id":"solana", "coingecko_platform_id":"solana", "kyber_chain":"", "rpc":"https://api.mainnet-beta.solana.com", "stable_address":"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "stable_decimals":6, "solana":True},
}
CHAIN_CONFIG = {key: dict(value) for key, value in DEFAULT_CHAIN_CONFIG.items()}
_custom_chains = json_env("CHAIN_CONFIG_JSON", {})
if isinstance(_custom_chains, dict):
    for key, value in _custom_chains.items():
        if isinstance(value, dict):
            name = str(key).strip().lower()
            CHAIN_CONFIG[name] = {**CHAIN_CONFIG.get(name, {}), **value}
CHAINS = list(dict.fromkeys(
    [x.strip().lower() for x in env("CHAINS", ",".join(DEFAULT_CHAIN_CONFIG)).split(",") if x.strip()]
    + [x.strip().lower() for x in env("ADDITIONAL_CHAINS", "").split(",") if x.strip()]
))
unknown_chains = [x for x in CHAINS if x not in CHAIN_CONFIG]
if unknown_chains: print("chains missing CHAIN_CONFIG_JSON:", ",".join(unknown_chains), file=sys.stderr)
CHAINS = [x for x in CHAINS if x in CHAIN_CONFIG]

DISABLED_EXCHANGES = {"gate", "gateio", "gate.io"}
def configured_exchanges(raw: str) -> list[str]:
    """Parse exchange IDs while enforcing the explicit Gate.io exclusion."""
    return list(dict.fromkeys(
        exchange for exchange in (x.strip().lower() for x in raw.split(","))
        if exchange and exchange not in DISABLED_EXCHANGES
    ))

def is_spot_market(market: Any, symbol: str = "") -> bool:
    """Accept only explicitly spot-classified markets; never infer spot from an unknown type."""
    if not isinstance(market, dict) or market.get("active") is False:
        return False
    if ":" in str(symbol or ""):
        return False
    market_type = str(market.get("type") or "").strip().lower()
    # CCXT adapters are inconsistent: some set type='spot' but omit the boolean
    # spot flag. Treat that explicit market type as sufficient, while honoring
    # an explicit spot=False and rejecting all derivative/contract market types.
    if market.get("spot") is False:
        return False
    if market_type in {"swap", "future", "option", "contract"}:
        return False
    return market.get("spot") is True or market_type == "spot"

EXCHANGES = configured_exchanges(env("EXCHANGES", "bingx,binance,bybit,okx,kucoin,lbank,kraken,coinbase,bitget,mexc,htx"))

QUOTES = {x.strip().upper() for x in env("QUOTE_CURRENCIES", "USDT").split(",") if x.strip()}
TRADE_SIZE = envf("TRADE_SIZE", 10)
DEFAULT_CEX_FEE = envf("DEFAULT_CEX_FEE_PCT", 0.1)
FEES = {x: envf(f"{x.upper()}_FEE_PCT", DEFAULT_CEX_FEE) for x in EXCHANGES}
DEX_FEE, SLIPPAGE = envf("DEX_FEE_PCT", .25), envf("SLIPPAGE_PCT", .5)
EXTRA_COST, ETH_GAS_MULT = envf("EXTRA_COST_USDT", .5), envf("GAS_ETHEREUM_MULT", 6)
MIN_NET, MAX_SPREAD = envf("MIN_NET_PCT", 5), envf("MAX_SPREAD_PCT", 30)
MIN_LIQ, MIN_VOL = envf("MIN_LIQUIDITY_USD", 0), envf("MIN_DEX_VOLUME_24H", 0)
MIN_CEX_VOL, MIN_TXNS = envf("MIN_CEX_VOLUME_24H", 0), int(envf("MIN_TXNS_24H", 0))
MIN_AGE_H = envf("MIN_AGE_HOURS", 24)
MEME_MODE = env("MEME_MODE", "0") == "1"
MEME_MIN_LIQ, MEME_MIN_VOL = envf("MEME_MIN_LIQ_USD", 0), envf("MEME_MIN_VOL_USD", 0)
MEME_MIN_NET, MEME_MIN_AGE_H = envf("MEME_MIN_NET_PCT", 8), envf("MEME_MIN_AGE_H", 72)
MEME_MIN_TXNS, MEME_SLIPPAGE = int(envf("MEME_MIN_TXNS", 0)), envf("MEME_EXTRA_SLIPPAGE_PCT", 2)
# Kyber route confirmation is separate from CEX deposit/withdraw network confirmation.
WALLET_CONFIRM = env("WALLET_CONFIRM", "1") == "1"
REQUIRE_CONFIRMED_NETWORK = env("REQUIRE_CONFIRMED_NETWORK", "1") == "1"
UNKNOWN_CEX_WITHDRAW_FEE_USD = max(0.0, envf("UNKNOWN_CEX_WITHDRAW_FEE_USD", 1.0))
WALLET_MAX = max(0, int(envf("WALLET_MAX_CHECKS", 25)))
SKIP_AMBIGUOUS = env("SKIP_AMBIGUOUS", "1") == "1"
AMBIG_MIN_LIQ = envf("AMBIG_MIN_LIQ_USD", 5000)
MAX_SYMBOLS = max(0, int(envf("MAX_SYMBOLS", 0)))  # 0 means rotate through all detected symbols.
MAX_ALERTS = max(1, int(envf("MAX_ALERTS", 15)))
CEX_CEX_ENABLED = env("CEX_CEX_ENABLED", "1") == "1"
CEX_CEX_MIN_NET_PCT = max(0.0, envf("CEX_CEX_MIN_NET_PCT", 0.2))
CEX_CEX_MAX_PAIRS = max(1, min(250, int(envf("CEX_CEX_MAX_PAIRS", 250))))
# User-supplied watchlist is a priority hint, never an eligibility or liquidity filter.
DEFAULT_CEX_CEX_WATCHLIST = """MAGMA CUDIS BANANA ZEROFI GEN HEI KOM YB CETUS FHE AIO HOME KGEN NAVX
RIVER METIS MYX SAGA ZEC BRETT MOLTIFI ZKP NTX STOS REP AARK 486 SIDOOR FLY PSP NXRA
LAIKA DEXDATA ICX SOLI XPRT FORTH HEFE ARX LNDX ZM"""
CEX_CEX_WATCHLIST = {
    str(item).strip().upper()
    for item in env("CEX_CEX_WATCHLIST", DEFAULT_CEX_CEX_WATCHLIST).replace(",", " ").split()
    if str(item).strip()
}
TRIANGULAR_ENABLED = env("TRIANGULAR_ENABLED", "1") == "1"
TRIANGULAR_MIN_NET_PCT = envf("TRIANGULAR_MIN_NET_PCT", 0.2)
TRIANGULAR_MAX_LEADS = max(1, min(500, int(envf("TRIANGULAR_MAX_LEADS", 100))))
TRIANGULAR_ALERTS_ENABLED = env("TRIANGULAR_ALERTS_ENABLED", "1") == "1"
TRIANGULAR_ALERT_COOLDOWN_MIN = max(1.0, envf("TRIANGULAR_ALERT_COOLDOWN_MIN", 30))
TRIANGULAR_ALERT_MAX = max(1, min(10, int(envf("TRIANGULAR_ALERT_MAX", 5))))
TELEGRAM_DIAGNOSTICS_ENABLED = env("TELEGRAM_DIAGNOSTICS_ENABLED", "1") == "1"
TELEGRAM_DIAGNOSTICS_INTERVAL_MIN = max(5.0, envf("TELEGRAM_DIAGNOSTICS_INTERVAL_MIN", 60))
MAX_MARKETS_PER_EXCHANGE = max(1, int(envf("MAX_MARKETS_PER_EXCHANGE", 2500)))
ORDERBOOK_DEPTH = max(1, min(500, int(envf("ORDERBOOK_DEPTH", 100))))
BUDGET_MIN, COOLDOWN_MIN = max(1, envf("RUN_BUDGET_MIN", 4)), envf("COOLDOWN_MIN", 60)
NEG_CACHE_H, THREADS = envf("NO_DEX_CACHE_HOURS", 6), max(1, int(envf("THREADS", 6)))
CEX_WORKERS = max(1, min(12, int(envf("CEX_WORKERS", max(1, min(12, len(EXCHANGES)))))))
CCXT_POOL_SIZE = max(1, min(64, int(envf("CCXT_POOL_SIZE", 64))))
CCXT_BINANCE_ROLLING_WINDOW = env("CCXT_BINANCE_ROLLING_WINDOW", "1") == "1"
DIAG_EVERY_MIN = max(0.0, envf("DIAG_EVERY_MIN", 1))
MAX_CEX_RETRIES = max(0, min(1, int(envf("MAX_CEX_RETRIES", 1))))
BLOCKLIST = {x.strip().upper() for x in env("BLOCKLIST", "USDT,USDC,BUSD,DAI,TUSD,USDP,FDUSD").split(",") if x.strip()}

BINGX = "https://open-api.bingx.com"
DEXS_SEARCH = "https://api.dexscreener.com/latest/dex/search"
DEXS_DISCOVERY_FEEDS = (
    "https://api.dexscreener.com/token-profiles/latest/v1",
    "https://api.dexscreener.com/token-boosts/latest/v1",
    "https://api.dexscreener.com/token-boosts/top/v1",
    "https://api.dexscreener.com/community-takeovers/latest/v1",
    "https://api.dexscreener.com/ads/latest/v1",
)
DEXS_DISCOVERY_CACHE_TTL = max(300, envf("DEXS_DISCOVERY_CACHE_TTL_SECONDS", 900))
GECKOTERMINAL_BASE = "https://api.geckoterminal.com/api/v2"
GECKOTERMINAL_CACHE_TTL = max(300, envf("GECKOTERMINAL_CACHE_TTL_SECONDS", 900))
GECKOTERMINAL_NETWORKS = {"eth":"ethereum","bsc":"bsc","base":"base","polygon_pos":"polygon","arbitrum":"arbitrum","optimism":"optimism","avax":"avalanche","linea":"linea","solana":"solana"}
BIRDEYE_BASE = "https://public-api.birdeye.so"
BIRDEYE_CACHE_TTL = max(300, envf("BIRDEYE_CACHE_TTL_SECONDS", 1200))
BIRDEYE_CHAIN_IDS = {"solana":"solana","base":"base","bsc":"bsc","ethereum":"ethereum","polygon":"polygon","arbitrum":"arbitrum","optimism":"optimism","avalanche":"avalanche"}
COINCARP_ENABLED = env("COINCARP_DISCOVERY", "1") == "1"
COINCARP_LIST_PAGES = (
    # Full CoinCarp ranking: includes assets whose price, market cap and volume are "--".
    "https://www.coincarp.com/",
    "https://www.coincarp.com/gainers-losers/",
    "https://www.coincarp.com/category/memes/",
)
COINCARP_RANKING_PAGES_PER_RUN = max(1, min(50, int(env("COINCARP_RANKING_PAGES_PER_RUN", 20))))
COINCARP_CACHE_TTL = max(300, envf("COINCARP_CACHE_TTL_SECONDS", 900))
COINCARP_DETAIL_TTL = max(3600, envf("COINCARP_DETAIL_TTL_SECONDS", 86400))
COINCARP_MAX_DETAIL_FETCHES = max(1, min(500, int(envf("COINCARP_MAX_DETAIL_FETCHES_PER_RUN", 90))))
COINCARP_MAX_LIST_PAGES = max(1, min(50, int(envf("COINCARP_MAX_LIST_PAGES_PER_RUN", 20))))
CG_BASE = env("COINGECKO_API_BASE", "https://api.coingecko.com/api/v3").rstrip("/")
KYBER_BASE = env("KYBER_API_BASE", "https://aggregator-api.kyberswap.com").rstrip("/")
JUPITER_BASE = env("JUPITER_API_BASE", "https://api.jup.ag/swap/v2").rstrip("/")
JUPITER_KEY = env("JUPITER_API_KEY", "")
OPENOCEAN_ENABLED = env("OPENOCEAN_ENABLED", "0") == "1"
ONEINCH_API_KEY = env("ONEINCH_API_KEY", "")
ZEROX_API_KEY = env("ZEROX_API_KEY", "")
VELORA_ENABLED = env("VELORA_ENABLED", "0") == "1"
BIRDEYE_KEY = env("BIRDEYE_API_KEY", "").strip()
ARBITRAGESCANNER_KEY = env("ARBITRAGESCANNER_API_KEY", "").strip()
ARBITRAGESCANNER_BASE = "https://b2b.api.arbitragescanner.io/api/screener-v3/v1"
ARBITRAGESCANNER_CACHE_TTL = max(60, envf("ARBITRAGESCANNER_CACHE_TTL_SECONDS", 900))
GENESIS_API_KEY = env("GENESIS_API_KEY", "").strip()
GENESIS_API_BASE = env("GENESIS_API_BASE", "https://api.genesisarbitrage.com/v1").rstrip("/")
GENESIS_CACHE_TTL = max(60, envf("GENESIS_CACHE_TTL_SECONDS", 300))
GENESIS_DEX_ENABLED = env("GENESIS_DEX_ENABLED", "1") == "1"
GOPLUS_ENABLED = env("GOPLUS_ENABLED", "1") == "1"
GOPLUS_ACCESS_TOKEN = env("GOPLUS_ACCESS_TOKEN", "").strip()
GOPLUS_MAX_TAX_PCT = max(0.0, min(100.0, envf("GOPLUS_MAX_TAX_PCT", 10.0)))
GOPLUS_CACHE_TTL = max(60, envf("GOPLUS_CACHE_TTL_SECONDS", 3600))
HONEYPOT_ENABLED = env("HONEYPOT_ENABLED", "1") == "1"
HONEYPOT_API_KEY = env("HONEYPOT_API_KEY", "").strip()
HONEYPOT_MAX_TAX_PCT = max(0.0, min(100.0, envf("HONEYPOT_MAX_TAX_PCT", 10.0)))
HONEYPOT_CACHE_TTL = max(60, envf("HONEYPOT_CACHE_TTL_SECONDS", 1800))
TOKEN_SNIFFER_API_KEY = env("TOKEN_SNIFFER_API_KEY", "").strip()
TOKEN_SNIFFER_MIN_SCORE = max(0, min(100, int(envf("TOKEN_SNIFFER_MIN_SCORE", 60))))
TOKEN_SNIFFER_CACHE_TTL = max(300, envf("TOKEN_SNIFFER_CACHE_TTL_SECONDS", 3600))
PRICE_SANITY_ENABLED = env("PRICE_SANITY_ENABLED", "1") == "1"
PRICE_SANITY_MAX_DEVIATION_PCT = max(1.0, min(100.0, envf("PRICE_SANITY_MAX_DEVIATION_PCT", 20.0)))
PRICE_SANITY_MAX_CHECKS = max(1, min(500, int(envf("PRICE_SANITY_MAX_CHECKS_PER_RUN", 60))))
STATE_FILE = Path(env("STATE_FILE", "state.json"))
SQLITE_LEDGER_PATH = env("SQLITE_LEDGER_PATH", "arb_ledger.sqlite3")
PAPER_TRADING_ENABLED = env("PAPER_TRADING_ENABLED", "1") == "1"
TG_TOKEN, TG_CHAT = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
BINGX_KEY, BINGX_SECRET = os.getenv("BINGX_API_KEY", "").strip(), os.getenv("BINGX_API_SECRET", "").strip()
CG_KEY, KYBER_KEY = os.getenv("COINGECKO_API_KEY", "").strip(), os.getenv("KYBER_API_KEY", "").strip()
CEX_CREDENTIALS = json_env("EXCHANGE_CREDENTIALS_JSON", {})
if not isinstance(CEX_CREDENTIALS, dict): CEX_CREDENTIALS = {}
MULTI = re.compile(r"^(1000000|100000|10000|1000|1M)([A-Z][A-Z0-9]*)$")
MULTS = {"1000000":1e6, "100000":1e5, "10000":1e4, "1000":1e3, "1M":1e6}
EVM_ADDRESS = re.compile(r"^0x[a-fA-F0-9]{40}$")


class Limiter:
    def __init__(self, rate: float): self.delay, self.next, self.lock = 1 / rate, 0.0, threading.Lock()
    def wait(self):
        with self.lock:
            now = time.monotonic(); delay = max(0.0, self.next - now); self.next = max(now, self.next) + self.delay
        if delay: time.sleep(delay)

LIMITER_DEX, LIMITER_CG, LIMITER_KYBER, LIMITER_JUPITER = Limiter(4.5), Limiter(.4), Limiter(2.5), Limiter(.45)
LIMITER_1INCH, LIMITER_ZEROX = Limiter(1.0), Limiter(1.0)
LIMITER_VELORA = Limiter(1.0)
LIMITER_DEX_DISCOVERY = Limiter(.8)
LIMITER_GECKOTERMINAL = Limiter(6.1)
LIMITER_BIRDEYE = Limiter(1.05)
LIMITER_ARBITRAGESCANNER = Limiter(1.05)
LIMITER_GENESIS = Limiter(1.0)
LIMITER_GOPLUS = Limiter(0.5)
GOPLUS_SECURITY_CACHE: dict[str, tuple[float, dict]] = {}
HONEYPOT_SECURITY_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
TOKEN_SNIFFER_SECURITY_CACHE: dict[tuple[str, int], tuple[float, dict]] = {}
LIMITER_COINCARP = Limiter(1.0)

CEX_DIAGNOSTICS: dict[str, dict] = {}
# Emit one detailed order-book error per exchange per scan to avoid log floods
# while retaining the provider's useful rejection message for diagnosis.
ORDERBOOK_ERROR_LOGGED: set[str] = set()
COINCARP_ADDR: dict[str, dict[str, list[str]]] = {}
EXCHANGE_REQUEST_NAMES: dict[str, str] = {}

def cex_diag(exchange: str) -> dict:
    return CEX_DIAGNOSTICS.setdefault(exchange, {"status":"starting", "markets":0,
        "eligible_spot_markets":0, "tickers_received":0, "symbols":0,
        "symbols_with_valid_ticker":0, "failure_reason":None, "failure_type":None, "retries":0})

def record_cex_failure(exchange: str, exc: Exception) -> str:
    reason = classify_cex_error(exc)
    row = cex_diag(exchange)
    row["failure_reason"], row["failure_type"] = reason, type(exc).__name__
    return reason


def num(value: Any) -> float:
    try: return float(value)
    except (TypeError, ValueError, OverflowError): return 0.0


def flag(value: Any) -> bool | None:
    if value is None: return None
    if isinstance(value, bool): return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "enabled", "enable", "open"}: return True
    if text in {"false", "0", "no", "disabled", "disable", "closed"}: return False
    return None


def http_json(method: str, url: str, **kwargs) -> dict:
    for attempt in range(3):
        response = requests.request(method, url, **kwargs)
        if (response.status_code == 429 or response.status_code >= 500) and attempt < 2:
            time.sleep(2 ** (attempt + 1)); continue
        response.raise_for_status()
        result = response.json()
        if not isinstance(result, dict): raise ValueError("unexpected API response")
        return result
    raise RuntimeError("API retries exhausted")


def failure_label(exc: Exception) -> str:
    response=getattr(exc,"response",None)
    status=getattr(response,"status_code",None)
    return f"{type(exc).__name__} HTTP {status}" if status is not None else type(exc).__name__


def split_multiplier(symbol: str) -> tuple[str, float]:
    m = MULTI.match(symbol.upper())
    return (m.group(2), MULTS[m.group(1)]) if m else (symbol.upper(), 1.0)


def contract(address: Any) -> str:
    value = str(address or "").strip()
    return value.lower() if EVM_ADDRESS.fullmatch(value) else ""


SOLANA_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
SOLANA_TOKEN_PROGRAMS = {"TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"}

def solana_address(address: Any) -> str:
    value = str(address or "").strip()
    if not 32 <= len(value) <= 44: return ""
    number = 0
    for char in value:
        digit = SOLANA_B58_ALPHABET.find(char)
        if digit < 0: return ""
        number = number * 58 + digit
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    decoded = b"\0" * (len(value) - len(value.lstrip("1"))) + body
    return value if len(decoded) == 32 else ""


def token_address(chain: str, address: Any) -> str:
    return solana_address(address) if CHAIN_CONFIG.get(chain, {}).get("solana") else contract(address)


def gas_cost(chain: str) -> float:
    return EXTRA_COST * (ETH_GAS_MULT if chain == "ethereum" else 1)


# Normalize exchange network labels. Unknown or ambiguous aliases are not guessed.
NETWORKS = {
 "bsc": {"bsc","bep20","bep-20","bnb smart chain","binance smart chain","bnb chain"},
 "ethereum": {"ethereum","erc20","erc-20","eth","ethereum mainnet"},
 "polygon": {"polygon","polygon pos","polygon-pos","matic","matic mainnet"},
 "arbitrum": {"arbitrum","arbitrum one","arbitrum-one","arb"},
 "optimism": {"optimism","optimism mainnet","op","op mainnet"},
 "avalanche": {"avalanche","avalanche c-chain","avax c-chain","avaxc","avax"},
 "base": {"base","base mainnet"}, "linea": {"linea","linea mainnet"}, "solana": {"solana","sol","spl","solana network"},
}

def net_to_chain(value: Any) -> str | None:
    raw = re.sub(r"\s+", " ", str(value or "").strip().lower().replace("_", " ").replace("-", " "))
    for chain, cfg in CHAIN_CONFIG.items():
        aliases = {chain, str(cfg.get("dex_chain_id", chain)).lower()}
        aliases.update(str(a).lower() for a in cfg.get("network_aliases", []) if a)
        aliases.update(NETWORKS.get(chain, set()))
        normalized = {re.sub(r"\s+", " ", x.replace("-", " ")).strip() for x in aliases}
        if raw in normalized: return chain
        if any(len(alias) >= 5 and alias in raw for alias in normalized): return chain
    return None


# -------------------- CCXT CEX market adapters --------------------
def cap(exchange: Any, method: str) -> bool:
    value = (getattr(exchange, "has", {}) or {}).get(method)
    return value is True or value == "emulated"


def exchange_id(requested: str) -> str:
    if ccxt is None: return requested
    known = set(getattr(ccxt, "exchanges", []))
    aliases = {"coinbaseadvanced":"coinbase"}
    if requested in known: return requested
    return aliases.get(requested, requested) if aliases.get(requested, requested) in known else requested


def configure_ccxt_pool(exchange: Any) -> Any:
    """Give CCXT's synchronous requests session a bounded reusable HTTP pool."""
    session = getattr(exchange, "session", None)
    mount = getattr(session, "mount", None)
    if callable(mount):
        for scheme in ("https://", "http://"):
            mount(scheme, HTTPAdapter(
                pool_connections=CCXT_POOL_SIZE,
                pool_maxsize=CCXT_POOL_SIZE,
                max_retries=0,
                pool_block=True,
            ))
    return exchange


def create_exchange(requested: str):
    if requested == "lbank":
        return "lbank", LBankV3()
    if ccxt is None: raise RuntimeError("install ccxt")
    eid = exchange_id(requested)
    constructor = getattr(ccxt, eid, None)
    if constructor is None: raise ValueError("exchange ID not in installed CCXT")
    params = {"enableRateLimit": True, "timeout": 25000}
    creds = CEX_CREDENTIALS.get(requested, CEX_CREDENTIALS.get(eid, {}))
    if isinstance(creds, dict): params.update(creds)
    if eid == "bingx":
        params.setdefault("apiKey", BINGX_KEY); params.setdefault("secret", BINGX_SECRET)
    return eid, configure_ccxt_pool(constructor(params))


def spot_symbols(exchange: Any) -> list[str]:
    symbols = []
    for pair, market in (getattr(exchange, "markets", {}) or {}).items():
        if not is_spot_market(market, pair): continue
        if str(market.get("quote") or "").upper() not in QUOTES: continue
        if market.get("base") and market.get("quote"): symbols.append(pair)
    return symbols


def classify_cex_error(exc: Exception) -> str:
    name = type(exc).__name__
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", getattr(exc, "http_status", None))
    try: status = int(status) if status is not None else None
    except (TypeError, ValueError): status = None
    text = str(exc).lower()
    if status == 451 or any(x in text for x in ("restricted location", "unavailable in your region", "jurisdiction", "geoblock", "geo-block", "not available to users", "block access from your country")):
        return "geo_or_policy_block"
    if status == 429 or name in {"RateLimitExceeded", "DDoSProtection"} or "rate limit" in text:
        return "rate_limit"
    if name in {"AuthenticationError", "PermissionDenied", "InvalidNonce"} or status in {401,403}:
        return "auth_or_permission"
    if name in {"RequestTimeout", "ReadTimeout", "ConnectTimeout", "Timeout", "ConnectionError", "NetworkError", "ExchangeNotAvailable", "OnMaintenance"} or (status is not None and status >= 500):
        return "transient_network_or_service"
    return "exchange_error"


def retryable_cex_error(exc: Exception) -> bool:
    return classify_cex_error(exc) in {"rate_limit", "transient_network_or_service"}


def retry_exchange_call(call, exchange_id: str, operation: str):
    for attempt in range(MAX_CEX_RETRIES + 1):
        try: return call()
        except Exception as exc:
            if attempt >= MAX_CEX_RETRIES or not retryable_cex_error(exc): raise
            reason = classify_cex_error(exc)
            delay = 10 if reason == "rate_limit" else 2
            response = getattr(exc, "response", None)
            retry_after = (getattr(response, "headers", {}) or {}).get("Retry-After")
            try:
                if retry_after is not None: delay = max(delay, float(retry_after))
            except (TypeError, ValueError):
                # An unparseable provider cooldown should not trigger an early retry.
                raise exc
            if delay > 30: raise exc
            cex_diag(exchange_id)["retries"] += 1
            print(f"{exchange_id} {operation} retry {attempt + 1}/{MAX_CEX_RETRIES} after {reason} (wait {delay}s)", file=sys.stderr)
            time.sleep(delay)


def get_tickers(exchange: Any, symbols: list[str]) -> dict:
    # LBank V3 exposes one all-tickers endpoint, so call it once per scan.
    if isinstance(exchange, LBankV3):
        try: return retry_exchange_call(exchange.fetch_tickers, exchange.id, "bulk ticker")
        except Exception as exc:
            print(f"{exchange.id} bulk ticker failed ({record_cex_failure(exchange.id, exc)})", file=sys.stderr)
            return {}
    if cap(exchange, "fetchTickers"):
        found = {}
        consecutive_failures = 0
        for offset in range(0, len(symbols), 100):
            batch_symbols = symbols[offset:offset+100]
            # CCXT exposes Binance's rolling 24-hour ticker as rolling=True.
            # Keep it scoped to Binance spot; other venues retain their existing
            # bulk ticker endpoint and request-rate behavior.
            rolling_params = (
                {"rolling": True}
                if exchange.id == "binance" and CCXT_BINANCE_ROLLING_WINDOW else None
            )
            try:
                if rolling_params:
                    batch = retry_exchange_call(
                        lambda: exchange.fetch_tickers(batch_symbols, params=rolling_params),
                        exchange.id, "rolling bulk ticker",
                    )
                else:
                    batch = retry_exchange_call(
                        lambda: exchange.fetch_tickers(batch_symbols), exchange.id, "bulk ticker",
                    )
                if isinstance(batch, dict): found.update(batch)
                consecutive_failures = 0
            except TypeError:
                try: return exchange.fetch_tickers() or found
                except Exception as exc: print(f"{exchange.id} bulk ticker failed ({record_cex_failure(exchange.id, exc)})", file=sys.stderr)
                break
            except Exception as exc:
                reason=record_cex_failure(exchange.id, exc)
                consecutive_failures += 1
                print(f"{exchange.id} bulk ticker batch failed ({reason})", file=sys.stderr)
                if reason in {"rate_limit", "geo_or_policy_block", "auth_or_permission"} or consecutive_failures >= 2: break
        return found
    found = {}
    if cap(exchange, "fetchTicker"):
        for pair in symbols[:MAX_MARKETS_PER_EXCHANGE]:
            try: found[pair] = retry_exchange_call(lambda: exchange.fetch_ticker(pair), exchange.id, "ticker")
            except Exception as exc:
                reason=record_cex_failure(exchange.id, exc)
                print(f"{exchange.id} ticker skipped ({reason})", file=sys.stderr)
                if reason in {"rate_limit", "geo_or_policy_block", "auth_or_permission"}: break
    return found


def fetch_exchange(requested: str):
    eid, exchange = create_exchange(requested)
    retry_exchange_call(exchange.load_markets, eid, "market load")
    symbols = spot_symbols(exchange)
    tickers = get_tickers(exchange, symbols) if symbols else {}
    diag = cex_diag(requested)
    diag["markets"] = len(getattr(exchange, "markets", {}) or {})
    diag["eligible_spot_markets"] = len(symbols)
    diag["tickers_received"] = len(tickers)
    result = {}
    for pair in symbols:
        ticker = tickers.get(pair) or {}
        if not isinstance(ticker, dict): ticker = {}
        market = (getattr(exchange, "markets", {}) or {}).get(pair, {})
        if not is_spot_market(market, pair): continue
        if str(market.get("quote") or "").upper() not in QUOTES or ":" in str(pair): continue
        base = str(market.get("base") or ticker.get("base") or "").upper()
        bid, ask, last = num(ticker.get("bid")), num(ticker.get("ask")), num(ticker.get("last"))
        volume = max(0.0, num(ticker.get("quoteVolume")))
        if volume <= 0 and num(ticker.get("baseVolume")) > 0 and last > 0: volume = num(ticker.get("baseVolume")) * last
        if not base: continue
        valid_quote = bid > 0 and ask >= bid
        previous = result.get(base)
        previous_quote = previous and previous[0] > 0 and previous[1] >= previous[0]
        if previous is None or (valid_quote and not previous_quote) or (valid_quote == bool(previous_quote) and volume > previous[2]):
            result[base] = (bid, ask, volume, True, pair)
    diag["symbols"] = len(result)
    diag["symbols_with_valid_ticker"] = sum(1 for bid,ask,*_ in result.values() if bid > 0 and ask >= bid)
    return eid, exchange, result


def fetch_exchange_batch(requested_exchanges: list[str]) -> tuple[dict,dict,dict]:
    books, exchanges, currencies = {}, {}, {}
    if not requested_exchanges: return books, exchanges, currencies
    EXCHANGE_REQUEST_NAMES.clear()

    def load_one(requested: str):
        started = time.monotonic()
        cex_diag(requested)
        try:
            eid, exchange, market_data = fetch_exchange(requested)
            funding_data = load_currencies(eid, exchange) if market_data else {}
            return requested, eid, exchange, market_data, funding_data, None, time.monotonic() - started
        except Exception as exc:
            return requested, None, None, {}, {}, exc, time.monotonic() - started

    workers = min(CEX_WORKERS, len(requested_exchanges))
    print(f"CEX initialization: exchanges={len(requested_exchanges)} parallel_workers={workers}")
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for requested, eid, exchange, market_data, funding_data, error, elapsed in executor.map(load_one, requested_exchanges):
            diag = cex_diag(requested)
            diag["initialization_seconds"] = round(elapsed, 3)
            if error is not None:
                diag["status"] = "failed"
                print(f"{requested} skipped ({record_cex_failure(requested, error)})", file=sys.stderr)
            elif market_data:
                books[eid] = market_data; exchanges[eid] = exchange; currencies[eid] = funding_data
                EXCHANGE_REQUEST_NAMES[eid] = requested
                diag["status"] = "partial" if diag["failure_reason"] else "ok"
            else:
                diag["status"] = "no_spot_markets"
            print("cex_exchange_timing:", json.dumps({
                "exchange": requested, "status": diag["status"],
                "markets": diag["markets"], "eligible_spot_markets": diag["eligible_spot_markets"],
                "tickers_received": diag["tickers_received"],
                "elapsed_seconds": diag["initialization_seconds"],
            }, sort_keys=True), flush=True)
    return books, exchanges, currencies


def exchange_orderbook_limit(exchange: Any, requested: int) -> int:
    """Return a provider-compatible order-book depth without reducing depth unnecessarily."""
    if str(getattr(exchange, "id", "")).lower() == "htx":
        supported = (5, 10, 20, 150)
        return next((depth for depth in supported if depth >= requested), supported[-1])
    return requested


def orderbook_prices(exchange: Any, pair: str) -> tuple[float,float] | None:
    """Return full-size VWAP; prefer fresh WS depth and fall back to REST depth."""
    if TRADE_SIZE <= 0: return None
    exchange_name = str(getattr(exchange, "id", "")).lower()
    cached = market_ws.get_cached_depth(exchange_name, pair)
    if cached:
        bid = market_ws.vwap_quote(cached.get("bids", []), TRADE_SIZE)
        ask = market_ws.vwap_quote(cached.get("asks", []), TRADE_SIZE)
        if bid and ask and ask >= bid:
            return bid, ask
    if not cap(exchange, "fetchOrderBook"): return None
    try:
        book = retry_exchange_call(
            lambda: exchange.fetch_order_book(pair, limit=exchange_orderbook_limit(exchange, ORDERBOOK_DEPTH)),
            str(getattr(exchange, "id", "cex")), "order book",
        )
    except Exception as exc:
        exchange_id = str(getattr(exchange, "id", "cex"))
        if exchange_id not in ORDERBOOK_ERROR_LOGGED:
            ORDERBOOK_ERROR_LOGGED.add(exchange_id)
            detail = " ".join(str(exc).split())[:240]
            print(
                f"{exchange_id} order book unavailable "
                f"({type(exc).__name__}; {detail or 'no provider detail'})",
                file=sys.stderr,
            )
        return None
    def vwap(levels):
        remaining, base_filled = TRADE_SIZE, 0.0
        for level in levels or []:
            if len(level) < 2: continue
            price, quantity = num(level[0]), num(level[1])
            if price <= 0 or quantity <= 0: continue
            take_quote = min(remaining, price * quantity)
            base_filled += take_quote / price
            remaining -= take_quote
            if remaining <= max(1e-8, TRADE_SIZE * 1e-8): break
        if remaining > max(1e-8, TRADE_SIZE * 1e-8) or base_filled <= 0: return 0.0
        return TRADE_SIZE / base_filled
    bid, ask = vwap(book.get("bids")), vwap(book.get("asks"))
    if bid > 0 and ask > 0 and ask < bid: return None
    return (bid, ask) if bid > 0 or ask > 0 else None


def orderbook_sell_vwap(exchange: Any, pair: str, base_amount: float) -> float | None:
    """Executable bid VWAP; prefer fresh WebSocket depth, otherwise REST."""
    if base_amount <= 0: return None
    exchange_name = str(getattr(exchange, "id", "")).lower()
    cached = market_ws.get_cached_depth(exchange_name, pair)
    if cached:
        value = market_ws.vwap_base(cached.get("bids", []), base_amount)
        if value is not None:
            return value
    if not cap(exchange, "fetchOrderBook"): return None
    try:
        book = retry_exchange_call(
            lambda: exchange.fetch_order_book(pair, limit=exchange_orderbook_limit(exchange, ORDERBOOK_DEPTH)),
            str(getattr(exchange, "id", "cex")), "sell order book",
        )
    except Exception as exc:
        print(f"{exchange.id} sell order book unavailable ({type(exc).__name__})", file=sys.stderr)
        return None
    remaining, proceeds = base_amount, 0.0
    for level in book.get("bids") or []:
        if len(level) < 2: continue
        price, quantity = num(level[0]), num(level[1])
        if price <= 0 or quantity <= 0: continue
        take = min(remaining, quantity)
        proceeds += take * price
        remaining -= take
        if remaining <= max(1e-12, base_amount * 1e-8): break
    return proceeds / base_amount if remaining <= max(1e-12, base_amount * 1e-8) and proceeds > 0 else None


def new_orderbook_client(exchange_id: str, fallback: Any) -> tuple[Any, bool]:
    """Give each depth worker an independently rate-limited, thread-owned client."""
    requested = EXCHANGE_REQUEST_NAMES.get(exchange_id, exchange_id)
    try:
        actual_id, client = create_exchange(requested)
        if actual_id != exchange_id:
            raise RuntimeError("exchange alias changed during depth client setup")
        retry_exchange_call(client.load_markets, exchange_id, "order book market load")
        return client, True
    except Exception as exc:
        print(
            f"{exchange_id} order book client reinitialization failed ({type(exc).__name__}); "
            "using its idle initialized client",
            file=sys.stderr,
        )
        return fallback, False


def fetch_orderbook_batch(
    requests_by_exchange: dict[str, Any], exchanges: dict[str, Any]
) -> tuple[dict[tuple[str, str], tuple[float, float] | None], dict]:
    """Fetch unique books in parallel across exchanges, serially within each exchange."""
    groups = {
        exchange_id: sorted({str(pair).strip() for pair in pairs if str(pair).strip()})
        for exchange_id, pairs in requests_by_exchange.items()
        if exchange_id in exchanges
    }
    groups = {exchange_id: pairs for exchange_id, pairs in groups.items() if pairs}
    planned = sum(len(pairs) for pairs in groups.values())
    if not planned:
        return {}, {"requested": 0, "succeeded": 0, "failed": 0, "workers": 0,
                    "elapsed_seconds": 0.0, "by_exchange": {}}

    started = time.monotonic()
    workers = min(CEX_WORKERS, len(groups))
    print("orderbook_batch_start:", json.dumps({
        "requested": planned, "exchanges": {key: len(value) for key, value in sorted(groups.items())},
        "workers": workers, "one_worker_per_exchange": True,
    }, sort_keys=True), flush=True)

    def fetch_exchange_group(exchange_id: str, pairs: list[str]):
        group_started = time.monotonic()
        print("orderbook_exchange_start:", json.dumps({
            "exchange": exchange_id, "requested": len(pairs),
        }, sort_keys=True), flush=True)
        client, reinitialized = new_orderbook_client(exchange_id, exchanges[exchange_id])
        client_setup_seconds = time.monotonic() - group_started
        print("orderbook_client_ready:", json.dumps({
            "exchange": exchange_id, "reinitialized": reinitialized,
            "setup_seconds": round(client_setup_seconds, 3),
        }, sort_keys=True), flush=True)
        results = {}
        succeeded = failed = 0
        last_report = time.monotonic()
        for index, pair in enumerate(pairs, 1):
            depth = orderbook_prices(client, pair) if client is not None else None
            results[(exchange_id, pair)] = depth
            if depth is None:
                failed += 1
            else:
                succeeded += 1
            current = time.monotonic()
            if index == 1 or index % 100 == 0 or index == len(pairs) or current - last_report >= 30:
                print("orderbook_progress:", json.dumps({
                    "exchange": exchange_id, "completed": index, "planned": len(pairs),
                    "succeeded": succeeded, "failed": failed,
                    "elapsed_seconds": round(current - group_started, 3),
                }, sort_keys=True), flush=True)
                last_report = current
        elapsed = time.monotonic() - group_started
        return exchange_id, results, {
            "requested": len(pairs), "succeeded": succeeded, "failed": failed,
            "elapsed_seconds": round(elapsed, 3), "client_setup_seconds": round(client_setup_seconds, 3),
            "client_reinitialized": reinitialized,
        }

    cache: dict[tuple[str, str], tuple[float, float] | None] = {}
    by_exchange = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(fetch_exchange_group, exchange_id, pairs): exchange_id
            for exchange_id, pairs in groups.items()
        }
        for future in as_completed(futures):
            exchange_id = futures[future]
            try:
                returned_id, results, metrics = future.result()
                cache.update(results)
                by_exchange[returned_id] = metrics
            except Exception as exc:
                print(f"{exchange_id} order book worker failed ({type(exc).__name__})", file=sys.stderr)
                cache.update({(exchange_id, pair): None for pair in groups[exchange_id]})
                by_exchange[exchange_id] = {
                    "requested": len(groups[exchange_id]), "succeeded": 0,
                    "failed": len(groups[exchange_id]), "elapsed_seconds": None,
                    "client_setup_seconds": None, "client_reinitialized": False,
                }
            print("orderbook_exchange_complete:", json.dumps({
                "exchange": exchange_id, **by_exchange[exchange_id],
            }, sort_keys=True), flush=True)

    metrics = {
        "requested": planned,
        "succeeded": sum(row["succeeded"] for row in by_exchange.values()),
        "failed": sum(row["failed"] for row in by_exchange.values()),
        "workers": workers,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "by_exchange": by_exchange,
    }
    print("orderbook_batch_complete:", json.dumps(metrics, sort_keys=True), flush=True)
    return cache, metrics


def load_currencies(exchange_id: str, exchange) -> dict:
    currencies = getattr(exchange, "currencies", {}) or {}
    if cap(exchange, "fetchCurrencies"):
        try:
            response = exchange.fetch_currencies()
            if isinstance(response, dict) and response: currencies = response
        except Exception as exc: print(f"{exchange_id} funding metadata unavailable ({type(exc).__name__})", file=sys.stderr)
    return currencies if isinstance(currencies, dict) else {}


def _pair_quote_currency(pair: str) -> str:
    parts = str(pair or "").upper().split("/")
    return parts[-1].split(":")[0] if len(parts) >= 2 else ""


def cex_cex_candidates(books: dict[str, dict], limit: int | None = None) -> list[dict]:
    """Build read-only cross-CEX candidates from comparable spot ticker quotes."""
    if not CEX_CEX_ENABLED or TRADE_SIZE <= 0:
        return []
    by_asset: dict[str, list[tuple[str, tuple]]] = {}
    for exchange_id, markets in books.items():
        for symbol, row in markets.items():
            if not isinstance(row, (tuple, list)) or len(row) < 5:
                continue
            bid, ask, _, _, pair = row[:5]
            quote = _pair_quote_currency(pair)
            if not quote or num(bid) <= 0 or num(ask) < num(bid):
                continue
            by_asset.setdefault(str(symbol).upper(), []).append((exchange_id, row))
    candidates = []
    for symbol, venues in by_asset.items():
        base_symbol, _ = split_multiplier(symbol)
        if symbol in BLOCKLIST or base_symbol in BLOCKLIST:
            continue
        for buy_exchange, buy_row in venues:
            buy_ask, buy_pair = num(buy_row[1]), str(buy_row[4])
            buy_quote = _pair_quote_currency(buy_pair)
            if buy_ask <= 0:
                continue
            for sell_exchange, sell_row in venues:
                if sell_exchange == buy_exchange:
                    continue
                sell_bid, sell_pair = num(sell_row[0]), str(sell_row[4])
                if sell_bid <= 0 or _pair_quote_currency(sell_pair) != buy_quote:
                    continue
                net = (sell_bid * (1 - cex_fee_pct(sell_exchange) / 100)
                       / (buy_ask * (1 + cex_fee_pct(buy_exchange) / 100)) - 1) * 100
                net -= EXTRA_COST / TRADE_SIZE * 100
                if net < CEX_CEX_MIN_NET_PCT:
                    continue
                candidates.append({
                    "symbol": symbol, "quote": buy_quote,
                    "buy_exchange": buy_exchange, "sell_exchange": sell_exchange,
                    "buy_pair": buy_pair, "sell_pair": sell_pair,
                    "ticker_net_pct": net,
                    # Watchlist changes ordering only; it never bypasses the
                    # net-profit threshold or the later order-book/transfer checks.
                    "watchlist_priority": 1 if symbol in CEX_CEX_WATCHLIST or base_symbol in CEX_CEX_WATCHLIST else 0,
                })
    candidates.sort(
        key=lambda row: (row["watchlist_priority"], row["ticker_net_pct"]),
        reverse=True,
    )
    return candidates[:max(1, limit or CEX_CEX_MAX_PAIRS)]


def cex_cex_transfer_route(candidate: dict, currencies: dict, base_amount: float, sell_bid: float) -> dict | None:
    """Require matching, explicitly open withdrawal/deposit networks and identical token contracts."""
    symbol = str(candidate.get("symbol") or "").upper()
    base_symbol, _ = split_multiplier(symbol)
    def records(exchange_id: str) -> list[dict]:
        if exchange_id == "bingx":
            rowset = BINGX_NETWORKS.get(symbol) or BINGX_NETWORKS.get(base_symbol) or {}
            return [dict(row) for row in rowset.values() if isinstance(row, dict)]
        currency_map = currencies.get(exchange_id, {})
        currency = next((value for key, value in currency_map.items()
                         if str(key).upper() in {symbol, base_symbol}), None) if isinstance(currency_map, dict) else None
        return cex_network_records(currency, base_symbol) if isinstance(currency, dict) else []
    buy_rows = records(candidate.get("buy_exchange"))
    sell_rows = records(candidate.get("sell_exchange"))
    options = []
    for buy in buy_rows:
        if buy.get("wd") is not True or not buy.get("contract"):
            continue
        for sell in sell_rows:
            if sell.get("chain") != buy.get("chain") or sell.get("dep") is not True:
                continue
            chain = str(buy.get("chain") or "")
            if not sell.get("contract") or token_address(chain, sell.get("contract")) != token_address(chain, buy.get("contract")):
                continue
            minimum_withdraw = num(buy.get("min_withdraw"))
            minimum_deposit = num(sell.get("min_deposit"))
            if minimum_withdraw > 0 and base_amount < minimum_withdraw:
                continue
            if minimum_deposit > 0 and base_amount < minimum_deposit:
                continue
            if buy.get("fee_known") is not True:
                continue
            fee = num(buy.get("fee"))
            fee_asset = str(buy.get("fee_asset") or base_symbol).upper()
            if fee_asset in {symbol, base_symbol}:
                fee_usd = fee * sell_bid
            elif fee_asset in QUOTES:
                fee_usd = fee
            elif fee == 0:
                fee_usd = 0.0
            else:
                continue
            options.append({"chain":buy.get("chain"),"withdraw_fee":fee,"fee_asset":fee_asset,
                            "fee_usd":fee_usd,"min_withdraw":minimum_withdraw,
                            "min_deposit":minimum_deposit,"contract":token_address(str(buy.get("chain") or ""), buy.get("contract"))})
    return min(options, key=lambda row: row["fee_usd"]) if options else None


def cex_cex_confirmed_net(candidate: dict, buy_depth: tuple | None,
                          sell_bid_vwap: float | None, transfer: dict | None = None) -> float | None:
    """Calculate net return after depth, trading fees, and confirmed transfer fee."""
    if not transfer or not buy_depth or sell_bid_vwap is None:
        return None
    buy_ask, sell_bid = num(buy_depth[1]), num(sell_bid_vwap)
    if buy_ask <= 0 or sell_bid <= 0:
        return None
    if MAX_SPREAD > 0 and (sell_bid / buy_ask - 1) * 100 > MAX_SPREAD:
        return None
    buy_fee = cex_fee_pct(candidate["buy_exchange"]) / 100
    sell_fee = cex_fee_pct(candidate["sell_exchange"]) / 100
    return (sell_bid * (1 - sell_fee) / (buy_ask * (1 + buy_fee)) - 1) * 100 - EXTRA_COST / TRADE_SIZE * 100 - num(transfer.get("fee_usd")) / TRADE_SIZE * 100


def format_cex_cex_alert(candidate: dict, net_pct: float) -> str:
    exchange_names = {
        "bingx": "BingX", "binance": "Binance", "bybit": "Bybit",
        "okx": "OKX", "kucoin": "KuCoin", "lbank": "LBank", "kraken": "Kraken",
        "coinbase": "Coinbase",
    }
    buy_exchange = exchange_names.get(str(candidate["buy_exchange"]).lower(), candidate["buy_exchange"])
    sell_exchange = exchange_names.get(str(candidate["sell_exchange"]).lower(), candidate["sell_exchange"])
    return (
        f"🔍 فرصة مراجحة بين منصات التداول | {candidate['symbol']}\n"
        f"🟢 الشراء من: {buy_exchange} ({candidate['buy_pair']})\n"
        f"🔴 البيع على: {sell_exchange} ({candidate['sell_pair']})\n"
        f"💵 حجم الصفقة الذي تم فحصه: {TRADE_SIZE:.2f} {candidate['quote']}\n"
        f"📈 صافي الربح التقديري بعد الرسوم والتكاليف المحسوبة: {net_pct:.2f}%\n"
        "✅ تم فحص دفتر الطلبات للكمية كاملةً، وليس السعر الظاهر فقط.\n"
        "🌐 شبكة الإيداع والسحب والعقد المتطابق تم التحقق منها: " + str(candidate.get("transfer", {}).get("chain", "غير معروف")) + ".\n"
        "رسوم السحب المقدرة داخلة في صافي الربح؛ وقد تتغير حالة الشبكة بعد الفحص.\n"
        "⚠️ لم يتم التأكد من توفر الرصيد أو تنفيذ التحويل الفعلي. "
        "قد يختلف الربح الفعلي عند التنفيذ بسبب تغير الأسعار والرسوم.\n"
        "🛡️ هذا تنبيه للمراقبة فقط؛ البوت لم ينفذ أي عملية شراء أو بيع."
    )


def cex_fee_pct(exchange: str) -> float:
    return FEES.get(exchange, DEFAULT_CEX_FEE)


# BingX's signed capital configuration returns explicit deposit/withdraw flags and contract addresses.
BINGX = "https://open-api.bingx.com"
BINGX_KEY, BINGX_SECRET = os.getenv("BINGX_API_KEY", "").strip(), os.getenv("BINGX_API_SECRET", "").strip()
BINGX_NETWORKS: dict[str, dict] = {}

def bingx_networks() -> dict[str, dict]:
    if not BINGX_KEY or not BINGX_SECRET:
        print("BingX funding checks unavailable: capital-config API credentials required")
        return {}
    try:
        ts = int(time.time() * 1000); query = f"recvWindow=5000&timestamp={ts}"
        signature = hmac.new(BINGX_SECRET.encode(), query.encode(), hashlib.sha256).hexdigest()
        response = requests.get(f"{BINGX}/openApi/wallets/v1/capital/config/getall?{query}&signature={signature}",
                                headers={"X-BX-APIKEY": BINGX_KEY}, timeout=30)
        response.raise_for_status(); body = response.json()
        if body.get("code") not in (0, "0", None): return {}
        out = {}
        for coin in body.get("data") or []:
            symbol = str(coin.get("coin") or coin.get("name") or "").upper(); records = {}
            for row in coin.get("networkList") or []:
                chain = net_to_chain(row.get("network") or row.get("name"))
                if chain:
                    records[chain] = {"chain":chain,"dep":flag(row.get("depositEnable")),"wd":flag(row.get("withdrawEnable")),
                                      "contract":contract(row.get("contractAddress")),"fee":num(row.get("withdrawFee")),
                                      "fee_asset":symbol,"min_deposit":num(row.get("depositMin")),"min_withdraw":num(row.get("withdrawMin")),"fee_known":"withdrawFee" in row}
            if symbol and records: out[symbol] = records
        print(f"BingX network records: {len(out)} currencies")
        return out
    except Exception as exc:
        print(f"BingX network metadata failed ({type(exc).__name__})", file=sys.stderr); return {}


def find_contract(payload: Any, depth: int = 0) -> str:
    if depth > 4: return ""
    if isinstance(payload, dict):
        for key in ("contractAddress","contract_address","tokenAddress","token_address","contract","address"):
            value = contract(payload.get(key))
            if value: return value
        for key in ("info","networkList","networks","network","chain"):
            value = find_contract(payload.get(key), depth+1)
            if value: return value
    elif isinstance(payload, list):
        for item in payload:
            value = find_contract(item, depth+1)
            if value: return value
    return ""


def find_network_token_address(payload: Any, chain: str, depth: int = 0) -> str:
    """Extract and normalize a token contract/mint for the specified chain."""
    if depth > 4:
        return ""
    if isinstance(payload, dict):
        for key in ("contractAddress", "contract_address", "tokenAddress", "token_address", "contract", "address"):
            value = token_address(chain, payload.get(key))
            if value:
                return value
        for key in ("info", "networkList", "networks", "network", "chain"):
            value = find_network_token_address(payload.get(key), chain, depth + 1)
            if value:
                return value
    elif isinstance(payload, list):
        for item in payload:
            value = find_network_token_address(item, chain, depth + 1)
            if value:
                return value
    return ""


def cex_network_records(currency: dict, symbol: str) -> list[dict]:
    raw = currency.get("networks")
    info = currency.get("info")
    if not raw and isinstance(info, dict): raw = info.get("networkList") or info.get("networks") or info.get("chains")
    pairs = list(enumerate(raw)) if isinstance(raw, list) else list(raw.items()) if isinstance(raw, dict) else []
    out = []
    for key, row in pairs:
        if not isinstance(row, dict): continue
        chain = net_to_chain(row.get("network") or row.get("id") or row.get("name") or key)
        if not chain: continue
        dep = flag(row.get("deposit", row.get("depositEnable", row.get("canDeposit"))))
        wd = flag(row.get("withdraw", row.get("withdrawEnable", row.get("canDraw"))))
        fee = num(row.get("fee", row.get("withdrawFee", row.get("withdrawFeeRate", 0))))
        fee_asset = str(row.get("feeAssetCode") or row.get("feeCode") or row.get("feeCurrency") or symbol).upper()
        out.append({"chain":chain,"dep":dep,"wd":wd,"contract":find_network_token_address(row, chain) or find_contract(row),"fee":fee,"fee_asset":fee_asset,
                    "min_deposit":num(row.get("minDeposit",row.get("depositMin"))),
                    "min_withdraw":num(row.get("withdrawMin",row.get("minLimit"))),"fee_known":any(name in row for name in ("fee","withdrawFee","withdrawFeeRate"))})
    return out


def verify_network(exchange_id: str, currencies: dict, symbol: str, chain: str, direction: str,
                   dex_address: str, ask: float) -> dict | None:
    base_symbol, _ = split_multiplier(symbol)
    expected_contract = token_address(chain, dex_address)
    if not expected_contract:
        return None
    if exchange_id == "bingx":
        records = [BINGX_NETWORKS.get(symbol, {}).get(chain) or BINGX_NETWORKS.get(base_symbol, {}).get(chain)]
    else:
        currency = next((val for key, val in currencies.items()
                         if str(key).upper() in {symbol.upper(), base_symbol.upper()}), None)
        records = cex_network_records(currency, base_symbol) if isinstance(currency, dict) else []
        records = [row for row in records if row["chain"] == chain]

    matching = [
        row for row in records
        if row and token_address(chain, row.get("contract")) == expected_contract
    ]
    known_contracts = [
        token_address(chain, row.get("contract"))
        for row in records if row and token_address(chain, row.get("contract"))
    ]
    if not REQUIRE_CONFIRMED_NETWORK:
        # Contract identity can be cross-checked without claiming that the exchange
        # currently enables deposits or withdrawals for the selected network.
        if known_contracts and expected_contract not in known_contracts:
            return None
        row = matching[0] if matching else None
        fee_usd = UNKNOWN_CEX_WITHDRAW_FEE_USD if direction == "cex2dex" else 0.0
        if row and direction == "cex2dex":
            fee = num(row.get("fee"))
            asset = str(row.get("fee_asset") or base_symbol).upper()
            if fee > 0:
                if asset in {symbol.upper(), base_symbol.upper()}:
                    fee_usd = max(fee_usd, fee * ask)
                elif asset in QUOTES:
                    fee_usd = max(fee_usd, fee)
        return {
            "fee_usd": fee_usd,
            "match": bool(row),
            "network_confirmed": False,
            "deposit_open": flag(row.get("dep")) if row else None,
            "withdrawal_open": flag(row.get("wd")) if row else None,
        }

    for row in matching:
        enabled = row.get("dep") if direction == "dex2cex" else row.get("wd")
        if enabled is not True:
            continue
        fee_usd = 0.0
        fee = num(row.get("fee")) if direction == "cex2dex" else 0.0
        asset = str(row.get("fee_asset") or base_symbol).upper()
        if fee > 0:
            if asset in {symbol.upper(), base_symbol.upper()}:
                fee_usd = fee * ask
            elif asset in QUOTES:
                fee_usd = fee
            else:
                continue
        return {
            "fee_usd": fee_usd,
            "match": True,
            "network_confirmed": True,
            "deposit_open": flag(row.get("dep")),
            "withdrawal_open": flag(row.get("wd")),
            "min_deposit": num(row.get("min_deposit")),
            "min_withdraw": num(row.get("min_withdraw")),
        }
    return None

# -------------------- Contract identity from CoinGecko --------------------
CG_PLATFORM = {"binance-smart-chain":"bsc","base":"base","polygon-pos":"polygon","arbitrum-one":"arbitrum",
               "optimistic-ethereum":"optimism","avalanche":"avalanche","ethereum":"ethereum","linea":"linea"}
for chain,cfg in CHAIN_CONFIG.items():
    platform = str(cfg.get("coingecko_platform_id") or "").strip()
    if platform: CG_PLATFORM[platform] = chain
CG_INDEX: dict[tuple[str,str],list[tuple[str,str,str]]] = {}
CG_SYMBOLS: set[str] = set()
CG_READY = False

def load_coingecko() -> None:
    global CG_READY
    headers = {"User-Agent":"arb-alert/5.0"}
    key = os.getenv("COINGECKO_API_KEY", "").strip()
    if key: headers["x-cg-pro-api-key" if "pro-api.coingecko.com" in CG_BASE else "x-cg-demo-api-key"] = key
    for attempt in range(3):
        try:
            LIMITER_CG.wait()
            response = requests.get(f"{CG_BASE}/coins/list", params={"include_platform":"true"}, headers=headers, timeout=90)
            if response.status_code == 429: time.sleep(15*(attempt+1)); continue
            response.raise_for_status()
            for coin_data in response.json():
                symbol = str(coin_data.get("symbol") or "").upper()
                if symbol: CG_SYMBOLS.add(symbol)
                for platform,address in (coin_data.get("platforms") or {}).items():
                    chain = CG_PLATFORM.get(platform)
                    addr = token_address(chain, address) if chain else ""
                    if chain and addr:
                        CG_INDEX.setdefault((chain,addr),[]).append((str(coin_data.get("id") or ""),symbol,str(coin_data.get("name") or "")))
            CG_READY = True; print(f"CoinGecko contract records: {len(CG_INDEX)}"); return
        except Exception as exc: print(f"CoinGecko identity list failed ({type(exc).__name__})", file=sys.stderr)
    print("CoinGecko unavailable; contract-based alerts suppressed", file=sys.stderr)


def contract_is_verified(chain: str, address: str, symbol: str) -> bool:
    if not CG_READY: return False
    matches = CG_INDEX.get((chain,token_address(chain,address)),[])
    symbols = {row[1] for row in matches if row[1]}
    return symbol.upper() in symbols and len(symbols) == 1


# -------------------- Exchange market listing/delisting change monitor --------------------
def track_cex_market_changes(state: dict, exchanges: dict) -> tuple[list[str], list[str]]:
    """Detect spot additions immediately; require two consecutive missing snapshots for a delisting warning."""
    cache = state.get("cex_market_watch")
    if not isinstance(cache, dict):
        cache = {}
    missing_cache = state.get("cex_market_missing")
    if not isinstance(missing_cache, dict):
        missing_cache = {}
    new_symbols: set[str] = set()
    alerts: list[str] = []
    confirmed_removals = 0
    pending_removals = 0
    display = {"bingx":"BingX","binance":"Binance","bybit":"Bybit","okx":"OKX",
               "kucoin":"KuCoin","lbank":"LBank",
               "kraken":"Kraken","coinbase":"Coinbase"}
    for exchange_id, client in exchanges.items():
        markets = getattr(client, "markets", {}) or {}
        if not isinstance(markets, dict) or not markets:
            continue
        current = set()
        for market in markets.values():
            if not is_spot_market(market, str(market.get("symbol") or "")):
                continue
            if str(market.get("quote") or "").upper() not in QUOTES:
                continue
            base = _coincarp_symbol(market.get("base"))
            if base and base not in BLOCKLIST:
                current.add(base)

        # Age previously missing symbols only after another successful, non-empty
        # market snapshot. A temporary omission therefore cannot trigger a warning.
        pending_raw = missing_cache.get(exchange_id)
        pending = {
            _coincarp_symbol(symbol): max(1, int(num(count)))
            for symbol, count in pending_raw.items()
            if _coincarp_symbol(symbol)
        } if isinstance(pending_raw, dict) else {}
        name = display.get(exchange_id, exchange_id)
        for symbol in list(pending):
            if symbol in current:
                pending.pop(symbol, None)
                continue
            pending[symbol] += 1
            if pending[symbol] >= 2:
                alerts.append(
                    f"⚠️ اختفاء سوق Spot للرمز {symbol} من {name} في فحصين متتاليين ناجحين. "
                    "هذا لا يؤكد الشطب؛ قد يكون توقفاً مؤقتاً أو تغييراً في بيانات السوق. "
                    "لا تصنّفه مشطوباً إلا بعد مطابقة إعلان رسمي من المنصة."
                )
                pending.pop(symbol, None)
                confirmed_removals += 1

        previous_raw = cache.get(exchange_id)
        if isinstance(previous_raw, list):
            previous = {_coincarp_symbol(value) for value in previous_raw if _coincarp_symbol(value)}
            added, removed = current - previous, previous - current
            for symbol in sorted(added)[:30]:
                new_symbols.add(symbol)
                alerts.append(f"🆕 إدراج سوق فوري جديد: {symbol} على {name}. تمت إضافته للمراقبة.")
            for symbol in sorted(removed)[:30]:
                pending.setdefault(symbol, 1)
        pending_removals += len(pending)
        if pending:
            missing_cache[exchange_id] = pending
        else:
            missing_cache.pop(exchange_id, None)
        cache[exchange_id] = sorted(current)

    state["cex_market_watch"] = cache
    state["cex_market_missing"] = missing_cache
    print("CEX market changes:", json.dumps({
        "new_symbols":len(new_symbols),"alerts":len(alerts),
        "confirmed_removals":confirmed_removals,"pending_removals":pending_removals,
        "exchanges_checked":len(exchanges),
    }, sort_keys=True), flush=True)
    return sorted(new_symbols), alerts


# -------------------- BingX listing and delisting announcements --------------------
BINGX_ANNOUNCEMENT_TYPES = ("SpotListing", "InnovationListing", "Delisting")
BINGX_ANNOUNCEMENT_URL = f"{BINGX}/openApi/content/v1/announcement"


def _announcement_symbol_candidates(text: str) -> list[str]:
    """Extract conservative ticker candidates from official announcement text."""
    values = []
    for match in re.findall(r"\(([A-Za-z0-9]{2,20})\)", str(text or "")):
        symbol = _coincarp_symbol(match)
        if symbol and symbol not in BLOCKLIST and symbol not in values:
            values.append(symbol)
    return values


def fetch_bingx_announcements(state: dict) -> tuple[list[str], list[str]]:
    """Fetch public BingX spot listing/delisting notices; never calls trading APIs."""
    seen = state.get("bingx_announcement_seen")
    first_run = not isinstance(seen, list)
    known = {str(value) for value in seen} if isinstance(seen, list) else set()
    observed = set(known)
    alerts: list[str] = []
    listing_symbols: list[str] = []
    headers = {"User-Agent": "arb-alert/5.0", "X-SOURCE-KEY": "BX-AI-SKILL"}
    for category in BINGX_ANNOUNCEMENT_TYPES:
        try:
            LIMITER_COINCARP.wait()
            response = requests.get(
                BINGX_ANNOUNCEMENT_URL,
                params={"contentType": category, "language": "en-us", "page": 1, "pageSize": 10},
                headers=headers, timeout=20,
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or num(body.get("code")) != 0:
                raise ValueError("BingX announcement API returned an invalid response")
            data = body.get("data") or {}
            rows = data.get("list") if isinstance(data, dict) else []
            for row in rows or []:
                if not isinstance(row, dict):
                    continue
                title = str(row.get("title") or "").strip()
                content = str(row.get("content") or "").strip()
                url = str(row.get("url") or "").strip()
                published = str(row.get("releaseTime") or row.get("time") or "").strip()
                key = url or f"{category}:{title}:{published}"
                if not title or not key:
                    continue
                observed.add(key)
                if category in {"SpotListing", "InnovationListing"}:
                    for symbol in _announcement_symbol_candidates(title + " " + content):
                        if symbol not in listing_symbols:
                            listing_symbols.append(symbol)
                if not first_run and key not in known:
                    label = "إدراج عملة جديدة على BingX" if category in {"SpotListing", "InnovationListing"} else "إعلان شطب/إيقاف عملة على BingX"
                    message = f"📢 {label}\n{title}"
                    if published:
                        message += f"\n🕒 تاريخ الإعلان: {published}"
                    if url:
                        message += f"\n🔗 {url}"
                    message += "\n⚠️ هذا إشعار رسمي بالمعلومة المنشورة فقط؛ تحقق من الزوج وموعد بدء/إيقاف التداول قبل أي قرار."
                    alerts.append(message)
        except Exception as exc:
            print(f"BingX {category} announcements unavailable ({type(exc).__name__})", file=sys.stderr)
    state["bingx_announcement_seen"] = list(observed)[-500:]
    print("bingx_announcement_diagnostics:", json.dumps({
        "first_run_baseline": first_run, "tracked_categories": list(BINGX_ANNOUNCEMENT_TYPES),
        "known_items": len(observed), "new_alerts": len(alerts),
        "listing_symbols": len(listing_symbols),
    }, ensure_ascii=False, sort_keys=True), flush=True)
    return alerts, listing_symbols


# -------------------- CoinCarp supplemental discovery --------------------
COINCARP_TABLES = {"biggestGainers", "biggestLosers", "coinlistTable"}
COINCARP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _coincarp_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper().lstrip("$")
    valid = re.fullmatch(r"[A-Z0-9:._$-]{1,32}", symbol)
    return symbol if valid and re.search(r"[A-Z0-9]", symbol) else ""


class _CoinCarpListParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[str] = []
        self.rows: list[str] = []
        self.anchor: dict | None = None
        self.assets: list[dict] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "table":
            self.tables.append(str(values.get("id") or (self.tables[-1] if self.tables else "")))
        elif tag == "tr":
            self.rows.append(str(values.get("data-symbol") or ""))
        elif tag == "a" and self.tables and self.tables[-1] in COINCARP_TABLES and self.anchor is None:
            path = urlparse(str(values.get("href") or "")).path
            match = re.fullmatch(r"/currencies/([^/]+)/?", path)
            if match:
                self.anchor = {
                    "slug": match.group(1),
                    "url": urljoin("https://www.coincarp.com", path),
                    "title": str(values.get("title") or ""),
                    "table": self.tables[-1],
                    "text": [],
                }

    def handle_data(self, data: str) -> None:
        if self.anchor is not None and data.strip():
            self.anchor["text"].append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.anchor is not None:
            row_symbol = self.rows[-1] if self.rows else ""
            text = " ".join(self.anchor["text"])
            # Category rows expose data-symbol; gainers/losers rows expose the ticker
            # in the asset link's title. The visible rank+symbol is a fallback.
            symbol = _coincarp_symbol(row_symbol) or _coincarp_symbol(self.anchor["title"])
            if not symbol:
                match = re.search(r"\b\d+\s+([A-Z0-9][A-Z0-9._$-]{0,19})\s*$", text)
                if match:
                    symbol = _coincarp_symbol(match.group(1))
                elif text and text.split()[-1].isupper():
                    symbol = _coincarp_symbol(text.split()[-1])
            name = self.anchor["title"] or re.sub(r"\s+\d+\s+[^\s]+\s*$", "", text).strip()
            self.assets.append({
                "slug": self.anchor["slug"], "url": self.anchor["url"], "symbol": symbol,
                "name": name, "lookup_symbol": not bool(symbol),
            })
            self.anchor = None
        elif tag == "tr" and self.rows:
            self.rows.pop()
        elif tag == "table" and self.tables:
            self.tables.pop()


def parse_coincarp_page_count(document: str) -> int:
    """Return the last numbered CoinCarp page linked by a paginated listing."""
    page_numbers = [int(value) for value in re.findall(
        r'(?:/category/memes)?/pn_(\d+)\.html', document or "", re.I
    )]
    # CoinCarp currently renders 100 assets per page and exposes the last page
    # in its pagination. Keep a defensive ceiling against malformed markup.
    return max(1, min(500, max(page_numbers, default=1)))


def coincarp_page_batch(page_count: int, cursor: int, limit: int) -> tuple[list[int], int]:
    """Return a bounded circular page batch and the next page cursor."""
    count = max(1, int(page_count))
    start = min(count, max(1, int(cursor)))
    batch_size = min(count, max(1, int(limit)))
    pages = [((start - 1 + offset) % count) + 1 for offset in range(batch_size)]
    next_cursor = ((start - 1 + batch_size) % count) + 1
    return pages, next_cursor


def parse_coincarp_list_html(document: str) -> list[dict]:
    parser = _CoinCarpListParser()
    parser.feed(document or "")
    deduped: dict[str, dict] = {}
    for item in parser.assets:
        existing = deduped.get(item["slug"])
        if existing is None:
            deduped[item["slug"]] = item
        else:
            if item["symbol"] and not existing["symbol"]:
                existing["symbol"] = item["symbol"]
            existing["lookup_symbol"] = existing["lookup_symbol"] or item["lookup_symbol"]
            if not existing["name"]:
                existing["name"] = item["name"]
    return list(deduped.values())


class _CoinCarpDetailParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.contract_anchor: dict | None = None
        self.pending_chain: str | None = None
        self.symbol_capture = False
        self.symbol_parts: list[str] = []
        self.title_capture = False
        self.title_parts: list[str] = []
        self.contracts: list[dict] = []

    def _add_contract(self, chain: str | None, raw_address: str) -> None:
        address = token_address(chain, raw_address) if chain else ""
        if chain and address:
            self.contracts.append({"chain": chain, "address": address})

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = set(str(values.get("class") or "").split())
        if tag == "title":
            self.title_capture = True
        if tag == "small" and "nameSymbol" in classes:
            self.symbol_capture = True
        if tag == "a" and "contracts-link" in classes:
            self.contract_anchor = {"text": [], "address": ""}
        address = str(values.get("data-copy-text") or "").strip()
        if address and self.contract_anchor is not None:
            self.contract_anchor["address"] = address
        elif address and self.pending_chain:
            self._add_contract(self.pending_chain, address)
            self.pending_chain = None

    def handle_data(self, data: str) -> None:
        if self.title_capture and data.strip():
            self.title_parts.append(data.strip())
        if self.symbol_capture and data.strip():
            self.symbol_parts.append(data.strip())
        if self.contract_anchor is not None and data.strip():
            self.contract_anchor["text"].append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.title_capture = False
        elif tag == "small":
            self.symbol_capture = False
        elif tag == "a" and self.contract_anchor is not None:
            text = " ".join(self.contract_anchor["text"])
            label = text.split(":", 1)[0].strip()
            chain = net_to_chain(label)
            if self.contract_anchor["address"]:
                self._add_contract(chain, self.contract_anchor["address"])
                self.pending_chain = None
            elif chain:
                # CoinCarp sometimes renders the copy-button as a sibling span.
                self.pending_chain = chain
            self.contract_anchor = None


def parse_coincarp_detail_html(document: str) -> dict:
    parser = _CoinCarpDetailParser()
    parser.feed(document or "")
    contracts = {(row["chain"], row["address"]): row for row in parser.contracts}
    symbol = _coincarp_symbol("".join(parser.symbol_parts))
    if not symbol:
        title = " ".join(parser.title_parts)
        match = re.search(r"\bLive\s+([A-Za-z0-9:._$-]{1,32})\s+price\b", title, re.I)
        if match:
            symbol = _coincarp_symbol(match.group(1))
    return {"symbol": symbol, "contracts": list(contracts.values())}


def fetch_coincarp_html(url: str) -> str:
    LIMITER_COINCARP.wait()
    response = requests.get(url, headers=COINCARP_HEADERS, timeout=20)
    response.raise_for_status()
    if "attention required" in response.text[:5000].lower() or "you have been blocked" in response.text[:5000].lower():
        raise RuntimeError("CoinCarp returned a bot-protection page")
    return response.text


def load_coincarp(state: dict, cex_symbols: set[str]) -> tuple[set[str], dict[str, dict[str, list[str]]]]:
    """Supplement DEX discovery with CoinCarp listings and relevant asset contracts.

    CoinCarp's own list membership is the only discovery criterion here. In
    particular, no CoinCarp-reported price, volume, liquidity, age, or transaction
    count is applied as a scanner threshold; route and identity checks stay downstream.
    """
    if not COINCARP_ENABLED:
        return set(), {}
    now = time.time()
    cache = state.get("coincarp_cache")
    if not isinstance(cache, dict):
        cache = {}
    old_assets = cache.get("assets") if isinstance(cache.get("assets"), list) else []
    details = cache.get("details") if isinstance(cache.get("details"), dict) else {}
    fetched_at = num(cache.get("fetched_at"))
    if not old_assets or now - fetched_at >= COINCARP_CACHE_TTL:
        fresh: dict[str, dict] = {}
        successful_pages = 0
        expected_pages = 0
        meme_next_cursor: int | None = None
        ranking_next_cursor: int | None = None
        for url in COINCARP_LIST_PAGES:
            try:
                first_html = fetch_coincarp_html(url)
                page_urls = [url]
                if url.rstrip("/") == "https://www.coincarp.com/category/memes":
                    page_count = parse_coincarp_page_count(first_html)
                    cursor = int(num(cache.get("meme_page_cursor")) or 1)
                    pages, meme_next_cursor = coincarp_page_batch(
                        page_count, cursor, COINCARP_MAX_LIST_PAGES
                    )
                    page_urls = [
                        url if page == 1 else f"https://www.coincarp.com/category/memes/pn_{page}.html"
                        for page in pages
                    ]
                    print(
                        f"CoinCarp meme pagination: {page_count} total; "
                        f"batch={pages[0]}-{pages[-1]} ({len(pages)} pages)",
                        file=sys.stderr,
                    )
                elif url.rstrip("/") == "https://www.coincarp.com":
                    # Crawl the complete CoinCarp ranking in bounded rotating batches.
                    # No price/volume/market-cap field is required to retain a listing.
                    page_count = parse_coincarp_page_count(first_html)
                    cursor = int(num(cache.get("ranking_page_cursor")) or 1)
                    pages, ranking_next_cursor = coincarp_page_batch(
                        page_count, cursor, COINCARP_RANKING_PAGES_PER_RUN
                    )
                    page_urls = [
                        url if page == 1 else f"https://www.coincarp.com/pn_{page}.html"
                        for page in pages
                    ]
                    print(
                        f"CoinCarp full ranking pagination: {page_count} total; "
                        f"batch={pages[0]}-{pages[-1]} ({len(pages)} pages)",
                        file=sys.stderr,
                    )
                expected_pages += len(page_urls)
                for page_url in page_urls:
                    try:
                        document = first_html if page_url == url else fetch_coincarp_html(page_url)
                        records = parse_coincarp_list_html(document)
                        if records:
                            successful_pages += 1
                            for item in records:
                                fresh[item["slug"]] = item
                        else:
                            print(f"CoinCarp list had no parseable assets: {page_url}", file=sys.stderr)
                    except Exception as exc:
                        print(f"CoinCarp list page unavailable ({type(exc).__name__}): {page_url}", file=sys.stderr)
            except Exception as exc:
                print(f"CoinCarp list unavailable ({type(exc).__name__})", file=sys.stderr)
        if fresh:
            merged = {
                str(item.get("slug")): item
                for item in old_assets if isinstance(item, dict) and item.get("slug")
            }
            for slug, item in fresh.items():
                previous = merged.get(slug)
                if previous and previous.get("symbol") and not item.get("symbol"):
                    item["symbol"] = previous["symbol"]
                merged[slug] = item
            cache["assets"] = list(merged.values())
            if expected_pages > 0 and successful_pages == expected_pages:
                if meme_next_cursor is not None:
                    cache["meme_page_cursor"] = meme_next_cursor
                if ranking_next_cursor is not None:
                    cache["ranking_page_cursor"] = ranking_next_cursor
                # Mark the cache cycle complete only after each paginated source wraps.
                meme_done = meme_next_cursor is None or meme_next_cursor == 1
                ranking_done = ranking_next_cursor is None or ranking_next_cursor == 1
                if meme_done and ranking_done:
                    cache["fetched_at"] = now
            cache["details"] = details
        elif old_assets:
            print("CoinCarp unavailable; using cached discovery listings", file=sys.stderr)

    assets = [item for item in cache.get("assets", []) if isinstance(item, dict)]
    cex_symbols = {_coincarp_symbol(symbol) for symbol in cex_symbols}
    cex_symbols.discard("")
    details = cache.get("details") if isinstance(cache.get("details"), dict) else {}
    detail_requests = 0
    detail_cursor = str(cache.get("detail_cursor") or "")
    cursor_index = next((i for i, row in enumerate(assets) if str(row.get("slug") or "") == detail_cursor), -1)
    ordered_assets = assets[cursor_index + 1:] + assets[:cursor_index + 1] if cursor_index >= 0 else assets
    last_detail_slug = detail_cursor
    deferred_detail_candidates = 0
    for item in ordered_assets:
        slug = str(item.get("slug") or "")
        if not slug or not item.get("url"):
            continue
        cached = details.get(slug)
        symbol = _coincarp_symbol(item.get("symbol"))
        if not symbol and isinstance(cached, dict):
            symbol = _coincarp_symbol(cached.get("symbol"))
            if symbol:
                item["symbol"] = symbol
        candidate = symbol in cex_symbols and symbol in CG_SYMBOLS
        success_fresh = isinstance(cached, dict) and cached.get("ok", True) and now - num(cached.get("fetched_at")) < COINCARP_DETAIL_TTL
        failed_recently = isinstance(cached, dict) and cached.get("ok") is False and now - num(cached.get("attempted_at")) < max(COINCARP_CACHE_TTL, 3600)
        lookup_symbol = bool(item.get("lookup_symbol")) or not symbol
        # Resolve CoinCarp contracts for every CoinGecko-identified asset, not
        # only symbols already listed on a CEX. This is essential for watch-only
        # assets with no price, volume, market cap, or current CEX market.
        identity_candidate = bool(symbol and symbol in CG_SYMBOLS)
        if success_fresh or failed_recently or (symbol and not candidate and not identity_candidate and not lookup_symbol):
            continue
        if detail_requests >= COINCARP_MAX_DETAIL_FETCHES:
            deferred_detail_candidates += 1
            continue
        try:
            result = parse_coincarp_detail_html(fetch_coincarp_html(str(item["url"])))
            detail_requests += 1
            last_detail_slug = slug
            resolved_symbol = result["symbol"] or symbol
            if resolved_symbol:
                item["symbol"] = resolved_symbol
            details[slug] = {"ok": True, "fetched_at": now, "symbol": resolved_symbol, "contracts": result["contracts"]}
        except Exception as exc:
            detail_requests += 1
            last_detail_slug = slug
            details[slug] = {"ok": False, "attempted_at": now, "symbol": symbol, "contracts": (cached or {}).get("contracts", [])}
            print(f"CoinCarp asset details unavailable for {slug} ({type(exc).__name__})", file=sys.stderr)

    if last_detail_slug:
        cache["detail_cursor"] = last_detail_slug
    source_symbols = {_coincarp_symbol(item.get("symbol")) for item in assets}
    source_symbols.discard("")
    cache["assets"] = assets
    detail_candidates = {
        str(item.get("slug")): item for item in assets
        if _coincarp_symbol(item.get("symbol")) in CG_SYMBOLS
        and item.get("slug")
    }
    addresses: dict[str, dict[str, list[str]]] = {}
    for slug, item in detail_candidates.items():
        cached = details.get(slug) or {}
        symbol = _coincarp_symbol(item.get("symbol"))
        for row in cached.get("contracts", []) if isinstance(cached, dict) else []:
            if not isinstance(row, dict):
                continue
            chain = str(row.get("chain") or "")
            address = token_address(chain, row.get("address")) if chain else ""
            if not address:
                continue
            values = addresses.setdefault(symbol, {}).setdefault(chain, [])
            if address not in values:
                values.append(address)

    cache["details"] = details
    state["coincarp_cache"] = cache
    cex_matched_assets = sum(1 for item in assets if _coincarp_symbol(item.get("symbol")) in cex_symbols)
    watch_only_assets = len(source_symbols - cex_symbols)
    print(f"CoinCarp discovery symbols={len(source_symbols)} watch-only={watch_only_assets} CEX-matched={cex_matched_assets} CoinGecko-identified detail candidates={len(detail_candidates)} detail pages fetched={detail_requests} detail candidates deferred={deferred_detail_candidates} contracts={sum(len(v) for chains in addresses.values() for v in chains.values())}")
    return source_symbols, addresses


# -------------------- Multi-source DEX token discovery --------------------
def load_dexscreener_discovery(state: dict) -> set[str]:
    """Use public profile/boost feeds as discovery hints, never as trade proof."""
    cache = state.get("dexscreener_discovery")
    if not isinstance(cache, dict):
        cache = {}
    now = time.time()
    if now - num(cache.get("fetched_at")) < DEXS_DISCOVERY_CACHE_TTL:
        return {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}

    chain_ids = {
        str(cfg.get("dex_chain_id", chain)).lower(): chain
        for chain, cfg in CHAIN_CONFIG.items() if chain in CHAINS
    }
    addresses: dict[str, set[str]] = {}
    feed_items = 0
    for url in DEXS_DISCOVERY_FEEDS:
        try:
            LIMITER_DEX_DISCOVERY.wait()
            response = requests.get(url, headers={"User-Agent": "arb-alert/5.0"}, timeout=20)
            response.raise_for_status()
            rows = response.json()
            if isinstance(rows, dict):
                rows = rows.get("data") or rows.get("tokens") or []
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                chain_id = str(row.get("chainId") or "").lower()
                chain = chain_ids.get(chain_id)
                address = token_address(chain, row.get("tokenAddress")) if chain else ""
                if address:
                    addresses.setdefault(chain, set()).add(address)
                    feed_items += 1
        except Exception as exc:
            print(f"DexScreener discovery feed unavailable ({type(exc).__name__}): {url}", file=sys.stderr)

    symbols: set[str] = set()
    resolved_tokens = 0
    for chain, values in addresses.items():
        chain_id = str(CHAIN_CONFIG[chain].get("dex_chain_id", chain)).lower()
        ordered = sorted(values)
        for offset in range(0, len(ordered), 30):
            batch = ordered[offset:offset + 30]
            try:
                LIMITER_DEX.wait()
                response = requests.get(
                    f"https://api.dexscreener.com/tokens/v1/{chain_id}/" + ",".join(batch),
                    headers={"User-Agent": "arb-alert/5.0"}, timeout=25,
                )
                response.raise_for_status()
                pairs = response.json()
                if isinstance(pairs, dict):
                    pairs = pairs.get("pairs") or []
                for pair in pairs if isinstance(pairs, list) else []:
                    if not isinstance(pair, dict):
                        continue
                    base = pair.get("baseToken") or {}
                    address = token_address(chain, base.get("address"))
                    if address not in set(batch):
                        continue
                    symbol = _coincarp_symbol(base.get("symbol"))
                    if symbol and symbol not in BLOCKLIST:
                        symbols.add(symbol)
                        resolved_tokens += 1
            except Exception as exc:
                print(f"DexScreener token batch unavailable on {chain} ({type(exc).__name__})", file=sys.stderr)

    if symbols:
        cache = {
            "fetched_at": now, "symbols": sorted(symbols),
            "feed_token_addresses": sum(len(values) for values in addresses.values()),
            "resolved_tokens": resolved_tokens,
        }
        state["dexscreener_discovery"] = cache
    elif cache.get("symbols"):
        state["dexscreener_discovery"] = cache
        symbols = {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
    else:
        state["dexscreener_discovery"] = {
            "fetched_at": now, "symbols": [],
            "feed_token_addresses": sum(len(values) for values in addresses.values()),
            "resolved_tokens": 0,
        }
    print("DexScreener discovery:", json.dumps({
        "feeds": len(DEXS_DISCOVERY_FEEDS), "feed_items": feed_items,
        "unique_addresses": sum(len(values) for values in addresses.values()),
        "resolved_tokens": resolved_tokens, "symbols": len(symbols),
    }, sort_keys=True), flush=True)
    return symbols


# -------------------- GeckoTerminal trending and new-pool discovery --------------------
def load_geckoterminal_discovery(state: dict) -> set[str]:
    """Rotate through public trending/new-pool pages; only supported chains enter watchlists."""
    cache = state.get("geckoterminal_discovery")
    if not isinstance(cache, dict):
        cache = {}
    now = time.time()
    if now - num(cache.get("fetched_at")) < GECKOTERMINAL_CACHE_TTL:
        return {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}

    page = max(1, min(10, int(num(cache.get("next_page")) or 1)))
    symbols: set[str] = set()
    included_count = 0
    supported = [chain for chain in CHAINS if chain in set(GECKOTERMINAL_NETWORKS.values())]
    previous_chain = str(cache.get("next_chain") or "")
    if previous_chain in supported:
        network_chain = supported[(supported.index(previous_chain) + 1) % len(supported)]
    else:
        network_chain = supported[0] if supported else ""
    gecko_network_id = next((key for key, value in GECKOTERMINAL_NETWORKS.items() if value == network_chain), "")
    endpoints = ["networks/trending_pools", "networks/new_pools"]
    if gecko_network_id:
        endpoints.append(f"networks/{gecko_network_id}/new_pools")
    for endpoint in endpoints:
        try:
            LIMITER_GECKOTERMINAL.wait()
            response = requests.get(
                f"{GECKOTERMINAL_BASE}/{endpoint}",
                params={"include": "base_token", "page": page},
                headers={"Accept": "application/json;version=20230302", "User-Agent": "arb-alert/5.0"},
                timeout=25,
            )
            response.raise_for_status()
            body = response.json()
            included = body.get("included", []) if isinstance(body, dict) else []
            for item in included if isinstance(included, list) else []:
                if not isinstance(item, dict) or item.get("type") != "token":
                    continue
                token_id = str(item.get("id") or "")
                network_id, separator, address = token_id.partition("_")
                chain = GECKOTERMINAL_NETWORKS.get(network_id.lower()) if separator else None
                if not chain or chain not in CHAINS or not token_address(chain, address):
                    continue
                attributes = item.get("attributes") or {}
                symbol = _coincarp_symbol(attributes.get("symbol"))
                if symbol and symbol not in BLOCKLIST:
                    symbols.add(symbol)
                    included_count += 1
        except Exception as exc:
            print(f"GeckoTerminal {endpoint} unavailable ({type(exc).__name__})", file=sys.stderr)

    if symbols:
        state["geckoterminal_discovery"] = {
            "fetched_at": now, "symbols": sorted(symbols),
            "next_page": 1 if page >= 10 else page + 1,
            "next_chain": network_chain,
            "included_tokens": included_count,
        }
    elif cache.get("symbols"):
        state["geckoterminal_discovery"] = cache
        symbols = {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
    else:
        state["geckoterminal_discovery"] = {
            "fetched_at": now, "symbols": [],
            "next_page": 1 if page >= 10 else page + 1,
            "next_chain": network_chain,
            "included_tokens": 0,
        }
    print("GeckoTerminal discovery:", json.dumps({
        "page": page, "chain": network_chain, "included_tokens": included_count, "symbols": len(symbols),
    }, sort_keys=True), flush=True)
    return symbols


# -------------------- Optional Genesis Arbitrage API --------------------
def load_genesis_discovery(state: dict) -> set[str]:
    """Import Genesis CEX/DEX candidates as watch-only symbols; internal checks remain mandatory."""
    if not GENESIS_API_KEY:
        return set()
    cache = state.get("genesis_discovery")
    if not isinstance(cache, dict):
        cache = {}
    now = time.time()
    if now - num(cache.get("fetched_at")) < GENESIS_CACHE_TTL:
        return {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
    symbols: set[str] = set()
    saved_rows: list[dict] = []
    rejected_gate = 0
    endpoints = ["/arbitrage/spot-spot"]
    if GENESIS_DEX_ENABLED:
        endpoints.append("/arbitrage/dex-spot")
    for endpoint in endpoints:
        try:
            LIMITER_GENESIS.wait()
            response = requests.get(
                f"{GENESIS_API_BASE}{endpoint}",
                headers={"X-API-Key": GENESIS_API_KEY, "Accept": "application/json",
                         "Accept-Encoding": "gzip", "User-Agent": "arb-alert/5.0"},
                timeout=20,
            )
            if response.status_code == 403:
                print(f"Genesis API {endpoint}: plan does not include this dataset (403)", file=sys.stderr)
                continue
            if response.status_code in (429, 503):
                print(f"Genesis API {endpoint}: rate/service limit HTTP {response.status_code}", file=sys.stderr)
                continue
            response.raise_for_status()
            found, rows, rejected = parse_genesis_rows(response.json())
            symbols.update(_coincarp_symbol(value) for value in found if _coincarp_symbol(value))
            saved_rows.extend(rows[:100])
            rejected_gate += rejected
        except Exception as exc:
            print(f"Genesis API {endpoint} unavailable ({type(exc).__name__})", file=sys.stderr)
    state["genesis_discovery"] = {
        "fetched_at": now, "symbols": sorted(symbols),
        "signals": saved_rows[:200], "gate_rows_rejected": rejected_gate,
    }
    print("Genesis API:", json.dumps({
        "configured": True, "symbols": len(symbols), "rows": len(saved_rows),
        "gate_rows_rejected": rejected_gate, "endpoints": endpoints,
    }, sort_keys=True), flush=True)
    return symbols


# -------------------- Optional ArbitrageScanner opportunity API --------------------
def load_arbitragescanner_discovery(state: dict) -> set[str]:
    """Import paid screener candidates as watch-only symbols; never trust them as trade proof."""
    if not ARBITRAGESCANNER_KEY:
        return set()
    cache = state.get("arbitragescanner_discovery")
    if not isinstance(cache, dict):
        cache = {}
    now = time.time()
    if now - num(cache.get("fetched_at")) < ARBITRAGESCANNER_CACHE_TTL:
        return {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
    symbols: set[str] = set()
    signals: list[dict] = []
    try:
        LIMITER_ARBITRAGESCANNER.wait()
        response = requests.get(
            f"{ARBITRAGESCANNER_BASE}/opportunities",
            params={
                "strategy":"spot-spot", "limit":10, "quote":"USDT",
                "minEntryUsd":50, "maxAgeMs":15000, "requireTransfer":"true",
                "uniqueAsset":"true", "sort":"afterWithdraw", "profit":"afterWithdraw",
            },
            headers={"X-API-KEY":ARBITRAGESCANNER_KEY, "Accept":"application/json",
                     "User-Agent":"arb-alert/5.0"},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        def walk(value: Any) -> None:
            if isinstance(value, list):
                for item in value:
                    walk(item)
            elif isinstance(value, dict):
                asset = _coincarp_symbol(value.get("asset"))
                buy, sell = value.get("buy"), value.get("sell")
                if asset and isinstance(buy, dict) and isinstance(sell, dict):
                    symbols.add(asset)
                    signals.append({
                        "asset":asset, "strategy":str(value.get("strategy") or ""),
                        "net_spread_pct":num(value.get("netSpreadPct")),
                        "entry_usd":num(value.get("entryNotionalNet") or value.get("bestEntryCost")),
                        "open_for_ms":int(num(value.get("openForMs"))),
                        "computed_ms":int(num(value.get("computedMs"))),
                    })
                for child in value.values():
                    if isinstance(child, (dict, list)):
                        walk(child)
        walk(payload)
        state["arbitragescanner_discovery"] = {
            "fetched_at":now, "symbols":sorted(symbols), "signals":signals[:20],
            "signal_count":len(signals),
        }
    except Exception as exc:
        print(f"ArbitrageScanner API unavailable ({type(exc).__name__})", file=sys.stderr)
        if cache.get("symbols"):
            symbols = {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
        else:
            state["arbitragescanner_discovery"] = {"fetched_at":now,"symbols":[],"signals":[],"signal_count":0}
    print("ArbitrageScanner API:", json.dumps({
        "configured":True,"symbols":len(symbols),"signals":len(signals),
    }, sort_keys=True), flush=True)
    return symbols


# -------------------- Optional Birdeye trending-token discovery --------------------
def load_birdeye_discovery(state: dict) -> set[str]:
    """Use a configured Birdeye key for one rotating chain feed per scan."""
    if not BIRDEYE_KEY:
        return set()
    cache = state.get("birdeye_discovery")
    if not isinstance(cache, dict):
        cache = {}
    now = time.time()
    if now - num(cache.get("fetched_at")) < BIRDEYE_CACHE_TTL:
        return {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
    supported = [chain for chain in CHAINS if chain in BIRDEYE_CHAIN_IDS]
    if not supported:
        return set()
    previous = str(cache.get("last_chain") or "")
    chain = supported[(supported.index(previous) + 1) % len(supported)] if previous in supported else supported[0]
    symbols: set[str] = set()
    token_count = 0
    try:
        LIMITER_BIRDEYE.wait()
        response = requests.get(
            f"{BIRDEYE_BASE}/defi/token_trending",
            params={"sort_by":"rank","sort_type":"asc","offset":0,"limit":20},
            headers={"X-API-KEY": BIRDEYE_KEY, "x-chain": BIRDEYE_CHAIN_IDS[chain], "Accept":"application/json", "User-Agent":"arb-alert/5.0"},
            timeout=20,
        )
        response.raise_for_status()
        body = response.json()
        data = body.get("data", {}) if isinstance(body, dict) else {}
        tokens = data.get("tokens", []) if isinstance(data, dict) else []
        for item in tokens if isinstance(tokens, list) else []:
            if not isinstance(item, dict):
                continue
            address = token_address(chain, item.get("address"))
            symbol = _coincarp_symbol(item.get("symbol"))
            if address and symbol and symbol not in BLOCKLIST:
                symbols.add(symbol)
                token_count += 1
        state["birdeye_discovery"] = {"fetched_at":now,"last_chain":chain,"symbols":sorted(symbols),"token_count":token_count}
    except Exception as exc:
        print(f"Birdeye discovery unavailable on {chain} ({type(exc).__name__})", file=sys.stderr)
        if cache.get("symbols"):
            symbols = {_coincarp_symbol(value) for value in cache.get("symbols", []) if _coincarp_symbol(value)}
        else:
            state["birdeye_discovery"] = {"fetched_at":now,"last_chain":chain,"symbols":[],"token_count":0}
    print("Birdeye discovery:", json.dumps({"chain":chain,"tokens":token_count,"symbols":len(symbols),"configured":True}, sort_keys=True), flush=True)
    return symbols

# -------------------- DexScreener pool discovery --------------------
def dex_pools(symbol: str) -> dict[str,dict]:
    symbol = symbol.strip().upper()
    if len(symbol) < 2:
        print(f"DexScreener search skipped {symbol}: query is shorter than 2 characters")
        return {}
    data = None
    for attempt in range(3):
        LIMITER_DEX.wait()
        try:
            response = requests.get(DEXS_SEARCH,params={"q":symbol},headers={"User-Agent":"arb-alert/5.0"},timeout=25)
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 2: raise
            time.sleep(2 ** (attempt + 1)); continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 2: raise RuntimeError(f"DexScreener HTTP {response.status_code} after retries")
            try: delay = float(response.headers.get("Retry-After", ""))
            except (TypeError, ValueError): delay = 4 * (attempt + 1)
            time.sleep(min(20, max(1, delay))); continue
        response.raise_for_status(); data = response.json(); break
    if data is None: raise RuntimeError("DexScreener retries exhausted")
    by_chain: dict[str,dict[str,dict]] = {}
    for pair in data.get("pairs") or []:
        dex_chain = str(pair.get("chainId") or "").lower()
        chain = next((c for c,cfg in CHAIN_CONFIG.items() if str(cfg.get("dex_chain_id",c)).lower()==dex_chain),None)
        if chain not in CHAINS: continue
        token = pair.get("baseToken") or {}
        if str(token.get("symbol") or "").upper() != symbol.upper(): continue
        address, price = token_address(chain, token.get("address")), num(pair.get("priceUsd"))
        liq = num((pair.get("liquidity") or {}).get("usd"))
        # A missing/zero reported pool liquidity figure is not an execution test.
        # A verified identity and a profitable executable aggregator quote remain mandatory.
        if not address or price<=0: continue
        tx = (pair.get("txns") or {}).get("h24") or {}; created = num(pair.get("pairCreatedAt"))
        record = {"price":price,"liq":liq,"vol":num((pair.get("volume") or {}).get("h24")),
                  "txn":num(tx.get("buys"))+num(tx.get("sells")),
                  "age_h":max(0,(time.time()*1000-created)/3.6e6) if created else 0,
                  "dex":str(pair.get("dexId") or ""),"url":str(pair.get("url") or ""),"addr":address}
        group=by_chain.setdefault(chain,{})
        if address not in group or liq>group[address]["liq"]: group[address]=record
    out={}
    for chain,records in by_chain.items():
        ranked=sorted(records.values(),key=lambda r:(not contract_is_verified(chain,r["addr"],symbol),-r["liq"]))
        best=ranked[0]; verified=[r for r in ranked if contract_is_verified(chain,r["addr"],symbol)]
        best["ambiguous"] = len(verified)>1 and verified[1]["liq"]>=max(AMBIG_MIN_LIQ,.25*verified[0]["liq"])
        out[chain]=best
    return out


def pool_tier(pool: dict) -> str | None:
    if MEME_MODE:
        if pool["liq"]>=MEME_MIN_LIQ and pool["vol"]>=MEME_MIN_VOL and pool["txn"]>=MEME_MIN_TXNS and pool["age_h"]>=MEME_MIN_AGE_H: return "risky"
        return None
    if pool["liq"]>=MIN_LIQ and pool["age_h"]>=MIN_AGE_H: return "normal"
    return None


def profit_threshold(risky: bool) -> float:
    return MEME_MIN_NET if risky else MIN_NET


def execution_slippage(risky: bool) -> float:
    return SLIPPAGE+(MEME_SLIPPAGE if risky else 0)


def estimate_net(direction: str, ex: str, bid: float, ask: float, dex_price: float, liq: float,
                 risky: bool, costs: float) -> float:
    if TRADE_SIZE<=0: return -100
    # Preliminary screen only: reported liquidity may be absent, stale, or describe
    # one pool while Kyber routes over several. The final quote prices real impact.
    slip=execution_slippage(risky)/100
    fee=cex_fee_pct(ex)/100
    if direction=="dex2cex": gross=bid*(1-fee)/(dex_price*(1+slip)*(1+DEX_FEE/100))-1
    else: gross=dex_price*(1-slip)*(1-DEX_FEE/100)/(ask*(1+fee))-1
    return gross*100-costs/TRADE_SIZE*100


# -------------------- BSC token security (GoPlus, read-only) --------------------
def get_goplus_security(chain: str, address: str) -> dict:
    """Fetch/cache GoPlus security metadata. Unknown data is never interpreted as clean."""
    if not GOPLUS_ENABLED or chain != "bsc":
        return {"known": True, "blocked": False, "buy_tax": 0.0, "sell_tax": 0.0}
    normalized = contract(address)
    if not normalized:
        return {"known": False, "blocked": True, "reason": "invalid_contract"}
    key = normalized.lower()
    cached = GOPLUS_SECURITY_CACHE.get(key)
    now = time.time()
    if cached and now - cached[0] < GOPLUS_CACHE_TTL:
        return cached[1]
    result = {"known": False, "blocked": True, "reason": "provider_unavailable"}
    try:
        LIMITER_GOPLUS.wait()
        response = requests.get(
            f"https://api.gopluslabs.io/api/v1/token_security/56",
            params={"contract_addresses": normalized},
            headers={**{"Accept": "application/json", "User-Agent": "arb-alert/5.0"},
                     **({"Authorization": GOPLUS_ACCESS_TOKEN} if GOPLUS_ACCESS_TOKEN else {})},
            timeout=8,
        )
        response.raise_for_status()
        result = parse_goplus_security(response.json(), normalized)
        if result.get("known") and (
            result.get("buy_tax", 1.0) * 100 > GOPLUS_MAX_TAX_PCT
            or result.get("sell_tax", 1.0) * 100 > GOPLUS_MAX_TAX_PCT
        ):
            result = {**result, "blocked": True, "reason": "tax_above_configured_limit"}
    except Exception as exc:
        print(f"GoPlus BSC security unavailable ({type(exc).__name__})", file=sys.stderr)
    GOPLUS_SECURITY_CACHE[key] = (now, result)
    return result


# -------------------- Honeypot.is cross-check (read-only) --------------------
HONEYPOT_CHAIN_IDS = {"ethereum": 1, "bsc": 56, "base": 8453}

def get_honeypot_security(chain: str, address: str) -> dict:
    """Independent buy/sell simulation check; inconclusive responses fail closed."""
    chain_id = HONEYPOT_CHAIN_IDS.get(chain)
    normalized = contract(address)
    if not HONEYPOT_ENABLED or chain_id is None:
        return {"known": True, "blocked": False, "skipped": True}
    if not normalized:
        return {"known": False, "blocked": True, "reason": "invalid_contract"}
    key = (normalized.lower(), chain_id)
    cached = HONEYPOT_SECURITY_CACHE.get(key)
    now = time.time()
    if cached and now - cached[0] < HONEYPOT_CACHE_TTL:
        return cached[1]
    result = {"known": False, "blocked": True, "reason": "provider_unavailable"}
    try:
        LIMITER_GOPLUS.wait()
        headers = {"Accept": "application/json", "User-Agent": "arb-alert/5.0"}
        if HONEYPOT_API_KEY:
            headers["X-API-KEY"] = HONEYPOT_API_KEY
        response = requests.get(
            "https://api.honeypot.is/v2/IsHoneypot",
            params={"address": normalized, "chainID": chain_id},
            headers=headers, timeout=10,
        )
        response.raise_for_status()
        result = parse_honeypot_result(response.json(), HONEYPOT_MAX_TAX_PCT)
    except Exception as exc:
        print(f"Honeypot.is check unavailable ({type(exc).__name__})", file=sys.stderr)
    HONEYPOT_SECURITY_CACHE[key] = (now, result)
    return result


# -------------------- TokenSniffer optional paid risk cross-check --------------------
TOKEN_SNIFFER_CHAIN_IDS = {
    "ethereum": 1, "bsc": 56, "base": 8453, "polygon": 137,
    "arbitrum": 42161, "avalanche": 43114,
}

def get_tokensniffer_security(chain: str, address: str) -> dict:
    """Use TokenSniffer only when a paid API key is configured; unknown data fails closed."""
    chain_id = TOKEN_SNIFFER_CHAIN_IDS.get(chain)
    normalized = contract(address)
    if not TOKEN_SNIFFER_API_KEY or chain_id is None:
        return {"known": True, "blocked": False, "skipped": True}
    if not normalized:
        return {"known": False, "blocked": True, "reason": "invalid_contract"}
    key = (normalized.lower(), chain_id)
    cached = TOKEN_SNIFFER_SECURITY_CACHE.get(key)
    now = time.time()
    if cached and now - cached[0] < TOKEN_SNIFFER_CACHE_TTL:
        return cached[1]
    result = {"known": False, "blocked": True, "reason": "provider_unavailable"}
    try:
        response = requests.get(
            f"https://tokensniffer.com/api/v2/tokens/{chain_id}/{normalized}",
            params={"include_metrics": "true", "include_tests": "true", "block_until_ready": "true"},
            headers={"Accept": "application/json", "X-API-Key": TOKEN_SNIFFER_API_KEY,
                     "User-Agent": "arb-alert/5.0"},
            timeout=15,
        )
        response.raise_for_status()
        result = parse_tokensniffer_result(response.json(), TOKEN_SNIFFER_MIN_SCORE)
    except Exception as exc:
        print(f"TokenSniffer check unavailable ({type(exc).__name__})", file=sys.stderr)
    TOKEN_SNIFFER_SECURITY_CACHE[key] = (now, result)
    return result


# -------------------- Actual read-only route quote --------------------
DECIMALS_CACHE: dict[tuple[str,str],int] = {}

def token_decimals(chain: str,address: str) -> int:
    normalized=token_address(chain,address)
    if not normalized: raise ValueError("invalid token address")
    key=(chain,normalized if CHAIN_CONFIG[chain].get("solana") else normalized.lower())
    if key not in DECIMALS_CACHE:
        if CHAIN_CONFIG[chain].get("solana"):
            response=http_json("POST",str(CHAIN_CONFIG[chain]["rpc"]),json={"jsonrpc":"2.0","id":1,"method":"getAccountInfo","params":[normalized,{"encoding":"base64","commitment":"finalized"}]},timeout=20)
            account=(response.get("result") or {}).get("value")
            if not isinstance(account,dict) or account.get("owner") not in SOLANA_TOKEN_PROGRAMS:
                raise ValueError("Solana mint account or token program is invalid")
            data=account.get("data")
            if not isinstance(data,list) or len(data)<1 or not isinstance(data[0],str):
                raise ValueError("Solana mint data unavailable")
            raw=base64.b64decode(data[0],validate=True)
            if len(raw)<46 or raw[45]!=1: raise ValueError("Solana mint is not initialized")
            decimals=raw[44]
        else:
            response=http_json("POST",str(CHAIN_CONFIG[chain]["rpc"]),json={"jsonrpc":"2.0","id":1,"method":"eth_call","params":[{"to":normalized,"data":"0x313ce567"},"latest"]},timeout=20)
            value=response.get("result")
            if not isinstance(value,str) or not value.startswith("0x"): raise ValueError("token decimals unavailable")
            decimals=int(value,16)
        if not 0<=decimals<=36: raise ValueError("invalid token decimals")
        DECIMALS_CACHE[key]=decimals
    return DECIMALS_CACHE[key]


def kyber_quote(chain: str,token_in: str,token_out: str,amount: int) -> tuple[int,float]:
    kyber_chain=str(CHAIN_CONFIG[chain].get("kyber_chain") or "")
    if not kyber_chain: raise ValueError("KyberSwap chain not configured")
    headers={"x-client-id":"arb-alert","User-Agent":"arb-alert/5.0"}
    if KYBER_KEY: headers["X-Api-Key"]=KYBER_KEY
    LIMITER_KYBER.wait()
    data=http_json("GET",f"{KYBER_BASE}/{kyber_chain}/api/v1/routes",params={"tokenIn":token_in,"tokenOut":token_out,"amountIn":str(amount)},headers=headers,timeout=25)
    route=(data.get("data") or {}).get("routeSummary") or {}; out=route.get("amountOut")
    if not out: raise ValueError("no KyberSwap route")
    cost=num(route.get("gasUsd"))+num(route.get("additionalCostUsd"))
    return int(out),cost


def openocean_quote(chain: str, token_in: str, token_out: str, amount: int) -> tuple[int, float]:
    """Request a read-only price quote only; never call swap/swap_quote endpoints."""
    chain_code = supported_openocean_chain(chain)
    if not OPENOCEAN_ENABLED or not chain_code or amount <= 0:
        raise ValueError("OpenOcean quote is disabled or chain is unsupported")
    LIMITER_KYBER.wait()
    data = http_json(
        "GET", f"https://open-api.openocean.finance/v4/{chain_code}/quote",
        params={
            "inTokenAddress": token_in, "outTokenAddress": token_out,
            "amountDecimals": str(amount), "gasPriceDecimals": "1000000000",
            "slippage": "1",
        },
        headers={"Accept": "application/json", "User-Agent": "arb-alert/5.0"},
        timeout=25,
    )
    return parse_openocean_quote(data, amount)


def oneinch_quote(chain: str, token_in: str, token_out: str, amount: int) -> tuple[int, float]:
    """Use 1inch's unsigned /quote endpoint only; never call /swap."""
    if not ONEINCH_API_KEY or amount <= 0:
        raise ValueError("1inch API key is missing or amount is invalid")
    chain_id = chain_id_for(chain)
    LIMITER_1INCH.wait()
    data = http_json(
        "GET", f"https://api.1inch.com/swap/v6.1/{chain_id}/quote",
        params={"src": token_in, "dst": token_out, "amount": str(amount), "includeGas": "true"},
        headers={"Authorization": f"Bearer {ONEINCH_API_KEY}", "Accept": "application/json"},
        timeout=25,
    )
    return parse_1inch_quote(data, token_in, token_out, amount)


def zeroex_price(chain: str, token_in: str, token_out: str, amount: int) -> tuple[int, float]:
    """Use 0x indicative /price only; never request /quote or transaction data."""
    if not ZEROX_API_KEY or amount <= 0:
        raise ValueError("0x API key is missing or amount is invalid")
    chain_id = chain_id_for(chain)
    LIMITER_ZEROX.wait()
    data = http_json(
        "GET", "https://api.0x.org/swap/allowance-holder/price",
        params={
            "chainId": str(chain_id), "sellToken": token_in,
            "buyToken": token_out, "sellAmount": str(amount),
        },
        headers={"0x-api-key": ZEROX_API_KEY, "0x-version": "v2", "Accept": "application/json"},
        timeout=25,
    )
    return parse_zeroex_price(data, token_in, token_out, amount)


def velora_quote(chain: str, token_in: str, token_out: str, amount: int) -> tuple[int, float]:
    """Velora /prices market endpoint only; never call transaction/build endpoints."""
    if not VELORA_ENABLED or amount <= 0:
        raise ValueError("Velora quote is disabled or amount is invalid")
    network = velora_chain_id(chain)
    src_decimals = token_decimals(chain, token_in)
    dst_decimals = token_decimals(chain, token_out)
    LIMITER_VELORA.wait()
    data = http_json(
        "GET", "https://api.velora.xyz/prices",
        params={
            "srcToken": token_in, "destToken": token_out, "amount": str(amount),
            "srcDecimals": str(src_decimals), "destDecimals": str(dst_decimals),
            "side": "SELL", "network": str(network),
        },
        headers={"Accept": "application/json", "User-Agent": "arb-alert/5.0"},
        timeout=25,
    )
    return parse_velora_price(data, amount, token_in, token_out)


def evm_quote(chain: str, token_in: str, token_out: str, amount: int) -> tuple[int, float]:
    """Compare validated read-only quotes; each provider is optional and isolated."""
    quotes = []
    try:
        quotes.append(kyber_quote(chain, token_in, token_out, amount))
    except Exception as exc:
        print(f"KyberSwap quote unavailable ({type(exc).__name__})", file=sys.stderr)
    if OPENOCEAN_ENABLED:
        try:
            quotes.append(openocean_quote(chain, token_in, token_out, amount))
        except Exception as exc:
            print(f"OpenOcean quote unavailable ({type(exc).__name__})", file=sys.stderr)
    if ONEINCH_API_KEY:
        try:
            quotes.append(oneinch_quote(chain, token_in, token_out, amount))
        except Exception as exc:
            print(f"1inch quote unavailable ({type(exc).__name__})", file=sys.stderr)
    if ZEROX_API_KEY:
        try:
            quotes.append(zeroex_price(chain, token_in, token_out, amount))
        except Exception as exc:
            print(f"0x price unavailable ({type(exc).__name__})", file=sys.stderr)
    if VELORA_ENABLED:
        try:
            quotes.append(velora_quote(chain, token_in, token_out, amount))
        except Exception as exc:
            print(f"Velora quote unavailable ({type(exc).__name__})", file=sys.stderr)
    if not quotes:
        raise ValueError("no validated EVM DEX quote provider available")
    return max(quotes, key=lambda item: item[0])


def jupiter_quote(token_in: str,token_out: str,amount: int) -> tuple[int,float]:
    if amount<=0 or not solana_address(token_in) or not solana_address(token_out):
        raise ValueError("invalid Jupiter quote amount or mint")
    headers={"User-Agent":"arb-alert/5.0"}
    if JUPITER_KEY: headers["x-api-key"]=JUPITER_KEY
    LIMITER_JUPITER.wait()
    data=http_json("GET",f"{JUPITER_BASE}/order",params={"inputMint":token_in,"outputMint":token_out,"amount":str(amount)},headers=headers,timeout=25)
    if data.get("transaction") is not None or data.get("taker") not in (None,""):
        raise ValueError("Jupiter quote-only response unexpectedly includes a transaction or taker")
    if data.get("inputMint")!=token_in or data.get("outputMint")!=token_out or int(data.get("inAmount",0))!=amount:
        raise ValueError("Jupiter quote does not match requested route")
    out=int(data.get("outAmount",0))
    if out<=0: raise ValueError("Jupiter returned no executable quote")
    if not data.get("routePlan"): raise ValueError("Jupiter returned no route plan")
    # Jupiter's output amount includes routed swap/platform fees; the existing
    # conservative fixed network-cost estimate remains applied by confirmed_net.
    return out,0.0


def confirmed_solana_net(direction: str,exchange: str,symbol: str,pool: dict,bid: float,ask: float,
                         extra: float,exchange_obj: Any,pair: str) -> float:
    cfg=CHAIN_CONFIG["solana"]; stable=solana_address(cfg.get("stable_address")); addr=solana_address(pool["addr"])
    if not stable or not addr: raise ValueError("Solana mint configuration is invalid")
    stable_dec=int(cfg.get("stable_decimals",6)); decimals=token_decimals("solana",addr)
    _,multiplier=split_multiplier(symbol); fee=cex_fee_pct(exchange)/100
    if direction=="dex2cex":
        out,route_cost=jupiter_quote(stable,addr,int(Decimal(str(TRADE_SIZE))*Decimal(10)**stable_dec))
        token_amount=out/(10**decimals)/multiplier
        actual_bid=orderbook_sell_vwap(exchange_obj,pair,token_amount)
        if not actual_bid: raise ValueError("CEX bid depth cannot fill Jupiter output")
        usd=token_amount*actual_bid*(1-fee)
    else:
        amount=TRADE_SIZE/ask*(1-fee)*multiplier
        out,route_cost=jupiter_quote(addr,stable,int(Decimal(str(amount))*Decimal(10)**decimals))
        usd=out/(10**stable_dec)
    network_cost=max(gas_cost("solana"),route_cost)
    safety=execution_slippage(bool(pool.get("risky")))
    return (usd/TRADE_SIZE-1)*100-(extra+network_cost)/TRADE_SIZE*100-safety


def confirmed_net(direction: str,exchange: str,symbol: str,chain: str,pool: dict,bid: float,ask: float,extra: float,exchange_obj: Any,pair: str) -> float:
    if CHAIN_CONFIG.get(chain,{}).get("solana"):
        return confirmed_solana_net(direction,exchange,symbol,pool,bid,ask,extra,exchange_obj,pair)
    cfg=CHAIN_CONFIG[chain]; stable=contract(cfg.get("stable_address"))
    if not stable: raise ValueError("stable asset contract missing")
    stable_dec=int(cfg.get("stable_decimals",6)); addr=pool["addr"]; decimals=token_decimals(chain,addr)
    _,multiplier=split_multiplier(symbol); fee=cex_fee_pct(exchange)/100
    security = pool.get("goplus_security") if chain == "bsc" and GOPLUS_ENABLED else None
    if chain == "bsc" and GOPLUS_ENABLED and (not isinstance(security, dict) or not security.get("known") or security.get("blocked")):
        raise ValueError("BSC token security is unknown or blocked by GoPlus")
    if direction=="dex2cex":
        out,route_cost=evm_quote(chain,stable,addr,int(Decimal(str(TRADE_SIZE))*Decimal(10)**stable_dec))
        token_amount=out/(10**decimals)/multiplier
        if security is not None:
            token_amount=apply_token_tax(token_amount, security.get("buy_tax"))
            token_amount=apply_token_tax(token_amount, security.get("transfer_tax"))
        actual_bid=orderbook_sell_vwap(exchange_obj,pair,token_amount)
        if not actual_bid: raise ValueError("CEX bid depth cannot fill Kyber output")
        usd=token_amount*actual_bid*(1-fee)
    else:
        amount=TRADE_SIZE/ask*(1-fee)*multiplier
        if security is not None:
            amount=apply_token_tax(amount, security.get("transfer_tax"))
            amount=apply_token_tax(amount, security.get("sell_tax"))
        out,route_cost=evm_quote(chain,addr,stable,int(Decimal(str(amount))*Decimal(10)**decimals))
        usd=out/(10**stable_dec)
    network_cost=max(gas_cost(chain),route_cost)
    safety=execution_slippage(bool(pool.get("risky")))
    return (usd/TRADE_SIZE-1)*100-(extra+network_cost)/TRADE_SIZE*100-safety


# -------------------- Telegram/state --------------------
def load_state() -> dict:
    try:
        value=json.loads(STATE_FILE.read_text(encoding="utf-8")); return value if isinstance(value,dict) else {}
    except Exception: return {}


def save_state(state: dict) -> None:
    tmp=STATE_FILE.with_suffix(STATE_FILE.suffix+".tmp")
    tmp.write_text(json.dumps(state,ensure_ascii=False),encoding="utf-8"); tmp.replace(STATE_FILE)


def format_alert(row: tuple) -> str:
    _,symbol,exchange,chain,direction = row[:5]
    exchange_names={"bingx":"BingX","binance":"Binance","bybit":"Bybit","okx":"OKX",
                    "kucoin":"KuCoin","lbank":"LBank","kraken":"Kraken","coinbase":"Coinbase"}
    cex=exchange_names.get(str(exchange).lower(),str(exchange))
    dex_name="Jupiter" if CHAIN_CONFIG.get(chain,{}).get("solana") else "KyberSwap"
    dex=f"{dex_name} ({CHAIN_CONFIG.get(chain,{}).get('name',chain)})"
    buy,sell=(dex,cex) if direction=="dex2cex" else (cex,dex)
    message = f"{symbol} | شراء من: {buy} | بيع إلى: {sell}"
    if len(row) > 9 and isinstance(row[9], dict):
        pool = row[9]
        liquidity, volume_24h, transactions = num(pool.get("liq")), num(pool.get("vol")), num(pool.get("txn"))
        address = str(pool.get("addr") or "غير متاح")
        level = "ضعيفة جداً" if liquidity < 1000 else "ضعيفة" if liquidity < 10000 else "محدودة" if liquidity < 50000 else "أفضل"
        message += (
            f"\n🧾 الشبكة: {chain} | العقد: {address}"
            f"\n💧 سيولة مجمع DEX: {liquidity:,.0f}$ ({level})"
            f"\n📊 حجم تداول 24 ساعة: {volume_24h:,.0f}$ | عدد العمليات: {transactions:,.0f}"
            "\n⚠️ السيولة المنشورة ليست ضماناً لعمق الصفقة؛ قد تسبب السيولة المنخفضة انزلاقاً سعرياً وصعوبة في تنفيذ الكمية. تم استخدام عرض مسار وعمق دفتر الأوامر في التأكيد."
        )
    if len(row) > 11 and isinstance(row[11], dict):
        network = row[11]
        dep = network.get("deposit_open")
        wd = network.get("withdrawal_open")
        label = lambda value: "مفعّل" if value is True else "متوقف" if value is False else "غير متحقق"
        message += (
            f"\n🌐 الإيداع: {label(dep)} | السحب: {label(wd)}"
            f"\n💸 رسوم النقل المقدّرة: {num(network.get('fee_usd')):.4f} USDT"
        )
    message += (
        "\n⚠️ PAPER/قراءة فقط: التقدير ليس تعبئة مضمونة ولا يشمل أي تكلفة مجهولة؛ لا توجد أوامر أو تحويلات."
    )
    return message


def _utf16_units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def split_telegram_messages(alerts: list[str], limit: int = 3900) -> list[str]:
    """Pack alerts into Telegram-safe messages, splitting only oversized alerts."""
    if limit < 2:
        raise ValueError("Telegram message limit must be at least two UTF-16 units")
    messages: list[str] = []
    current = ""
    for alert in alerts:
        remaining = str(alert).strip()
        while remaining:
            separator = "\n" if current else ""
            room = limit - _utf16_units(current + separator)
            if room <= 0:
                messages.append(current)
                current = ""
                continue
            used = 0
            end = 0
            for char in remaining:
                cost = 2 if ord(char) > 0xFFFF else 1
                if used + cost > room:
                    break
                used += cost
                end += 1
            if end == len(remaining):
                current += separator + remaining
                remaining = ""
            else:
                if end == 0:
                    if current:
                        messages.append(current)
                        current = ""
                        continue
                    raise ValueError("Telegram message limit cannot fit the next character")
                current += separator + remaining[:end]
                remaining = remaining[end:]
                messages.append(current)
                current = ""
    if current:
        messages.append(current)
    return messages


def send_alerts(alerts: list[str]) -> bool:
    messages = split_telegram_messages(alerts)
    if not messages: return False
    if not TG_TOKEN or not TG_CHAT:
        print("Telegram credentials missing; verified route alerts follow:", file=sys.stderr)
        print("\n---\n".join(messages)); return False
    for index, text in enumerate(messages):
        try:
            response=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",json={"chat_id":TG_CHAT,"text":text,"disable_web_page_preview":True},timeout=20)
            if not response.ok:
                print(f"Telegram send failed: HTTP {response.status_code} (message {index + 1}/{len(messages)})",file=sys.stderr); return False
            body=response.json()
            if not isinstance(body,dict) or body.get("ok") is not True:
                print(f"Telegram send failed: API did not confirm delivery (message {index + 1}/{len(messages)})",file=sys.stderr); return False
        except Exception as exc:
            print(f"Telegram send failed ({type(exc).__name__}; message {index + 1}/{len(messages)})",file=sys.stderr); return False
        if index + 1 < len(messages):
            time.sleep(1)
    print(f"Telegram accepted {len(alerts)} notification item(s) across {len(messages)} message(s)")
    return True


def network_is_confirmed_for_direction(network: dict, direction: str) -> bool:
    """Require an explicitly confirmed transfer network and the required exchange action."""
    if not isinstance(network, dict) or network.get("network_confirmed") is not True:
        return False
    required_flag = "deposit_open" if direction == "dex2cex" else "withdrawal_open"
    return network.get(required_flag) is True


def verify_wallet(alerts: list[tuple]) -> list[tuple]:
    confirmed=[]
    rows=sorted(alerts,key=lambda item:-item[0])[:WALLET_MAX]
    started=time.monotonic(); failed=skipped=below_threshold=network_unconfirmed=0
    for index,row in enumerate(rows,1):
        rough,symbol,ex,chain,direction,bid,ask,exact,dex_price,pool,risky,network,exchange_obj,pair=row
        if not CHAIN_CONFIG.get(chain,{}).get("solana") and not CHAIN_CONFIG.get(chain,{}).get("kyber_chain"):
            skipped+=1
        elif not network_is_confirmed_for_direction(network, direction):
            # Unknown funding status is never upgraded to open, even if an operator
            # enabled informational/unconfirmed network mode for discovery.
            network_unconfirmed+=1
        else:
            pool["risky"]=risky
            extra=network.get("fee_usd",0) if direction=="cex2dex" else 0
            try: actual=confirmed_net(direction,ex,symbol,chain,pool,bid,ask,extra,exchange_obj,pair)
            except Exception as exc:
                failed+=1
                print(f"route confirmation failed {symbol}/{chain} ({failure_label(exc)})",file=sys.stderr)
            else:
                threshold=profit_threshold(risky)
                if actual>0 and actual>=threshold: confirmed.append((actual,)+row[1:])
                else: below_threshold+=1
        print("route_confirmation_progress:",json.dumps({
            "completed":index,"planned":len(rows),"confirmed":len(confirmed),
            "failed":failed,"unsupported_chain":skipped,"network_unconfirmed":network_unconfirmed,
            "below_threshold":below_threshold,
            "elapsed_seconds":round(time.monotonic()-started,3),
        },sort_keys=True),flush=True)
    print("route_confirmation_summary:",json.dumps({
        "planned":len(rows),"confirmed":len(confirmed),"failed":failed,
        "unsupported_chain":skipped,"network_unconfirmed":network_unconfirmed,
        "below_threshold":below_threshold,
        "elapsed_seconds":round(time.monotonic()-started,3),
    },sort_keys=True),flush=True)
    return confirmed


def _rotate(items: list[str],cursor: str) -> list[str]:
    if not items:return []
    pos=items.index(cursor)+1 if cursor in items else 0
    return items[pos:]+items[:pos]


def scan_dex_queries(todo: list[str], found: dict, state: dict, now: float) -> dict:
    """Run bounded read-only DEX discovery and report exact completed/deferred counts."""
    started_at = time.monotonic()
    progress_at = started_at
    processed = lookup_failed = deferred = 0
    last_started_index = -1
    failed_symbols: list[str] = []
    attempted_symbols: set[str] = set()
    previous_retry_queue = [
        str(symbol) for symbol in state.get("dex_retry_queue", [])
        if str(symbol) in set(todo)
    ]

    def search(symbol: str):
        if time.monotonic() - started_at > BUDGET_MIN * 60:
            return None, False
        try:
            return dex_pools(symbol), True
        except requests.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            detail = f"HTTP {status}" if status else "HTTPError"
            print(f"DEX lookup skipped {symbol} ({detail})", file=sys.stderr)
            return None, True
        except Exception as exc:
            detail = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith("DexScreener ") else type(exc).__name__
            print(f"DEX lookup skipped {symbol} ({detail})", file=sys.stderr)
            return None, True

    def progress() -> None:
        pending = max(0, len(todo) - processed - deferred)
        print("dex_query_progress:", json.dumps({
            "planned": len(todo), "completed": processed,
            "successful": processed - lookup_failed, "failed": lookup_failed,
            "deferred": deferred, "pending": pending,
            "budget_minutes": BUDGET_MIN,
        }, sort_keys=True))

    progress()
    if todo:
        with ThreadPoolExecutor(max_workers=THREADS) as executor:
            futures = {
                executor.submit(search, symbol): (index, symbol)
                for index, symbol in enumerate(todo)
            }
            for future in as_completed(futures):
                index, symbol = futures[future]
                result, was_started = future.result()
                if not was_started:
                    deferred += 1
                else:
                    processed += 1
                    last_started_index = max(last_started_index, index)
                    attempted_symbols.add(symbol)
                    if result is None:
                        lookup_failed += 1
                        failed_symbols.append(symbol)
                    else:
                        found[symbol] = result
                        if not result:
                            state["nodex"][symbol] = now
                if DIAG_EVERY_MIN > 0 and time.monotonic() - progress_at >= DIAG_EVERY_MIN * 60:
                    progress_at = time.monotonic()
                    progress()

    if last_started_index >= 0:
        # Executor tasks are dequeued in submission order; resume after the last query
        # that actually started so budget-deferred symbols are revisited next run.
        state["scan_cursor"] = todo[last_started_index]

    # Retry transient provider failures before advancing through the wider universe.
    # Keep retry items that were deferred by the time budget; remove only attempted
    # items, and re-queue failures. Successful empty results use the normal no-DEX cache.
    still_deferred_retries = [
        symbol for symbol in previous_retry_queue if symbol not in attempted_symbols
    ]
    state["dex_retry_queue"] = list(dict.fromkeys(failed_symbols + still_deferred_retries))
    metrics = {
        "dex_queries_planned": len(todo),
        "dex_results_processed": processed,
        "dex_queries_succeeded": processed - lookup_failed,
        "dex_lookup_failures": lookup_failed,
        "dex_retry_queue": len(state["dex_retry_queue"]),
        "dex_queries_deferred": deferred,
        "dex_unprocessed": deferred,
        "elapsed_seconds": round(time.monotonic() - started_at, 3),
    }
    print("dex_query_summary:", json.dumps(metrics, sort_keys=True))
    return metrics


def coincarp_dex_universe(
    cex_symbols: set[str],
    coincarp_symbols: set[str],
    bingx_listing_symbols: list[str],
) -> tuple[list[str], list[str]]:
    """Build the DEX search set and watch-only CoinCarp symbols.

    Watch-only discoveries may be searched for DEX pools, but are not added
    to the CEX market universe used for route construction and alerting.
    """
    cex = {_coincarp_symbol(symbol) for symbol in cex_symbols}
    cex.discard("")
    discovered = {_coincarp_symbol(symbol) for symbol in coincarp_symbols}
    discovered.discard("")
    bingx_priority = [
        _coincarp_symbol(symbol) for symbol in bingx_listing_symbols
        if _coincarp_symbol(symbol) in cex
    ]
    watch_only = sorted(discovered - cex)
    cex_universe = sorted(cex)
    ordered = list(dict.fromkeys(
        bingx_priority + sorted(discovered & cex) + watch_only + cex_universe
    ))
    eligible = [
        symbol for symbol in ordered
        if symbol not in cex or (CG_READY and symbol in CG_SYMBOLS)
    ]
    return eligible, watch_only


def write_websocket_watchlist(books: dict) -> int:
    """Publish a small, volume-ranked USDT spot watchlist for the WS sidecar."""
    ranked: dict[str, float] = {}
    for markets in (books or {}).values():
        if not isinstance(markets, dict):
            continue
        for row in markets.values():
            if not isinstance(row, (tuple, list)) or len(row) < 5:
                continue
            pair = str(row[4] or "").upper().strip()
            if not pair.endswith("/USDT") or pair.count("/") != 1:
                continue
            base = pair.split("/", 1)[0]
            if base in {"USDT", "USDC", "BUSD", "DAI", "FDUSD", "TUSD"}:
                continue
            volume = num(row[2])
            if volume > ranked.get(pair, 0.0):
                ranked[pair] = volume
    limit = max(1, min(100, int(envf("WS_MAX_SYMBOLS", 40))))
    chosen = sorted(ranked, key=lambda pair: ranked[pair], reverse=True)[:limit]
    path = Path(env("ARB_WS_SYMBOLS_FILE", "state/ws_symbols.txt"))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text("\\n".join(chosen) + ("\\n" if chosen else ""), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        print(f"websocket_watchlist_write_failed: {type(exc).__name__}", file=sys.stderr)
        return 0
    return len(chosen)


def main() -> None:
    global BINGX_NETWORKS, COINCARP_ADDR
    if ccxt is None: print("ccxt missing: pip install ccxt",file=sys.stderr); sys.exit(1)
    run_started=time.monotonic()
    state=load_state(); state.setdefault("cool",{}); state.setdefault("nodex",{})
    now=time.time()
    bingx_announcement_alerts, bingx_listing_symbols = fetch_bingx_announcements(state)
    official_announcement_alerts, official_listing_symbols = fetch_official_announcements(state)
    bingx_announcement_alerts.extend(official_announcement_alerts)
    bingx_listing_symbols = sorted(set(bingx_listing_symbols) | set(official_listing_symbols))
    cex_started=time.monotonic()
    books,exchanges,currencies=fetch_exchange_batch(EXCHANGES)
    ws_watchlist_count = write_websocket_watchlist(books)
    print(f"websocket_watchlist_symbols: {ws_watchlist_count}", flush=True)
    triangle_leads = triangular_ticker_leads(
        books, QUOTES, FEES, TRIANGULAR_MIN_NET_PCT, TRIANGULAR_MAX_LEADS
    ) if TRIANGULAR_ENABLED else []
    print("triangular_ticker_discovery:", json.dumps({
        "enabled": TRIANGULAR_ENABLED, "leads": len(triangle_leads),
        "minimum_ticker_net_pct": TRIANGULAR_MIN_NET_PCT,
        "classification": "ticker_lead_unconfirmed",
    }, sort_keys=True), flush=True)
    cex_market_listing_symbols, cex_market_change_alerts = track_cex_market_changes(state, exchanges)
    bingx_listing_symbols = sorted(set(bingx_listing_symbols) | set(cex_market_listing_symbols))
    cex_elapsed=time.monotonic()-cex_started
    print("cex_diagnostics:",json.dumps(CEX_DIAGNOSTICS,ensure_ascii=False,sort_keys=True))
    if not books: print("no active CEX spot markets found",file=sys.stderr); sys.exit(1)
    # Always load available BingX network metadata so a known contract mismatch
    # is still rejected even when unknown deposit/withdraw flags are allowed.
    BINGX_NETWORKS=bingx_networks() if "bingx" in books else {}
    if not REQUIRE_CONFIRMED_NETWORK:
        print(
            "CEX deposit/withdraw availability is informational: unknown flags "
            "will be labeled unconfirmed, not treated as open; "
            f"unknown withdrawal fee estimate=${UNKNOWN_CEX_WITHDRAW_FEE_USD:.2f} USDT"
        )
    identity_started=time.monotonic()
    load_coingecko()

    volume={}
    for items in books.values():
        for symbol,row in items.items(): volume[symbol]=max(volume.get(symbol,0),row[2])
    symbols=[s for s in sorted(volume,key=volume.get,reverse=True) if s not in BLOCKLIST and split_multiplier(s)[0] not in BLOCKLIST and volume[s]>=MIN_CEX_VOL]
    if MAX_SYMBOLS: symbols=symbols[:MAX_SYMBOLS]
    cex_symbols = {split_multiplier(s)[0] for s in symbols}
    coincarp_symbols, COINCARP_ADDR = load_coincarp(state, cex_symbols)
    dexscreener_symbols = load_dexscreener_discovery(state)
    geckoterminal_symbols = load_geckoterminal_discovery(state)
    birdeye_symbols = load_birdeye_discovery(state)
    arbitragescanner_symbols = load_arbitragescanner_discovery(state)
    genesis_symbols = load_genesis_discovery(state)
    identity_elapsed=time.monotonic()-identity_started
    # CoinCarp and DexScreener feeds discover assets before CEX listing too.
    # Neither feed creates an executable route without an active CEX market
    # and verified contract identity.
    # before they have a CEX market. These symbols never become executable
    # routes by themselves; the route loop below still iterates active CEX
    # markets and requires exact CoinGecko contract identity.
    all_discovery_symbols = coincarp_symbols | dexscreener_symbols | geckoterminal_symbols | birdeye_symbols | arbitragescanner_symbols | genesis_symbols
    dex_symbols, coincarp_watch_symbols = coincarp_dex_universe(
        cex_symbols, all_discovery_symbols, bingx_listing_symbols
    )
    total_dex_symbols = len(dex_symbols)
    # Keep strict identity gating for assets with an active CEX market. For
    # watch-only assets, DEX discovery is informational and cannot emit a
    # route alert; this lets the scanner notice pools before CEX listing.
    print(
        f"CoinCarp symbols={len(coincarp_symbols)}; "
        f"DexScreener discovery symbols={len(dexscreener_symbols)}; "
        f"GeckoTerminal discovery symbols={len(geckoterminal_symbols)}; "
        f"Birdeye discovery symbols={len(birdeye_symbols)}; "
        f"ArbitrageScanner API symbols={len(arbitragescanner_symbols)}; "
        f"Genesis API symbols={len(genesis_symbols)}; "
        f"combined watch-only symbols={len(coincarp_watch_symbols)}; "
        f"DEX identity-eligible symbols={len(dex_symbols)}/{total_dex_symbols}; "
        f"CoinGecko ready={CG_READY}",
        flush=True,
    )
    ordered=_rotate(dex_symbols,str(state.get("scan_cursor","")))
    retry_queue = [
        str(s) for s in state.get("dex_retry_queue", [])
        if str(s) in set(dex_symbols)
    ]
    retry_set = set(retry_queue)
    regular_todo = [
        s for s in ordered
        if s not in retry_set and now-num(state["nodex"].get(s,0))>NEG_CACHE_H*3600
    ]
    # Provider failures are retried first; all other eligible symbols continue rotating.
    todo = retry_queue + regular_todo
    print(f"spot symbols={len(symbols)} DEX queries={len(todo)} chains={CHAINS}")
    found={s:{} for s in ordered}
    dex_started=time.monotonic()
    dex_metrics=scan_dex_queries(todo,found,state,now)
    stage_timings={
        "cex_initialization_seconds":round(cex_elapsed,3),
        "identity_data_loading_seconds":round(identity_elapsed,3),
        "dex_discovery_seconds":round(time.monotonic()-dex_started,3),
    }
    print("dex_discovery_complete:",json.dumps(dex_metrics,sort_keys=True),flush=True)
    for symbol in ordered:
        if found.get(symbol):state["nodex"].pop(symbol,None)
    if dex_metrics["dex_queries_deferred"]:
        print(f"run time budget reached; {dex_metrics['dex_queries_deferred']} queries deferred")

    diag={"symbols":len(symbols),"coincarp_symbols":len(coincarp_symbols),
        "coincarp_watch_symbols":len(coincarp_watch_symbols),
        "dexscreener_discovery_symbols":len(dexscreener_symbols),
        "geckoterminal_discovery_symbols":len(geckoterminal_symbols),
        "birdeye_discovery_symbols":len(birdeye_symbols),
        "arbitragescanner_discovery_symbols":len(arbitragescanner_symbols),
        "coincarp_watch_pools_seen":sum(1 for symbol in coincarp_watch_symbols if found.get(symbol)),
        "coincarp_contracts":sum(len(addresses) for chains in COINCARP_ADDR.values() for addresses in chains.values()),
        **dex_metrics,"pools":0,"pool_filter_rejected":0,
        "ambiguous_rejected":0,"checked":0,"depth_rejected":0,"identity_rejected":0,
        "spread_rejected":0,"network_rejected":0,"candidates":0,"quote_cap":WALLET_MAX,"quote_confirmed":0}
    cool={str(k):num(v) for k,v in state["cool"].items()}
    paper_watch_symbols = pending_symbols(SQLITE_LEDGER_PATH)
    plan_started=time.monotonic()
    pool_routes=[]; orderbook_requests={}
    for symbol in symbols:
        if now-cool.get(symbol,0)<COOLDOWN_MIN*60 and symbol not in paper_watch_symbols:continue
        dex_symbol,mult=split_multiplier(symbol)
        for chain,pool in found.get(dex_symbol,{}).items():
            diag["pools"]+=1; kind=pool_tier(pool)
            if not kind:
                diag["pool_filter_rejected"]+=1;continue
            if pool.get("ambiguous") and SKIP_AMBIGUOUS:
                diag["ambiguous_rejected"]+=1;continue
            if not contract_is_verified(chain,pool["addr"],dex_symbol):diag["identity_rejected"]+=1;continue
            if PRICE_SANITY_ENABLED:
                sanity = compare_reference_price(
                    chain, pool["addr"], pool["price"], PRICE_SANITY_MAX_DEVIATION_PCT,
                    max_checks=PRICE_SANITY_MAX_CHECKS,
                )
                if sanity.get("known") and sanity.get("blocked"):
                    diag["price_sanity_rejected"] = diag.get("price_sanity_rejected", 0) + 1
                    continue
                pool["price_sanity"] = sanity
            pool["risky"]=kind=="risky"; price=pool["price"]*mult; threshold=profit_threshold(pool["risky"])
            for ex,market_data in books.items():
                quote=market_data.get(symbol)
                if not quote or quote[2]<MIN_CEX_VOL:continue
                _,_,_,exact,pair=quote
                pool_routes.append((symbol,chain,pool,pool["risky"],price,threshold,ex,pair,exact))
                orderbook_requests.setdefault(ex,set()).add(pair)
    cex_routes=cex_cex_candidates(books)
    for route in cex_routes:
        orderbook_requests.setdefault(route["buy_exchange"],set()).add(route["buy_pair"])
        orderbook_requests.setdefault(route["sell_exchange"],set()).add(route["sell_pair"])
    print("cex_cex_pre_screen:",json.dumps({
        "candidates":len(cex_routes),"enabled":CEX_CEX_ENABLED,
        "minimum_ticker_net_pct":CEX_CEX_MIN_NET_PCT,
    },sort_keys=True),flush=True)
    stage_timings["post_dex_pool_planning_seconds"]=round(time.monotonic()-plan_started,3)
    print("post_dex_pool_plan:",json.dumps({
        "pool_routes":len(pool_routes),
        "unique_orderbooks":sum(len(pairs) for pairs in orderbook_requests.values()),
        "orderbooks_by_exchange":{key:len(value) for key,value in sorted(orderbook_requests.items())},
        "elapsed_seconds":stage_timings["post_dex_pool_planning_seconds"],
    },sort_keys=True),flush=True)

    orderbook_started=time.monotonic()
    depth_cache,orderbook_metrics=fetch_orderbook_batch(orderbook_requests,exchanges)
    stage_timings["orderbook_fetch_seconds"]=round(time.monotonic()-orderbook_started,3)
    diag["orderbooks_requested"]=orderbook_metrics["requested"]
    diag["orderbooks_succeeded"]=orderbook_metrics["succeeded"]
    diag["orderbooks_failed"]=orderbook_metrics["failed"]
    diag["orderbook_workers"]=orderbook_metrics["workers"]
    diag["orderbook_by_exchange"]=orderbook_metrics["by_exchange"]
    print("orderbook_stage_complete:",json.dumps({
        **orderbook_metrics,"stage_elapsed_seconds":stage_timings["orderbook_fetch_seconds"],
    },sort_keys=True),flush=True)

    candidates=[]; candidate_started=time.monotonic()
    for symbol,chain,pool,risky,price,threshold,ex,pair,exact in pool_routes:
        depth=depth_cache.get((ex,pair))
        if not depth:diag["depth_rejected"]+=1;continue
        bid,ask=depth
        reference=(bid+ask)/2 if bid > 0 and ask > 0 else bid or ask
        spread=abs(price/reference-1)*100
        if MAX_SPREAD>0 and spread>MAX_SPREAD:
            diag["spread_rejected"]+=1;continue
        diag["checked"]+=1
        for direction in ("dex2cex","cex2dex"):
            if direction=="dex2cex" and bid<=0:continue
            if direction=="cex2dex" and ask<=0:continue
            preliminary=estimate_net(direction,ex,bid,ask,price,pool["liq"],risky,gas_cost(chain))
            if preliminary<threshold or preliminary<=0:continue
            if TOKEN_SNIFFER_API_KEY and chain in TOKEN_SNIFFER_CHAIN_IDS:
                ts_security = get_tokensniffer_security(chain, pool["addr"])
                if not ts_security.get("known") or ts_security.get("blocked"):
                    diag["tokensniffer_rejected"] = diag.get("tokensniffer_rejected", 0) + 1
                    continue
                pool["tokensniffer_security"] = ts_security
            if HONEYPOT_ENABLED and chain in HONEYPOT_CHAIN_IDS:
                hp_security = get_honeypot_security(chain, pool["addr"])
                if not hp_security.get("known") or hp_security.get("blocked"):
                    diag["honeypot_rejected"] = diag.get("honeypot_rejected", 0) + 1
                    continue
                pool["honeypot_security"] = hp_security
            if chain == "bsc" and GOPLUS_ENABLED:
                security = get_goplus_security(chain, pool["addr"])
                if not security.get("known") or security.get("blocked"):
                    diag["token_security_rejected"] = diag.get("token_security_rejected", 0) + 1
                    continue
                pool["goplus_security"] = security
            network=verify_network(ex,currencies.get(ex,{}),symbol,chain,direction,pool["addr"],ask)
            if network is None:diag["network_rejected"]+=1;continue
            candidates.append((preliminary,symbol,ex,chain,direction,bid,ask,exact,price,pool,risky,network,exchanges[ex],pair))
    cex_confirmed=[]
    cex_network_rejected = 0
    for route in cex_routes:
        key=f"cex-cex:{route['symbol']}:{route['buy_exchange']}:{route['sell_exchange']}"
        if now-cool.get(key,0)<COOLDOWN_MIN*60:
            continue
        buy_depth=depth_cache.get((route["buy_exchange"],route["buy_pair"]))
        sell_depth=depth_cache.get((route["sell_exchange"],route["sell_pair"]))
        if not buy_depth or not sell_depth or num(buy_depth[1]) <= 0:
            continue
        # Sell the exact base quantity acquired with TRADE_SIZE quote currency.
        base_amount=TRADE_SIZE/num(buy_depth[1])
        sell_bid_vwap=orderbook_sell_vwap(
            exchanges[route["sell_exchange"]],route["sell_pair"],base_amount
        )
        transfer = cex_cex_transfer_route(route, currencies, base_amount, num(sell_bid_vwap)) if sell_bid_vwap else None
        if not transfer:
            cex_network_rejected += 1
            continue
        route["transfer"] = transfer
        net=cex_cex_confirmed_net(route,buy_depth,sell_bid_vwap,transfer)
        if net is None or net < CEX_CEX_MIN_NET_PCT:
            continue
        cex_confirmed.append({"cool_key":key,"symbol":str(route.get("symbol") or "").upper(),"message":format_cex_cex_alert(route,net),"net_pct":net})
        if len(cex_confirmed)>=MAX_ALERTS:
            break
    print("cex_cex_confirmation:",json.dumps({
        "pre_screened":len(cex_routes),"confirmed":len(cex_confirmed),"network_rejected":cex_network_rejected,
    },sort_keys=True),flush=True)
    diag["candidates"]=len(candidates)
    stage_timings["candidate_evaluation_seconds"]=round(time.monotonic()-candidate_started,3)
    print("candidate_screen_complete:",json.dumps({
        "orderbooks_requested":diag["orderbooks_requested"],
        "orderbooks_succeeded":diag["orderbooks_succeeded"],
        "pool_routes":len(pool_routes),"checked":diag["checked"],
        "depth_rejected":diag["depth_rejected"],"spread_rejected":diag["spread_rejected"],
        "network_rejected":diag["network_rejected"],"candidates":diag["candidates"],
        "elapsed_seconds":stage_timings["candidate_evaluation_seconds"],
    },sort_keys=True),flush=True)
    confirmation_started=time.monotonic()
    if WALLET_CONFIRM:
        print("route_confirmation_start:",json.dumps({
            "candidates":len(candidates),"quote_cap":WALLET_MAX,
        },sort_keys=True),flush=True)
        confirmed=verify_wallet(candidates)
    else:
        confirmed=[] # never notify based only on a spread estimate.
    stage_timings["route_confirmation_seconds"]=round(time.monotonic()-confirmation_started,3)
    diag["quote_confirmed"]=len(confirmed)
    by_coin={}
    for row in confirmed:
        if row[1] not in by_coin or row[0]>by_coin[row[1]][0]:by_coin[row[1]]=row
    paper_confirmed = list(by_coin.values())

    # Stable route-level de-duplication survives workflow restarts through state.json.
    # Prices/profit are deliberately excluded from the key, so tiny market changes
    # cannot make the same route look like a brand-new opportunity.
    from arb_checks import (
        opportunity_key, should_send, mark_sent, prune_sent,
        coin_is_new, remember_coin, prune_coin_alerts,
    )
    final = []
    final_keys = {}
    for row in sorted(by_coin.values(), key=lambda item: -item[0]):
        _, symbol, exchange_id, chain, direction = row[:5]
        pool = row[9] if len(row) > 9 and isinstance(row[9], dict) else {}
        dex_venue = "jupiter" if CHAIN_CONFIG.get(chain, {}).get("solana") else "kyberswap"
        buy_venue, sell_venue = (
            (dex_venue, str(exchange_id).lower())
            if direction == "dex2cex"
            else (str(exchange_id).lower(), dex_venue)
        )
        route_key = opportunity_key(
            symbol, chain, pool.get("addr"), buy_venue, sell_venue, "cex-dex"
        )
        # One alert per ticker in a rolling 24-hour window, even if the same
        # coin appears through another pool/route. The state survives Actions runs.
        if not coin_is_new(state, symbol, now, hours=24):
            continue
        if now - cool.get(symbol, 0) < COOLDOWN_MIN * 60:
            continue
        if not should_send(state, route_key, now, COOLDOWN_MIN):
            continue
        final.append(row)
        final_keys[id(row)] = route_key
        if len(final) >= MAX_ALERTS:
            break
    prune_sent(state, now, retention_hours=72)
    prune_coin_alerts(state, now, hours=24)
    # Apply the same ticker-level rule to confirmed CEX-to-CEX routes,
    # and prevent two strategies from alerting the same ticker in one batch.
    selected_coin_symbols = {str(row[1]).strip().upper() for row in final}
    filtered_cex_confirmed = []
    for row in cex_confirmed:
        ticker = str(row.get("symbol") or "").strip().upper()
        if not ticker or ticker in selected_coin_symbols:
            continue
        if not coin_is_new(state, ticker, now, hours=24):
            continue
        selected_coin_symbols.add(ticker)
        filtered_cex_confirmed.append(row)
    cex_confirmed = filtered_cex_confirmed
    triangle_cool = state.setdefault("triangle_cool", {})
    triangle_alert_rows = select_triangular_alerts(
        triangle_leads, triangle_cool, now,
        cooldown_minutes=TRIANGULAR_ALERT_COOLDOWN_MIN,
        limit=TRIANGULAR_ALERT_MAX,
    ) if TRIANGULAR_ALERTS_ENABLED else []
    diagnostic_due = (
        TELEGRAM_DIAGNOSTICS_ENABLED
        and now - num(state.get("telegram_diagnostic_at")) >= TELEGRAM_DIAGNOSTICS_INTERVAL_MIN * 60
    )
    diagnostic_message = format_scan_diagnostic(diag, CEX_DIAGNOSTICS) if diagnostic_due else ""
    diag["triangular_alerts_selected"] = len(triangle_alert_rows)
    diag["telegram_diagnostic_due"] = bool(diagnostic_due)
    sent=0; triangles_sent=0; diagnostic_sent=0; telegram_items_sent=0
    alert_started=time.monotonic()
    if final or cex_confirmed or bingx_announcement_alerts or cex_market_change_alerts or triangle_alert_rows or diagnostic_message:
        alerts=(
            bingx_announcement_alerts + cex_market_change_alerts
            + [format_alert(row) for row in final]
            + [row["message"] for row in cex_confirmed]
            + [row["message"] for row in triangle_alert_rows]
            + ([diagnostic_message] if diagnostic_message else [])
        )
        if send_alerts(alerts):
            for row in final:
                state["cool"][row[1]] = now
                remember_coin(state, row[1], now)
                route_key = final_keys.get(id(row))
                if route_key:
                    mark_sent(state, route_key, now)
            for row in cex_confirmed:
                state["cool"][row["cool_key"]] = now
                remember_coin(state, row.get("symbol", ""), now)
            for row in triangle_alert_rows:triangle_cool[row["key"]]=now
            if diagnostic_message:state["telegram_diagnostic_at"]=now
            sent=len(final)+len(cex_confirmed)+len(bingx_announcement_alerts)+len(cex_market_change_alerts)
            triangles_sent=len(triangle_alert_rows)
            diagnostic_sent=int(bool(diagnostic_message))
            telegram_items_sent=len(alerts)
    else:print("no new BingX listing/delisting notices or verified high-net opportunities")
    stage_timings["alert_delivery_seconds"]=round(time.monotonic()-alert_started,3)
    # Persist scan outcomes and candidate history independently from transient runner logs.
    try:
        for row in final:
            record_opportunity(SQLITE_LEDGER_PATH, "cex-dex", row[1], f"{row[3]}:{row[4]}", row[0], "confirmed")
            if PAPER_TRADING_ENABLED:
                record_paper_trade(SQLITE_LEDGER_PATH, "cex-dex", row[1], f"{row[3]}:{row[4]}", TRADE_SIZE, row[0])
        for row in cex_confirmed:
            record_opportunity(SQLITE_LEDGER_PATH, "cex-cex", "unknown", row["cool_key"], row.get("net_pct"), "confirmed")
            if PAPER_TRADING_ENABLED and row.get("net_pct") is not None:
                record_paper_trade(SQLITE_LEDGER_PATH, "cex-cex", "unknown", row["cool_key"], TRADE_SIZE, row["net_pct"])
        for row in triangle_alert_rows:
            record_opportunity(SQLITE_LEDGER_PATH, "triangular", "multi-asset", row["key"], None, "preliminary")
        # Track whether each confirmed signal remains observable at +15s/+1m/+5m.
        # These are quote snapshots, not fills or realized PnL.
        paper_observations = [
            {"kind": "cex-dex", "symbol": row[1], "route": f"{row[3]}:{row[4]}", "net_pct": row[0]}
            for row in paper_confirmed
        ]
        paper_observations.extend(
            {"kind": "cex-cex", "symbol": str(row.get("symbol") or "unknown"),
             "route": str(row.get("cool_key") or ""), "net_pct": row["net_pct"]}
            for row in cex_confirmed if row.get("net_pct") is not None
        )
        paper_recheck_stats = observe_scan(SQLITE_LEDGER_PATH, paper_observations, now=time.time())
        print("paper_rechecks:", json.dumps(paper_recheck_stats, sort_keys=True), flush=True)
        record_scan(SQLITE_LEDGER_PATH, diag)
        handled = poll_commands(
            TG_TOKEN, TG_CHAT, state, SQLITE_LEDGER_PATH,
            lambda url, **kwargs: requests.get(url, **kwargs),
            lambda message: send_alerts([message]),
        )
        if handled:
            print(f"telegram_commands_handled: {handled}", flush=True)
    except Exception as exc:
        print(f"sqlite_ledger_or_telegram_command_error: {failure_label(exc)}", file=sys.stderr)
    diag["cex_cex_candidates"]=len(cex_routes); diag["cex_cex_confirmed"]=len(cex_confirmed)
    diag["triangular_ticker_leads"]=len(triangle_leads)
    diag["bingx_announcement_alerts"]=len(bingx_announcement_alerts)
    diag["bingx_listing_priority_symbols"]=len(bingx_listing_symbols)
    diag["low_liquidity_pools_seen"]=sum(1 for rows in found.values() for pool in rows.values() if num(pool.get("liq"))<10000)
    diag["alerts_selected"]=len(final)+len(cex_confirmed)+len(bingx_announcement_alerts)+len(cex_market_change_alerts)
    diag["alerts_sent"]=sent
    diag["triangular_alerts_sent"]=triangles_sent
    diag["diagnostic_messages_sent"]=diagnostic_sent
    diag["telegram_items_sent"]=telegram_items_sent
    state["cool"]={k:v for k,v in state["cool"].items() if now-num(v)<86400}
    state["triangle_cool"]={k:v for k,v in state.get("triangle_cool",{}).items() if now-num(v)<86400}
    state["nodex"]={k:v for k,v in state["nodex"].items() if now-num(v)<NEG_CACHE_H*3600}
    state_started=time.monotonic(); save_state(state)
    stage_timings["state_save_seconds"]=round(time.monotonic()-state_started,3)
    stage_timings["total_elapsed_seconds"]=round(time.monotonic()-run_started,3)
    diag["stage_timings_seconds"]=stage_timings
    print("scan_diagnostics:",json.dumps(diag,ensure_ascii=False,sort_keys=True))
    print(f"done: {sent} alerts sent")

if __name__=="__main__":main()
