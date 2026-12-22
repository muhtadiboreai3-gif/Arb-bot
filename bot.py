"""
arb-alert v4: CEX <-> DEX Arbitrage Scanner (نسخة نظيفة شاملة)

- يبحث عن كل العملات في كل الشبكات المفعّلة
- يتحقق من عقد العملة بـ 3 طبقات (DexScreener + CoinGecko + CEX API)
- يرسل فقط الفرص الكبيرة المؤكدة
- لا يحتوي على DEX<->DEX أو CEX<->CEX (بناءً على طلبك)
"""
import os, re, sys, time, json, hmac, hashlib, threading, requests
from concurrent.futures import ThreadPoolExecutor


# ================== CONFIG ==================
def env(name, default=""):
    v = os.getenv(name)
    return v.strip() if v and v.strip() else str(default)


def envf(name, default):
    return float(env(name, default))


CHAIN_NAMES = {
    "bsc": "BSC", "base": "Base", "polygon": "Polygon", "arbitrum": "Arbitrum",
    "optimism": "Optimism", "avalanche": "Avalanche", "zksync": "zkSync Era",
    "ethereum": "Ethereum", "linea": "Linea", "mantle": "Mantle",
}
CHAINS = [c.strip().lower() for c in
          env("CHAINS", "bsc,base,polygon,arbitrum,optimism,avalanche,zksync,ethereum,linea,mantle").split(",")
          if c.strip()]
EXCHANGES = [e.strip().lower() for e in env("EXCHANGES", "bingx,lbank").split(",") if e.strip()]
EX_NAMES = {"bingx": "BingX", "lbank": "LBank"}

TRADE_SIZE = envf("TRADE_SIZE", 10)
FEES = {"bingx": envf("BINGX_FEE_PCT", 0.1), "lbank": envf("LBANK_FEE_PCT", 0.1)}
DEX_FEE = envf("DEX_FEE_PCT", 0.25)
SLIPPAGE = envf("SLIPPAGE_PCT", 0.3)
EXTRA_COST = envf("EXTRA_COST_USDT", 0.5)
GAS_ETHEREUM_MULT = envf("GAS_ETHEREUM_MULT", 6)


def gas(chain):
    return EXTRA_COST * (GAS_ETHEREUM_MULT if chain == "ethereum" else 1)


MIN_NET = envf("MIN_NET_PCT", 5)
MAX_SPREAD = envf("MAX_SPREAD_PCT", 0)
MIN_LIQ = envf("MIN_LIQUIDITY_USD", 20000)
MIN_VOL = envf("MIN_DEX_VOLUME_24H", 10000)
MIN_CEX_VOL = envf("MIN_CEX_VOLUME_24H", 50000)
MIN_TXNS = int(envf("MIN_TXNS_24H", 100))
MIN_AGE_H = envf("MIN_AGE_HOURS", 24)

MEME_MODE = env("MEME_MODE", "1") == "1"
MEME_MIN_LIQ = envf("MEME_MIN_LIQ_USD", 15000)
MEME_MIN_VOL = envf("MEME_MIN_VOL_USD", 10000)
MEME_MIN_NET = envf("MEME_MIN_NET_PCT", 8)
MEME_MIN_AGE_H = envf("MEME_MIN_AGE_H", 48)
MEME_MIN_TXNS = int(envf("MEME_MIN_TXNS", 150))
MEME_SLIPPAGE = envf("MEME_EXTRA_SLIPPAGE_PCT", 2)

REQUIRE_VERIFIED = env("REQUIRE_VERIFIED_CONTRACT", "1") == "1"
REQUIRE_CONFIRMED_NET = env("REQUIRE_CONFIRMED_NETWORK", "1") == "1"
WALLET_CONFIRM = env("WALLET_CONFIRM", "1") == "1"
WALLET_MAX = int(envf("WALLET_MAX_CHECKS", 25))

SKIP_AMBIGUOUS = env("SKIP_AMBIGUOUS", "1") == "1"
AMBIG_MIN_LIQ = envf("AMBIG_MIN_LIQ_USD", 5000)

MAX_SYMBOLS = int(envf("MAX_SYMBOLS", 8000))
MAX_ALERTS = int(envf("MAX_ALERTS", 15))
THIN_LIQ = envf("THIN_LIQ_USD", 20000)
BIG_GAP_WARN = envf("BIG_GAP_WARN_PCT", 30)
BUDGET_MIN = envf("RUN_BUDGET_MIN", 13)
COOLDOWN_MIN = envf("COOLDOWN_MIN", 60)
NEG_CACHE_H = envf("NO_DEX_CACHE_HOURS", 6)
THREADS = int(envf("THREADS", 6))
DIAG_EVERY_MIN = envf("DIAG_EVERY_MIN", 0)

BLOCKLIST = {s.strip().upper() for s in env("BLOCKLIST", "USDT,USDC,BUSD,DAI,TUSD,USDP,FDUSD").split(",")
             if s.strip()}

BINGX = "https://open-api.bingx.com"
LBANK = env("LBANK_HOST", "https://api.lbkex.com")
DEXS_SEARCH = "https://api.dexscreener.com/latest/dex/search"
STATE_FILE = "state.json"

TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")
BINGX_KEY = os.getenv("BINGX_API_KEY", "").strip()
BINGX_SECRET = os.getenv("BINGX_API_SECRET", "").strip()

PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)([A-Z][A-Z0-9]*)$")
MULT = {"1000000": 1e6, "100000": 1e5, "10000": 1e4, "1000": 1e3, "1M": 1e6}


class Limiter:
    def __init__(self, per_sec):
        self.step = 1.0 / per_sec
        self.next = 0.0
        self.lock = threading.Lock()

    def wait(self):
        with self.lock:
            now = time.time()
            delay = max(0.0, self.next - now)
            self.next = max(now, self.next) + self.step
        if delay:
            time.sleep(delay)


LIMITER_DEX = Limiter(4.5)
LIMITER_CG = Limiter(0.4)


def get(url, **params):
    r = requests.get(url, params=params, timeout=20, headers={"User-Agent": "arb-alert/4.0"})
    r.raise_for_status()
    return r.json()


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def truthy(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("true", "1", "yes")


# ================== NETWORK MAPPING ==================
def net_to_chain(name):
    n = (name or "").lower()
    if "bep20" in n or "bsc" in n or "bnb smart" in n: return "bsc"
    if "polygon" in n or "matic" in n: return "polygon"
    if "arbitrum" in n: return "arbitrum"
    if "optimism" in n or n in ("op", "op mainnet"): return "optimism"
    if "avax" in n or "avalanche" in n: return "avalanche"
    if "zksync" in n or "zk sync" in n: return "zksync"
    if "linea" in n: return "linea"
    if "mantle" in n: return "mantle"
    if "base" in n: return "base"
    if "erc20" in n or "ethereum" in n: return "ethereum"
    if "trc20" in n or "tron" in n: return "tron"
    if "solana" in n or re.search(r"\bsol\b", n): return "solana"
    return None


# ================== CEX FETCHERS ==================
def fetch_bingx():
    data = get(BINGX + "/openApi/spot/v1/ticker/24hr", timestamp=int(time.time() * 1000))
    items = data.get("data", [])
    if isinstance(items, dict):
        items = items.get("tickers", [items])
    out = {}
    for t in items:
        sym = t.get("symbol", "")
        if not sym.endswith("-USDT"): continue
        bid, ask = f(t.get("bidPrice")), f(t.get("askPrice"))
        vol = f(t.get("quoteVolume") or t.get("volume"))
        if bid > 0 and ask > 0:
            out[sym[:-5].upper()] = (bid, ask, vol, True)
    return out


def fetch_lbank():
    last = {}
    d = get(LBANK + "/v2/ticker/24hr.do", symbol="all")
    for t in d.get("data", []):
        sym = t.get("symbol", "")
        if not sym.endswith("_usdt"): continue
        tk = t.get("ticker", {})
        latest = f(tk.get("latest"))
        if latest > 0:
            last[sym[:-5].upper()] = (latest, f(tk.get("turnover")))
    book = {}
    try:
        b = get(LBANK + "/v2/supplement/ticker/bookTicker.do", symbol="all")
        for t in b.get("data", []):
            sym = t.get("symbol", "")
            if sym.endswith("_usdt"):
                book[sym[:-5].upper()] = (f(t.get("bidPrice")), f(t.get("askPrice")))
    except Exception as e:
        print("lbank bookTicker unavailable:", e, file=sys.stderr)
    out = {}
    for base, (latest, vol) in last.items():
        bid, ask = book.get(base, (0, 0))
        out[base] = (bid, ask, vol, True) if bid > 0 and ask > 0 else (latest, latest, vol, False)
    return out


FETCHERS = {"bingx": fetch_bingx, "lbank": fetch_lbank}


# ================== EXCHANGE NETWORKS ==================
def bingx_networks():
    if not (BINGX_KEY and BINGX_SECRET):
        return {}
    try:
        ts = int(time.time() * 1000)
        qs = f"recvWindow=5000&timestamp={ts}"
        sig = hmac.new(BINGX_SECRET.encode(), qs.encode(), hashlib.sha256).hexdigest()
        r = requests.get(f"{BINGX}/openApi/wallets/v1/capital/config/getall?{qs}&signature={sig}",
                         headers={"X-BX-APIKEY": BINGX_KEY}, timeout=30)
        r.raise_for_status()
        body = r.json()
        if body.get("code") not in (0, "0", None):
            print("bingx network API error:", body.get("code"), body.get("msg"), file=sys.stderr)
            return {}
        out = {}
        for coin in body.get("data") or []:
            sym = (coin.get("coin") or coin.get("name") or "").upper()
            nets = {}
            for n in coin.get("networkList") or []:
                ch = net_to_chain(n.get("network") or n.get("name"))
                if ch:
                    nets[ch] = {
                        "dep": truthy(n.get("depositEnable")),
                        "wd": truthy(n.get("withdrawEnable")),
                        "fee": f(n.get("withdrawFee")),
                        "contract": str(n.get("contractAddress") or ""),
                    }
            if sym and nets:
                out[sym] = nets
        print(f"bingx networks: {len(out)} coins")
        return out
    except Exception as e:
        print("bingx networks failed:", e, file=sys.stderr)
        return {}


def lbank_networks(sym):
    try:
        d = get(LBANK + "/v2/withdrawConfigs.do", assetCode=sym.lower())
        nets = {}
        for it in d.get("data") or []:
            ch = net_to_chain(it.get("chain"))
            if ch:
                nets[ch] = {
                    "dep": None,
                    "wd": truthy(it.get("canWithDraw")),
                    "fee": f(it.get("fee")),
                    "contract": "",
                }
        return nets or None
    except Exception as e:
        print("lbank networks failed:", sym, e, file=sys.stderr)
        return None


BINGX_NETS = {}
NET_CACHE = {}


# ================== CONTRACT VERIFICATION ==================
GECKO_CHAINS = {
    "binance-smart-chain": "bsc", "base": "base", "polygon-pos": "polygon",
    "arbitrum-one": "arbitrum", "optimistic-ethereum": "optimism",
    "avalanche": "avalanche", "zksync": "zksync", "ethereum": "ethereum",
    "linea": "linea", "mantle": "mantle",
}
GECKO_IDX = {}
GECKO_SYMS = set()
GECKO_OK = False


def load_gecko():
    global GECKO_OK
    for attempt in range(3):
        try:
            LIMITER_CG.wait()
            r = requests.get("https://api.coingecko.com/api/v3/coins/list",
                             params={"include_platform": "true"}, timeout=90,
                             headers={"User-Agent": "arb-alert/4.0"})
            if r.status_code == 429:
                time.sleep(20 * (attempt + 1))
                continue
            r.raise_for_status()
            for c in r.json():
                sym = (c.get("symbol") or "").upper()
                GECKO_SYMS.add(sym)
                for plat, addr in (c.get("platforms") or {}).items():
                    ch = GECKO_CHAINS.get(plat)
                    if ch and addr:
                        GECKO_IDX[(ch, addr.lower())] = (c.get("id"), sym, c.get("name"))
            GECKO_OK = True
            print(f"coingecko loaded: {len(GECKO_IDX)} contracts")
            return
        except Exception as e:
            print("coingecko load failed:", e, file=sys.stderr)
    print("coingecko unavailable", file=sys.stderr)


def contract_status(chain, addr, dsym):
    if not GECKO_OK:
        return "unknown", "⚠️ العقد غير موثّق (تعذر CoinGecko)"
    info = GECKO_IDX.get((chain, (addr or "").lower()))
    if info:
        if info[1] == dsym:
            return "verified", f"✅ العقد موثّق: {info[2]}"
        return "mismatch", f"❌ هذا العقد في CoinGecko لعملة أخرى: {info[2]} ({info[1]})"
    if dsym in GECKO_SYMS:
        return "mismatch", "❌ الرمز معروف في CoinGecko لكن بعقد آخر على هذه الشبكة"
    return "unknown", "⚠️ عملة غير موثّقة في CoinGecko"


def is_verified(chain, addr, dsym):
    info = GECKO_IDX.get((chain, (addr or "").lower()))
    return bool(info and info[1] == dsym)


# ================== DEX ==================
def split_multiplier(sym):
    m = PREFIX.match(sym)
    return (m.group(2), MULT[m.group(1)]) if m else (sym, 1.0)


def dex_pools(dsym):
    data = None
    for attempt in range(3):
        LIMITER_DEX.wait()
        r = requests.get(DEXS_SEARCH, params={"q": dsym}, timeout=20,
                         headers={"User-Agent": "arb-alert/4.0"})
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        data = r.json()
        break
    if data is None:
        raise RuntimeError("rate limited")
    by_chain = {}
    for p in data.get("pairs") or []:
        chain = p.get("chainId")
        if chain not in CHAINS: continue
        bt = p.get("baseToken") or {}
        if (bt.get("symbol") or "").upper() != dsym: continue
        price = f(p.get("priceUsd"))
        liq = f((p.get("liquidity") or {}).get("usd"))
        if price <= 0 or liq <= 0: continue
        tx = (p.get("txns") or {}).get("h24") or {}
        created = f(p.get("pairCreatedAt"))
        rec = {
            "price": price, "liq": liq,
            "vol": f((p.get("volume") or {}).get("h24")),
            "txn": f(tx.get("buys")) + f(tx.get("sells")),
            "age_h": (time.time() * 1000 - created) / 3.6e6 if created else 0,
            "dex": p.get("dexId"), "url": p.get("url"),
            "addr": (bt.get("address") or "").lower(),
        }
        toks = by_chain.setdefault(chain, {})
        cur = toks.get(rec["addr"])
        if cur is None or liq > cur["liq"]:
            toks[rec["addr"]] = rec
    out = {}
    for chain, toks in by_chain.items():
        ranked = sorted(toks.values(), key=lambda r: (not is_verified(chain, r["addr"], dsym), -r["liq"]))
        best = ranked[0]
        best["ambiguous"] = len(ranked) > 1 and ranked[1]["liq"] >= max(AMBIG_MIN_LIQ, 0.25 * best["liq"])
        out[chain] = best
    return out


def tier(pool):
    if pool["liq"] >= MIN_LIQ and pool["vol"] >= MIN_VOL and pool["txn"] >= MIN_TXNS and pool["age_h"] >= MIN_AGE_H:
        return "normal"
    if (MEME_MODE and pool["liq"] >= MEME_MIN_LIQ and pool["vol"] >= MEME_MIN_VOL
            and pool["age_h"] >= MEME_MIN_AGE_H and pool["txn"] >= MEME_MIN_TXNS):
        return "risky"
    return None


def net_pct(direction, ex, bid, ask, dex, liq, risky, extra_usd):
    impact = 2 * TRADE_SIZE / liq * 100
    slip = (SLIPPAGE + impact + (MEME_SLIPPAGE if risky else 0)) / 100
    fee = FEES.get(ex, 0.1) / 100
    extra = extra_usd / TRADE_SIZE * 100
    if direction == "dex2cex":
        g = bid * (1 - fee) / (dex * (1 + slip) * (1 + DEX_FEE / 100)) - 1
    else:
        g = dex * (1 - slip) * (1 - DEX_FEE / 100) / (ask * (1 + fee)) - 1
    return g * 100 - extra


# ================== WALLET QUOTES ==================
STABLE = {
    "bsc": ("0x55d398326f99059fF775485246999027B3197955", 18),
    "base": ("0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
    "polygon": ("0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
    "arbitrum": ("0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9", 6),
    "optimism": ("0x94b008aA00579c1307B0EF2c499aD98a8ce58e58", 6),
    "avalanche": ("0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7", 6),
    "zksync": ("0x493257fD37EDB34451f62EDf8D2a0C418852bA4C", 6),
    "ethereum": ("0xdAC17F958D2ee523a2206206994597C13D831ec7", 6),
    "linea": ("0xA219439258ca9da29E9Cc4cE5596924745e12B93", 6),
    "mantle": ("0x201EBa5CC46D216Ce6DC03F6a759e8E766e956aE", 6),
}
RPC = {
    "bsc": "https://bsc-dataseed.binance.org", "base": "https://mainnet.base.org",
    "polygon": "https://polygon-rpc.com", "arbitrum": "https://arb1.arbitrum.io/rpc",
    "optimism": "https://mainnet.optimism.io", "avalanche": "https://api.avax.network/ext/bc/C/rpc",
    "zksync": "https://mainnet.era.zksync.io", "ethereum": "https://ethereum-rpc.publicnode.com",
    "linea": "https://rpc.linea.build", "mantle": "https://rpc.mantle.xyz",
}
DEC_CACHE = {}


def token_decimals(chain, addr):
    key = (chain, addr.lower())
    if key not in DEC_CACHE:
        r = requests.post(RPC[chain], timeout=15, json={
            "jsonrpc": "2.0", "id": 1, "method": "eth_call",
            "params": [{"to": addr, "data": "0x313ce567"}, "latest"]
        })
        DEC_CACHE[key] = int(r.json()["result"], 16)
    return DEC_CACHE[key]


def kyber_out(chain, token_in, token_out, amount_raw):
    r = requests.get(f"https://aggregator-api.kyberswap.com/{chain}/api/v1/routes",
                     params={"tokenIn": token_in, "tokenOut": token_out, "amountIn": str(int(amount_raw))},
                     timeout=20, headers={"x-client-id": "arb-alert", "User-Agent": "arb-alert/4.0"})
    r.raise_for_status()
    return int(r.json()["data"]["routeSummary"]["amountOut"])


def wallet_net(direction, ex, sym, chain, pool, bid, ask, extra_usd):
    if chain not in STABLE:
        raise ValueError("chain not supported")
    st_addr, st_dec = STABLE[chain]
    tok = pool["addr"]
    tdec = token_decimals(chain, tok)
    _, mult = split_multiplier(sym)
    fee = FEES.get(ex, 0.1) / 100
    if direction == "dex2cex":
        out_tok = kyber_out(chain, st_addr, tok, TRADE_SIZE * 10 ** st_dec) / 10 ** tdec
        usd = out_tok / mult * bid * (1 - fee)
    else:
        tokens_cex = TRADE_SIZE / ask * (1 - fee) * mult
        usd = kyber_out(chain, tok, st_addr, tokens_cex * 10 ** tdec) / 10 ** st_dec
    return (usd / TRADE_SIZE - 1) * 100 - extra_usd / TRADE_SIZE * 100


# ================== TELEGRAM / STATE ==================
def load_json(path, default):
    try:
        with open(path) as fh:
            return json.load(fh)
    except Exception:
        return default


def send(text):
    if not TG_TOKEN or not TG_CHAT:
        print(text)
        return
    r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                      json={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True},
                      timeout=20)
    if not r.ok:
        print("telegram error:", r.text, file=sys.stderr)


def send_chunks(text, limit=3600):
    msg = ""
    for part in text.split("\n\n"):
        if len(msg) + len(part) > limit and msg:
            send(msg)
            msg = ""
        msg += part + "\n\n"
    if msg.strip():
        send(msg)


# ================== VERIFY NETWORK ==================
def verify(ex, sym, chain, direction, addr, ask):
    key = (ex, sym)
    if key not in NET_CACHE:
        if ex == "bingx":
            NET_CACHE[key] = BINGX_NETS.get(sym)
        elif ex == "lbank":
            NET_CACHE[key] = lbank_networks(sym)
        else:
            NET_CACHE[key] = None
    nets = NET_CACHE.get(key)
    if nets is None:
        return None if REQUIRE_CONFIRMED_NET else {"status": "unknown", "fee_usd": 0.0, "match": None}
    n = nets.get(chain)
    if not n:
        return None
    if direction == "dex2cex" and n["dep"] is False:
        return None
    if direction == "cex2dex" and n["wd"] is False:
        return None
    contract, match = n.get("contract", "").lower(), None
    if contract and addr:
        match = contract == addr.lower()
        if not match:
            return None
    fee_usd = n["fee"] * ask if direction == "cex2dex" else 0.0
    return {"status": "confirmed", "fee_usd": fee_usd, "match": match}


def wallet_confirm(alerts):
    out, checked = [], 0
    for a in alerts:
        net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v = a
        if checked >= WALLET_MAX or chain not in STABLE:
            out.append(a)
            continue
        checked += 1
        extra = gas(chain) + (v["fee_usd"] if direction == "cex2dex" else 0)
        try:
            wn = wallet_net(direction, ex, sym, chain, pool, bid, ask, extra)
        except Exception as e:
            print("wallet quote failed", sym, chain, e, file=sys.stderr)
            v["wallet"] = "لم أتمكن من تأكيدها بعرض سعر المحفظة"
            out.append(a)
            continue
        if wn <= 0:
            continue
        v["wallet"] = f"✅ مؤكدة بعرض سعر المحفظة (KyberSwap): صافي {wn:+.2f}%"
        out.append((wn,) + tuple(a[1:]))
    return out


# ================== DIAGNOSTICS ==================
def diag_report(diag, near, wide, state, now):
    print("diag:", json.dumps(diag))
    if DIAG_EVERY_MIN <= 0 or now - state.get("last_diag", 0) < DIAG_EVERY_MIN * 60 - 120:
        return
    state["last_diag"] = now
    low = diag["pools"] - diag["tier_pass"]
    lines = [
        "🔎 تقرير الفحص (لماذا لا توجد فرص؟)",
        f"عملات فُحصت: {diag['symbols']} (بحث DEX: {diag['lookups']})",
        f"لها بركة DEX: {diag['with_pool']}",
        f"برك استُبعدت لضعف السيولة/الحجم: {low}",
        f"عقود ملتبسة: {diag['ambiguous']}",
        f"قُورنت بسعر المنصة: {diag['evaluated']}",
        f"فروق فوق الحد: {diag['too_wide']}",
        f"تجاوزت حد الربح: {diag['above_thr']} | رُفضت بسبب الشبكة: {diag['no_network']}",
        f"عقد غير مطابق: {diag['mismatch']} | عقد غير موثّق: {diag['unverified']}",
    ]
    near.sort(key=lambda r: -r[0])
    if near:
        lines.append("")
        lines.append("أقرب 5 فروق:")
        for net, sym, ex, chain, gap, liq in near[:5]:
            lines.append(f"- {sym} ({EX_NAMES.get(ex, ex)}/{CHAIN_NAMES.get(chain, chain)}): "
                         f"صافي {net:+.1f}% | فرق {gap:.1f}% | سيولة ${liq:,.0f}")
    wide.sort(reverse=True)
    if wide:
        lines.append("")
        lines.append("أكبر فروق استُبعدت:")
        for gap, sym, ex, chain, liq in wide[:3]:
            lines.append(f"- {sym} ({EX_NAMES.get(ex, ex)}/{CHAIN_NAMES.get(chain, chain)}): "
                         f"فرق {gap:.0f}% | سيولة ${liq:,.0f}")
    send("\n".join(lines))


# ================== MAIN ==================
def main():
    global BINGX_NETS
    state = load_json(STATE_FILE, {})
    state.setdefault("cool", {})
    state.setdefault("nodex", {})
    now = time.time()

    # 1) اجلب أسعار CEX
    books = {}
    for ex in EXCHANGES:
        fn = FETCHERS.get(ex)
        if not fn:
            continue
        try:
            books[ex] = fn()
            print(f"{ex}: {len(books[ex])} USDT pairs")
        except Exception as e:
            print(f"{ex} fetch failed: {e}", file=sys.stderr)
    if not books:
        sys.exit(1)

    # 2) شبكات BingX
    BINGX_NETS = bingx_networks() if "bingx" in books else {}

    # 3) CoinGecko للتحقق من العقود
    load_gecko()

    # 4) فلترة الرموز
    top_vol = {}
    for bk in books.values():
        for s, v in bk.items():
            top_vol[s] = max(top_vol.get(s, 0), v[2])
    symbols = [s for s in sorted(top_vol, key=top_vol.get, reverse=True)
               if s not in BLOCKLIST and split_multiplier(s)[0] not in BLOCKLIST
               and top_vol[s] >= MIN_CEX_VOL][:MAX_SYMBOLS]

    dsyms = list(dict.fromkeys(split_multiplier(s)[0] for s in symbols))
    todo = [d for d in dsyms if now - state["nodex"].get(d, 0) > NEG_CACHE_H * 3600]
    print(f"symbols: {len(symbols)}, dex lookups: {len(todo)}, chains: {CHAINS}")

    # 5) بحث DEX
    cache = {d: {} for d in dsyms}
    t_start = time.time()
    skipped = [0]

    def work(d):
        if time.time() - t_start > BUDGET_MIN * 60:
            skipped[0] += 1
            return d, None
        try:
            return d, dex_pools(d)
        except Exception as e:
            print("dex error", d, e, file=sys.stderr)
            return d, None

    with ThreadPoolExecutor(max_workers=THREADS) as ex_pool:
        for d, res in ex_pool.map(work, todo):
            if res is None:
                continue
            cache[d] = res
            if not res:
                state["nodex"][d] = now
    for d in dsyms:
        if cache[d]:
            state["nodex"].pop(d, None)
    if skipped[0]:
        print(f"time budget: {skipped[0]} lookups deferred")

    # 6) البحث عن الفرص
    alerts = []
    near = []
    wide = []
    diag = {"symbols": len(symbols), "lookups": len(todo),
            "with_pool": sum(1 for d in dsyms if cache[d]),
            "pools": 0, "tier_pass": 0, "ambiguous": 0, "evaluated": 0,
            "too_wide": 0, "above_thr": 0, "no_network": 0,
            "mismatch": 0, "unverified": 0}

    for sym in symbols:
        dsym, mult = split_multiplier(sym)
        for chain, pool in cache.get(dsym, {}).items():
            diag["pools"] += 1
            t = tier(pool)
            if not t:
                continue
            diag["tier_pass"] += 1
            if pool["ambiguous"] and SKIP_AMBIGUOUS:
                diag["ambiguous"] += 1
                continue
            risky = t == "risky"
            dex_price = pool["price"] * mult
            thr = MEME_MIN_NET if risky else MIN_NET
            for ex, bk in books.items():
                if sym not in bk or bk[sym][2] < MIN_CEX_VOL:
                    continue
                bid, ask, _, exact = bk[sym]
                mid = (bid + ask) / 2
                gap = abs(dex_price / mid - 1) * 100
                if MAX_SPREAD > 0 and gap > MAX_SPREAD:
                    diag["too_wide"] += 1
                    wide.append((gap, sym, ex, chain, pool["liq"]))
                    continue
                diag["evaluated"] += 1
                best_near = max(
                    net_pct(d, ex, bid, ask, dex_price, pool["liq"], risky, gas(chain))
                    for d in ("dex2cex", "cex2dex")
                )
                near.append((best_near, sym, ex, chain, gap, pool["liq"]))
                for direction in ("dex2cex", "cex2dex"):
                    net = net_pct(direction, ex, bid, ask, dex_price, pool["liq"], risky, gas(chain))
                    if net < thr or net <= 0:
                        continue
                    diag["above_thr"] += 1
                    v = verify(ex, sym, chain, direction, pool["addr"], ask)
                    if v is None:
                        diag["no_network"] += 1
                        continue
                    if v["fee_usd"]:
                        net = net_pct(direction, ex, bid, ask, dex_price, pool["liq"], risky,
                                      gas(chain) + v["fee_usd"])
                        if net < thr or net <= 0:
                            continue
                    # تحقق العقد
                    cs, ctext = contract_status(chain, pool["addr"], dsym)
                    if v.get("match") is True:
                        cs, ctext = "verified", "✅ العقد مطابق لما في المنصة"
                    if cs == "mismatch":
                        diag["mismatch"] += 1
                        continue
                    if cs != "verified" and REQUIRE_VERIFIED:
                        diag["unverified"] += 1
                        continue
                    v["contract"] = ctext
                    key = f"{ex}:{sym}:{chain}:{direction}"
                    if now - state["cool"].get(key, 0) < COOLDOWN_MIN * 60:
                        continue
                    state["cool"][key] = now
                    alerts.append((net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v))

    alerts.sort(key=lambda a: -a[0])
    if WALLET_CONFIRM:
        alerts = wallet_confirm(alerts)
        alerts.sort(key=lambda a: -a[0])

    # 7) إرسال التنبيهات
    blocks = []
    for i, (net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v) in enumerate(alerts[:MAX_ALERTS], 1):
        exn, chn = EX_NAMES.get(ex, ex), CHAIN_NAMES.get(chain, chain)
        gap = abs(dex_price / ((bid + ask) / 2) - 1) * 100
        if direction == "dex2cex":
            label = f"اشتر من DEX ← بع في {exn}"
            need = f"ستودع {sym} على شبكة {chn} في {exn}"
        else:
            label = f"اشتر من {exn} ← بع في DEX"
            need = f"ستسحب {sym} من {exn} على شبكة {chn}"
        lines = [
            f"{i}) {sym} | {exn} ↔ {chn} ({pool['dex']})",
            f"{label}",
            f"صافي {net:+.2f}% (نحو {net * TRADE_SIZE / 100:.2f}$ على {TRADE_SIZE:g}$) | فرق إجمالي {gap:.1f}%",
            f"{exn}: bid {bid} / ask {ask}" + ("" if exact else " (تقريبي)") + f" | DEX: {dex_price:.8g}",
            f"سيولة ${pool['liq']:,.0f} | حجم 24س ${pool['vol']:,.0f} | عمر {pool['age_h']:.0f} ساعة",
            f"العقد: {pool['addr']}",
            pool["url"] or "",
        ]
        flags = []
        if pool["liq"] < THIN_LIQ:
            flags.append("⚠️ سيولة ضعيفة")
        if gap > BIG_GAP_WARN:
            flags.append("⚠️ فرق كبير جداً (غالباً أصل مختلف)")
        if pool["ambiguous"]:
            flags.append("⚠️ أكثر من عقد بنفس الرمز")
        if v.get("contract"):
            flags.append(v["contract"])
        if v.get("wallet"):
            flags.append(v["wallet"])
        if v["status"] == "confirmed":
            flags.append(f"✅ الشبكة مؤكدة ({need})")
            if v["fee_usd"]:
                flags.append(f"رسوم السحب {v['fee_usd']:.2f}$")
            if v["match"]:
                flags.append("✅ العقد مطابق للمنصة")
        else:
            flags.append(f"الشبكة غير مؤكدة: {need}")
        lines.append(" | ".join(flags))
        blocks.append("\n".join(lines))

    if blocks:
        title = f"📈 فرص أربتراج مؤكدة ({len(blocks)} فرصة)\n\n"
        send_chunks(title + "\n\n".join(blocks))
    else:
        print("no alerts this run")

    # 8) التقرير التشخيصي
    diag_report(diag, near, wide, state, now)

    # 9) حفظ state
    state["cool"] = {k: t for k, t in state["cool"].items() if now - t < 86400}
    state["nodex"] = {k: t for k, t in state["nodex"].items() if now - t < NEG_CACHE_H * 3600}
    with open(STATE_FILE, "w") as fh:
        json.dump(state, fh)
    print(f"Done. Alerts sent: {min(len(alerts), MAX_ALERTS)}")


if __name__ == "__main__":
    main()
