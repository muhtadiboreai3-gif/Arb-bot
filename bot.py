"""Arbitrage alert bot v3: CEX (BingX, LBank) <-> DEX (DexScreener data).
Alert only: no wallet, no trading. API keys (optional) are read-only.
"""
import os, re, sys, time, json, hmac, hashlib, threading, requests
from concurrent.futures import ThreadPoolExecutor


def env(name, default):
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
          env("CHAINS", "bsc,base,polygon,arbitrum,optimism,avalanche,zksync").split(",") if c.strip()]
EXCHANGES = [e.strip().lower() for e in env("EXCHANGES", "bingx,lbank").split(",") if e.strip()]
EX_NAMES = {"bingx": "BingX", "lbank": "LBank"}


def chain_name(c):
    return CHAIN_NAMES.get(c, c.upper())


TRADE_SIZE = envf("TRADE_SIZE", 10)
FEES = {"bingx": envf("BINGX_FEE_PCT", 0.1), "lbank": envf("LBANK_FEE_PCT", 0.1)}
DEX_FEE = envf("DEX_FEE_PCT", 0.25)
SLIPPAGE = envf("SLIPPAGE_PCT", 0.3)
EXTRA_COST = envf("EXTRA_COST_USDT", 0.5)      # gas etc. (withdraw fee added when known)
MIN_NET = envf("MIN_NET_PCT", 0)                 # 0 = any positive net profit
MAX_SPREAD = envf("MAX_SPREAD_PCT", 0)             # 0 = no cap
MIN_LIQ = envf("MIN_LIQUIDITY_USD", 0)
MIN_VOL = envf("MIN_DEX_VOLUME_24H", 0)
MIN_CEX_VOL = envf("MIN_CEX_VOLUME_24H", 0)

MEME_MODE = env("MEME_MODE", "1") == "1"
MEME_MIN_LIQ = envf("MEME_MIN_LIQUIDITY_USD", 15000)
MEME_MIN_VOL = envf("MEME_MIN_DEX_VOLUME_24H", 10000)
MEME_MIN_AGE_H = envf("MEME_MIN_AGE_HOURS", 48)
MEME_MIN_TXNS = envf("MEME_MIN_TXNS_24H", 150)
MEME_MIN_NET = envf("MEME_MIN_NET_PCT", 0)
MEME_SLIPPAGE = envf("MEME_EXTRA_SLIPPAGE_PCT", 2)
MEME_MAX_SPREAD = envf("MEME_MAX_SPREAD_PCT", 0)

SKIP_AMBIGUOUS = env("SKIP_AMBIGUOUS", "0") == "1"
REQUIRE_CONFIRMED = env("REQUIRE_CONFIRMED_NETWORK", "0") == "1"
AMBIG_MIN_LIQ = 5000
MAX_SYMBOLS = int(envf("MAX_SYMBOLS", 6000))
MAX_ALERTS = int(envf("MAX_ALERTS", 15))
THIN_LIQ = envf("THIN_LIQUIDITY_USD", 20000)      # only used to label/penalise thin pools
BIG_GAP_WARN = envf("BIG_GAP_WARN_PCT", 30)        # label only, never skips
BUDGET_MIN = envf("RUN_BUDGET_MIN", 13)            # stop new DEX lookups after this many minutes
COOLDOWN_MIN = envf("COOLDOWN_MIN", 60)
NEG_CACHE_H = envf("NO_DEX_CACHE_HOURS", 6)
THREADS = int(envf("THREADS", 6))

# price-mover alerts (exchange prices rising fast) + periodic top-gainers digest
PUMP_ALERTS = env("PUMP_ALERTS", "1") == "1"
PUMP_PCT = envf("PUMP_PCT", 5)                  # rise % within PUMP_WINDOW_MIN
PUMP_WINDOW_MIN = envf("PUMP_WINDOW_MIN", 15)
PUMP_PCT_1H = envf("PUMP_PCT_1H", 10)           # rise % within 60 minutes
PUMP_COOLDOWN_MIN = envf("PUMP_COOLDOWN_MIN", 30)
PUMP_TOP = int(envf("PUMP_TOP", 5))                  # only the top N risers per run
PUMP_SHOW_DEX = env("PUMP_SHOW_DEX", "0") == "1"
MOVER_MAX_SPREAD = envf("MOVER_MAX_SPREAD_PCT", 0)    # 0 = never skip a coin for a wide bid/ask gap
MOVER_MIN_VOL = envf("MOVER_MIN_VOLUME_24H", 0)       # 0 = every coin
DIGEST_EVERY_MIN = envf("DIGEST_EVERY_MIN", 60)       # 0 = off
DIGEST_TOP = int(envf("DIGEST_TOP", 10))
HIST_MIN = 65

# wallet-style swap quotes (aggregator route, like the swap screen inside a crypto wallet)
WALLET_CONFIRM = env("WALLET_CONFIRM", "1") == "1"
WALLET_MAX = int(envf("WALLET_MAX_CHECKS", 25))

# extra search types: exchange<->exchange (BingX vs LBank) and DEX<->DEX
CC_ENABLED = env("CC_ENABLED", "1") == "1"
CC_ONLY_NO_DEX = env("CC_ONLY_NO_DEX", "0") == "1"   # 1 = only coins that have no DEX pool
DD_ENABLED = env("DD_ENABLED", "1") == "1"
DD_COST = envf("DD_COST_USDT", 0.4)                   # gas for two swaps on one chain
BRIDGE_COST = envf("BRIDGE_COST_USDT", 1.5)           # extra when the two legs are on different chains
DD_CROSS_ANY = env("DD_CROSS_ANY", "0") == "1"        # also compare same symbol with different contracts
DD_DISCOVERY = env("DD_DISCOVERY", "1") == "1"        # also scan DexScreener boosted/new tokens
MAX_EXTRA_ALERTS = int(envf("MAX_EXTRA_ALERTS", 12))
DD = {}   # dsym -> compact list of DEX pools (filled by dex_pools)
DIAG_EVERY_MIN = envf("DIAG_EVERY_MIN", 60)           # scan report cadence, 0 = off

# new-listing detection: instant DEX lookup when a coin first appears on the exchange
LISTING_ALERTS = env("LISTING_ALERTS", "1") == "1"
LISTING_EXCHANGES = [e.strip().lower() for e in env("LISTING_EXCHANGES", "bingx").split(",") if e.strip()]
MAX_LISTING_ALERTS = int(envf("MAX_LISTING_ALERTS", 5))
CHG = {}  # exchange -> {SYMBOL: 24h change %}
BLOCKLIST = {s.strip().upper() for s in env("BLOCKLIST", "CFX,ACT,SCR,ZK").split(",") if s.strip()}

BINGX = "https://open-api.bingx.com"
LBANK = env("LBANK_HOST", "https://api.lbkex.com")
DEXS = "https://api.dexscreener.com/latest/dex/search"
STATE_FILE = "state.json"
ALLOWED_FILE = "allowed.json"

TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")
BINGX_KEY = os.getenv("BINGX_API_KEY", "").strip()
BINGX_SECRET = os.getenv("BINGX_API_SECRET", "").strip()

PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)([A-Z][A-Z0-9]*)$")
MULT = {"1000000": 1e6, "100000": 1e5, "10000": 1e4, "1000": 1e3, "1M": 1e6}


class Limiter:
    def __init__(self, per_sec):
        self.step, self.next, self.lock = 1.0 / per_sec, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.time()
            delay = max(0.0, self.next - now)
            self.next = max(now, self.next) + self.step
        if delay:
            time.sleep(delay)


LIMITER = Limiter(4.5)  # DexScreener search allows ~300/min


def get(url, **params):
    r = requests.get(url, params=params, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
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


# ---------- exchange network names -> chain ids ----------
def net_to_chain(name):
    n = (name or "").lower()
    if "bep20" in n or "bsc" in n or "bnb smart" in n:
        return "bsc"
    if "polygon" in n or "matic" in n:
        return "polygon"
    if "arbitrum" in n:
        return "arbitrum"
    if "optimism" in n or n in ("op", "op mainnet"):
        return "optimism"
    if "avax" in n or "avalanche" in n:
        return "avalanche"
    if "zksync" in n or "zk sync" in n:
        return "zksync"
    if "linea" in n:
        return "linea"
    if "mantle" in n:
        return "mantle"
    if "base" in n:
        return "base"
    if "erc20" in n or "ethereum" in n:
        return "ethereum"
    if "trc20" in n or "tron" in n:
        return "tron"
    if "solana" in n or re.search(r"\bsol\b", n):
        return "solana"
    if re.search(r"\bton\b", n):
        return "ton"
    if re.search(r"\b(sui|aptos|near)\b", n):
        return re.search(r"\b(sui|aptos|near)\b", n).group(1)
    return None


# ---------- CEX price fetchers: {BASE: (bid, ask, quote_volume, exact_book)} ----------
def fetch_bingx():
    data = get(BINGX + "/openApi/spot/v1/ticker/24hr", timestamp=int(time.time() * 1000))
    items = data.get("data", [])
    if isinstance(items, dict):
        items = items.get("tickers", [items])
    out = {}
    for t in items:
        sym = t.get("symbol", "")
        if not sym.endswith("-USDT"):
            continue
        bid, ask = f(t.get("bidPrice")), f(t.get("askPrice"))
        vol = f(t.get("quoteVolume") or t.get("volume"))
        if bid > 0 and ask > 0:
            base = sym[:-5].upper()
            out[base] = (bid, ask, vol, True)
            chg = f(str(t.get("priceChangePercent") or "").replace("%", ""))
            if not chg:
                o, last_p = f(t.get("openPrice")), f(t.get("lastPrice"))
                if o > 0 and last_p > 0:
                    chg = (last_p / o - 1) * 100
            CHG.setdefault("bingx", {})[base] = chg
    return out


def fetch_lbank():
    last = {}
    d = get(LBANK + "/v2/ticker/24hr.do", symbol="all")
    for t in d.get("data", []):
        sym = t.get("symbol", "")
        if not sym.endswith("_usdt"):
            continue
        tk = t.get("ticker", {})
        latest = f(tk.get("latest"))
        if latest > 0:
            last[sym[:-5].upper()] = (latest, f(tk.get("turnover")))
            CHG.setdefault("lbank", {})[sym[:-5].upper()] = f(tk.get("change"))
    book = {}
    try:
        b = get(LBANK + "/v2/supplement/ticker/bookTicker.do", symbol="all")
        for t in b.get("data", []):
            sym = t.get("symbol", "")
            if sym.endswith("_usdt"):
                book[sym[:-5].upper()] = (f(t.get("bidPrice")), f(t.get("askPrice")))
    except Exception as e:
        print("lbank bookTicker unavailable, using last price:", e, file=sys.stderr)
    out = {}
    for base, (latest, vol) in last.items():
        bid, ask = book.get(base, (0, 0))
        out[base] = (bid, ask, vol, True) if bid > 0 and ask > 0 else (latest, latest, vol, False)
    return out


FETCHERS = {"bingx": fetch_bingx, "lbank": fetch_lbank}


# ---------- exchange deposit/withdraw networks ----------
def bingx_networks():
    """{SYM: {chain: {dep, wd, fee, contract}}} from BingX (needs read-only API key)."""
    if not (BINGX_KEY and BINGX_SECRET):
        return {}
    try:
        qs = f"timestamp={int(time.time() * 1000)}"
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
                    nets[ch] = {"dep": truthy(n.get("depositEnable")), "wd": truthy(n.get("withdrawEnable")),
                                "fee": f(n.get("withdrawFee")),
                                "contract": str(n.get("contractAddress") or "")}
            if sym and nets:
                out[sym] = nets
        print(f"bingx networks loaded for {len(out)} coins")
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
                nets[ch] = {"dep": None, "wd": truthy(it.get("canWithDraw")),
                            "fee": f(it.get("fee")), "contract": ""}
        return nets or None
    except Exception as e:
        print("lbank networks failed:", sym, e, file=sys.stderr)
        return None


NET_CACHE = {}
BINGX_NETS = {}


def get_networks(ex, sym):
    key = (ex, sym)
    if key not in NET_CACHE:
        if ex == "bingx":
            NET_CACHE[key] = BINGX_NETS.get(sym)
        elif ex == "lbank":
            NET_CACHE[key] = lbank_networks(sym)
        else:
            NET_CACHE[key] = None
    return NET_CACHE[key]


def verify(ex, sym, chain, direction, addr, mid):
    """None = not feasible. Otherwise dict with status (confirmed/unknown)."""
    nets = get_networks(ex, sym)
    if nets is None:
        return None if REQUIRE_CONFIRMED else {"status": "unknown", "fee_usd": 0.0, "match": None}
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
    fee_usd = n["fee"] * mid if direction == "cex2dex" else 0.0
    return {"status": "confirmed", "fee_usd": fee_usd, "match": match}


# ---------- DEX ----------
def split_multiplier(sym):
    m = PREFIX.match(sym)
    return (m.group(2), MULT[m.group(1)]) if m else (sym, 1.0)


def dex_pools(dsym):
    data = None
    for attempt in range(3):
        LIMITER.wait()
        r = requests.get(DEXS, params={"q": dsym}, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        data = r.json()
        break
    if data is None:
        raise RuntimeError("rate limited")
    by_chain, ddl = {}, []
    for p in data.get("pairs") or []:
        chain = p.get("chainId")
        if chain not in CHAINS:
            continue
        bt = p.get("baseToken") or {}
        if (bt.get("symbol") or "").upper() != dsym:
            continue
        rr = dd_rec(p)
        if rr:
            ddl.append(rr)
        price = f(p.get("priceUsd"))
        liq = f((p.get("liquidity") or {}).get("usd"))
        if price <= 0 or liq <= 0:
            continue
        tx = (p.get("txns") or {}).get("h24") or {}
        created = f(p.get("pairCreatedAt"))
        rec = {
            "price": price, "liq": liq, "vol": f((p.get("volume") or {}).get("h24")),
            "txn": f(tx.get("buys")) + f(tx.get("sells")),
            "age_h": (time.time() * 1000 - created) / 3.6e6 if created else 0,
            "dex": p.get("dexId"), "url": p.get("url"), "addr": bt.get("address"),
        }
        toks = by_chain.setdefault(chain, {})
        cur = toks.get(rec["addr"])
        if cur is None or liq > cur["liq"]:
            toks[rec["addr"]] = rec
    DD[dsym] = ddl
    out = {}
    for chain, toks in by_chain.items():
        ranked = sorted(toks.values(), key=lambda r: -r["liq"])
        best = ranked[0]
        best["ambiguous"] = len(ranked) > 1 and ranked[1]["liq"] >= max(AMBIG_MIN_LIQ, 0.25 * best["liq"])
        out[chain] = best
    return out


def tier(pool):
    if pool["liq"] >= MIN_LIQ and pool["vol"] >= MIN_VOL:
        return "risky" if pool["liq"] < THIN_LIQ else "normal"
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


# ---------- state / telegram ----------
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
                      json={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True}, timeout=20)
    if not r.ok:
        print("Telegram error:", r.text, file=sys.stderr)


def allowed_ok(allowed, sym, chain):
    if not allowed:
        return True
    chains = allowed.get(sym)
    return bool(chains) and chain_name(chain).lower() in [c.lower() for c in chains]


def new_listings(books, state, now):
    """Detect coins that newly appeared on an exchange and look them up on DEXes at once."""
    known = state.setdefault("known", {})
    for ex in LISTING_EXCHANGES:
        bk = books.get(ex)
        if not bk:
            continue
        cur, prev = set(bk), known.get(ex)
        known[ex] = sorted(cur | set(prev or []))
        if prev is None or not LISTING_ALERTS:
            continue  # first run only records the baseline
        for sym in sorted(cur - set(prev))[:MAX_LISTING_ALERTS]:
            bid, ask, vol, _ = bk[sym]
            mid = (bid + ask) / 2
            dsym, mult = split_multiplier(sym)
            try:
                pools = dex_pools(dsym)
            except Exception as e:
                print("listing dex error", sym, e, file=sys.stderr)
                pools = {}
            exn = EX_NAMES.get(ex, ex)
            lines = [f"🆕 عملة جديدة في {exn}: {sym}/USDT",
                     f"السعر: bid {bid} / ask {ask}",
                     f"حجم 24س حتى الآن: ${vol:,.0f}"]
            ranked = sorted(pools.items(), key=lambda cp: -cp[1]["liq"])[:3]
            if ranked:
                for chain, p in ranked:
                    dp = p["price"] * mult
                    lines.append(f"- {chain_name(chain)} ({p['dex']}): {dp:.8g} | الفرق عن {exn} {(dp / mid - 1) * 100:+.1f}%"
                                 f" | سيولة ${p['liq']:,.0f} | عمر البركة {p['age_h']:.0f} ساعة")
                    lines.append(f"  العقد: {p['addr']}")
                    lines.append(f"  {p['url'] or ''}")
                if any(p["ambiguous"] for _, p in ranked):
                    lines.append("⚠️ يوجد أكثر من عقد بنفس الرمز على بعض الشبكات؛ تأكد من العقد الصحيح.")
            else:
                lines.append("لم أجد لها بركة على شبكات DEX المفعّلة (قد لا تكون ظهرت بعد).")
            nets = BINGX_NETS.get(sym) if ex == "bingx" else None
            if nets:
                lines.append("شبكات " + exn + " لها: " + "، ".join(chain_name(c) for c in nets))
            lines.append("العملات الجديدة شديدة التقلب وقليلة السيولة؛ تحقق من العقد والشبكة قبل أي قرار.")
            send("\n".join(lines))


def movers(books, cache, state, now):
    """Alert on fast price rises on the exchanges + periodic top-gainers digest."""
    if not PUMP_ALERTS and DIGEST_EVERY_MIN <= 0:
        return
    old, new = state.get("hist", {}), {}
    risers, rows, spreads = [], [], {}
    for ex, bk in books.items():
        for sym, (bid, ask, vol, _) in bk.items():
            if vol < MOVER_MIN_VOL:
                continue
            mid = (bid + ask) / 2
            if mid <= 0 or (MOVER_MAX_SPREAD > 0 and bid > 0 and (ask / bid - 1) * 100 > MOVER_MAX_SPREAD):
                continue
            key = f"{ex}:{sym}"
            arr = [p for p in old.get(key, []) if now - p[0] <= HIST_MIN * 60]
            best = None
            for win, thr in ((PUMP_WINDOW_MIN, PUMP_PCT), (60, PUMP_PCT_1H)):
                pts = [p for p in arr if 180 <= now - p[0] <= win * 60]
                if not pts:
                    continue
                base = min(pts, key=lambda p: p[0])
                rise = (mid / base[1] - 1) * 100
                if rise >= thr and (best is None or rise > best[0]):
                    best = (rise, win, base[1])
            rise60 = None
            if arr:
                first = min(arr, key=lambda p: p[0])
                if now - first[0] >= 1800:
                    rise60 = (mid / first[1] - 1) * 100
            if best:
                risers.append((best[0], best[1], best[2], sym, ex, vol, mid))
                spreads[(ex, sym)] = (ask / bid - 1) * 100 if bid > 0 else 0.0
            rows.append((CHG.get(ex, {}).get(sym, 0.0), sym, ex, vol, mid, rise60))
            arr.append([int(now), mid])
            new[key] = arr[-15:]
    state["hist"] = new

    if PUMP_ALERTS:
        risers.sort(reverse=True)
        top = []
        for r in risers:
            ckey = f"pump:{r[4]}:{r[3]}"
            if now - state["cool"].get(ckey, 0) < PUMP_COOLDOWN_MIN * 60:
                continue
            top.append(r)
            if len(top) >= PUMP_TOP:
                break
        if top:
            lines = ["🚀 أعلى العملات ارتفاعاً الآن في المنصات"]
            for i, (rise, win, base_px, sym, ex, vol, mid) in enumerate(top, 1):
                state["cool"][f"pump:{ex}:{sym}"] = now
                lines.append(f"{i}) {sym} {rise:+.1f}% خلال {win:g} د ({EX_NAMES.get(ex, ex)})")
                sp = spreads.get((ex, sym), 0.0)
                lines.append(f"   السعر {mid:.8g} (قبل {base_px:.8g}) | 24س {CHG.get(ex, {}).get(sym, 0.0):+.1f}% | حجم ${vol:,.0f}"
                             + (f" | فرق البيع/الشراء {sp:.1f}%" if sp >= 3 else ""))
                if PUMP_SHOW_DEX:
                    dsym, mult = split_multiplier(sym)
                    pools = [(c, p) for c, p in cache.get(dsym, {}).items() if tier(p)]
                    if pools:
                        c, p = max(pools, key=lambda cp: cp[1]["liq"])
                        dp = p["price"] * mult
                        lines.append(f"   DEX {chain_name(c)}: {dp:.8g} ({(dp / mid - 1) * 100:+.1f}% عن المنصة)")
            send("\n".join(lines))

    if DIGEST_EVERY_MIN > 0 and now - state.get("last_digest", 0) >= DIGEST_EVERY_MIN * 60 - 120:
        state["last_digest"] = now
        best_by_sym = {}
        for chg, sym, ex, vol, mid, r60 in rows:
            if sym not in best_by_sym or chg > best_by_sym[sym][0]:
                best_by_sym[sym] = (chg, sym, ex, vol)
        top24 = sorted(best_by_sym.values(), reverse=True)[:DIGEST_TOP]
        msg = [f"📊 أعلى {len(top24)} ارتفاعاً خلال 24 ساعة (حجم لا يقل عن ${MOVER_MIN_VOL:,.0f})"]
        for i, (chg, sym, ex, vol) in enumerate(top24, 1):
            msg.append(f"{i}) {sym} {chg:+.1f}% ({EX_NAMES.get(ex, ex)}) حجم ${vol:,.0f}")
        hourly = sorted([(r60, sym, ex) for _, sym, ex, _, _, r60 in rows if r60 is not None], reverse=True)[:5]
        if hourly:
            msg.append("")
            msg.append("الأعلى حركة آخر ساعة تقريباً:")
            for r60, sym, ex in hourly:
                msg.append(f"- {sym} {r60:+.1f}% ({EX_NAMES.get(ex, ex)})")
        if top24:
            send("\n".join(msg))



def dd_rec(p):
    chain = p.get("chainId")
    bt = p.get("baseToken") or {}
    price = f(p.get("priceUsd"))
    liq = f((p.get("liquidity") or {}).get("usd"))
    if chain not in CHAINS or price <= 0 or liq <= 0 or not bt.get("address"):
        return None
    return {"chain": chain, "addr": bt["address"], "sym": (bt.get("symbol") or "").upper(),
            "dex": p.get("dexId"), "pair": p.get("pairAddress"), "price": price, "liq": liq,
            "vol": f((p.get("volume") or {}).get("h24")), "url": p.get("url"),
            "quote": (p.get("quoteToken") or {}).get("symbol")}


def dd_net(lo, hi, cost):
    s_lo = SLIPPAGE / 100 + 2 * TRADE_SIZE / lo["liq"]
    s_hi = SLIPPAGE / 100 + 2 * TRADE_SIZE / hi["liq"]
    buy = lo["price"] * (1 + s_lo) * (1 + DEX_FEE / 100)
    sell = hi["price"] * (1 - s_hi) * (1 - DEX_FEE / 100)
    return (sell / buy - 1) * 100 - cost / TRADE_SIZE * 100


def best_pair(rs, cost):
    best = None
    for lo in rs:
        for hi in rs:
            if lo is hi or hi["price"] <= lo["price"] or lo.get("pair") == hi.get("pair"):
                continue
            n = dd_net(lo, hi, cost)
            if best is None or n > best[0]:
                best = (n, lo, hi)
    return best


def dd_opps(sym, recs):
    """DEX<->DEX opportunities for one symbol. Only positive net is returned."""
    out, groups = [], {}
    for r in recs:
        groups.setdefault((r["chain"], r["addr"].lower()), []).append(r)
    # 1) same token, same chain, different pools (one chain, two swaps)
    for (chain, addr), rs in groups.items():
        rs = sorted(rs, key=lambda r: -r["liq"])[:6]
        b = best_pair(rs, DD_COST)
        if b and b[0] > 0:
            out.append({"kind": "same", "sym": sym, "net": b[0], "lo": b[1], "hi": b[2]})
    # 2) same contract address on two chains (needs a bridge)
    by_addr = {}
    for r in recs:
        d = by_addr.setdefault(r["addr"].lower(), {})
        if r["chain"] not in d or r["liq"] > d[r["chain"]]["liq"]:
            d[r["chain"]] = r
    for addr, d in by_addr.items():
        if len(d) > 1:
            b = best_pair(list(d.values()), DD_COST + BRIDGE_COST)
            if b and b[0] > 0:
                out.append({"kind": "cross", "sym": sym, "net": b[0], "lo": b[1], "hi": b[2]})
    # 3) optional: same symbol, different contracts on different chains (identity unverified)
    if DD_CROSS_ANY:
        by_chain = {}
        for r in recs:
            if r["chain"] not in by_chain or r["liq"] > by_chain[r["chain"]]["liq"]:
                by_chain[r["chain"]] = r
        pools = [r for r in by_chain.values()]
        b = best_pair(pools, DD_COST + BRIDGE_COST)
        if b and b[0] > 0 and b[1]["addr"].lower() != b[2]["addr"].lower():
            out.append({"kind": "cross_any", "sym": sym, "net": b[0], "lo": b[1], "hi": b[2]})
    return out


def discover_dd():
    """DexScreener boosted / newest tokens, so DEX<->DEX also covers coins that are not on the exchanges."""
    found = {}
    try:
        items = []
        for url in ("https://api.dexscreener.com/token-boosts/top/v1",
                    "https://api.dexscreener.com/token-boosts/latest/v1",
                    "https://api.dexscreener.com/token-profiles/latest/v1"):
            LIMITER.wait()
            data = get(url)
            items += data if isinstance(data, list) else []
        by_chain = {}
        for it in items:
            if it.get("chainId") in CHAINS and it.get("tokenAddress"):
                by_chain.setdefault(it["chainId"], set()).add(it["tokenAddress"])
        for ch, addrs in by_chain.items():
            addrs = sorted(addrs)[:120]
            for i in range(0, len(addrs), 30):
                LIMITER.wait()
                pairs = get(f"https://api.dexscreener.com/tokens/v1/{ch}/{','.join(addrs[i:i + 30])}")
                for p in pairs if isinstance(pairs, list) else []:
                    r = dd_rec(p)
                    if r and r["sym"]:
                        found.setdefault(r["sym"], []).append(r)
    except Exception as e:
        print("dd discovery failed:", e, file=sys.stderr)
    print(f"dd discovery: {len(found)} symbols")
    return found


def cc_opps(books, cache, state, now):
    """Exchange<->exchange (e.g. BingX vs LBank): buy at the lower ask, sell at the higher bid."""
    out = []
    for A in books:
        for B in books:
            if A == B:
                continue
            for sym in set(books[A]) & set(books[B]):
                if sym in BLOCKLIST:
                    continue
                bidA, askA, volA, exA = books[A][sym]
                bidB, askB, volB, exB = books[B][sym]
                if askA <= 0 or bidB <= 0:
                    continue
                dsym = split_multiplier(sym)[0]
                no_dex = not cache.get(dsym)
                if CC_ONLY_NO_DEX and not no_dex:
                    continue
                gross = (bidB * (1 - FEES.get(B, 0.1) / 100) / (askA * (1 + FEES.get(A, 0.1) / 100)) - 1) * 100
                if gross - EXTRA_COST / TRADE_SIZE * 100 <= 0:
                    continue
                nA, nB = get_networks(A, sym), get_networks(B, sym)
                mid, best = (bidA + askA) / 2, None
                if nA and nB:
                    for ch, a in nA.items():
                        b = nB.get(ch)
                        if not b or a["wd"] is False or b["dep"] is False:
                            continue
                        fee_usd = a["fee"] * mid
                        if best is None or fee_usd < best[1]:
                            best = (ch, fee_usd)
                if best:
                    status = f"✅ شبكة مشتركة: {chain_name(best[0])} (رسوم سحب ~{best[1]:.2f}$)"
                    extra = best[1]
                elif nA and nB:
                    status = "لم أجد شبكة مشتركة بين المعروفة؛ تحقق يدوياً"
                    extra = EXTRA_COST
                else:
                    status = "الشبكة غير مؤكدة؛ تحقق من شبكة مشتركة للإيداع والسحب"
                    extra = EXTRA_COST
                net = gross - extra / TRADE_SIZE * 100
                if net <= 0:
                    continue
                key = f"cc:{A}:{B}:{sym}"
                if now - state["cool"].get(key, 0) < COOLDOWN_MIN * 60:
                    continue
                state["cool"][key] = now
                out.append({"net": net, "sym": sym, "A": A, "B": B, "askA": askA, "bidB": bidB,
                            "volA": volA, "volB": volB, "exact": exA and exB, "status": status,
                            "no_dex": no_dex, "gap": (bidB / askA - 1) * 100})
    out.sort(key=lambda o: -o["net"])
    return out


def dd_all_opps(dsyms, state, now):
    found = []
    sources = [(d, DD.get(d)) for d in dsyms if DD.get(d)]
    if DD_DISCOVERY:
        sources += list(discover_dd().items())
    seen = set()
    for sym, recs in sources:
        for o in dd_opps(sym, recs):
            key = f"dd:{o['kind']}:{sym}:{o['lo']['chain']}:{o['hi']['chain']}:{o['lo']['pair']}:{o['hi']['pair']}"
            if key in seen:
                continue
            seen.add(key)
            if now - state["cool"].get(key, 0) < COOLDOWN_MIN * 60:
                continue
            state["cool"][key] = now
            found.append(o)
    found.sort(key=lambda o: -o["net"])
    return found


def format_cc(i, o):
    A, B = EX_NAMES.get(o["A"], o["A"]), EX_NAMES.get(o["B"], o["B"])
    lines = [f"{i}) {o['sym']} | {A} ← {B}",
             f"اشتر في {A} بسعر {o['askA']} ← بع في {B} بسعر {o['bidB']}",
             f"صافي {o['net']:+.2f}% (نحو {o['net'] * TRADE_SIZE / 100:.2f}$ على {TRADE_SIZE:g}$) | فرق إجمالي {o['gap']:.1f}%",
             f"حجم 24س: {A} ${o['volA']:,.0f} | {B} ${o['volB']:,.0f}",
             o["status"]]
    flags = []
    if o["no_dex"]:
        flags.append("ليست على DEX المفعّلة")
    if o["gap"] > BIG_GAP_WARN:
        flags.append("⚠️ فرق كبير جداً (قد يكون أصلاً مختلفاً بنفس الرمز)")
    if not o["exact"]:
        flags.append("⚠️ سعر تقريبي في إحدى المنصتين")
    if flags:
        lines.append(" | ".join(flags))
    return "\n".join(lines)


def format_dd(i, o):
    lo, hi = o["lo"], o["hi"]
    gap = (hi["price"] / lo["price"] - 1) * 100
    head = {"same": f"نفس الشبكة {chain_name(lo['chain'])}",
            "cross": f"عبر شبكتين: {chain_name(lo['chain'])} ← {chain_name(hi['chain'])} (جسر)",
            "cross_any": f"عبر شبكتين: {chain_name(lo['chain'])} ← {chain_name(hi['chain'])} (عقود مختلفة)"}[o["kind"]]
    lines = [f"{i}) {o['sym']} | {head}",
             f"اشتر من {lo['dex']}/{chain_name(lo['chain'])}: {lo['price']:.8g} (سيولة ${lo['liq']:,.0f})",
             f"بع في {hi['dex']}/{chain_name(hi['chain'])}: {hi['price']:.8g} (سيولة ${hi['liq']:,.0f})",
             f"صافي {o['net']:+.2f}% (نحو {o['net'] * TRADE_SIZE / 100:.2f}$ على {TRADE_SIZE:g}$) | فرق إجمالي {gap:.1f}%",
             f"العقد: {lo['addr']}",
             lo["url"] or "", hi["url"] or ""]
    flags = []
    if min(lo["liq"], hi["liq"]) < THIN_LIQ:
        flags.append("⚠️ سيولة ضعيفة")
    if o["kind"] != "same":
        flags.append("يتطلب جسراً (دقائق وقد يتغير السعر)")
    if o["kind"] == "cross_any":
        flags.append("⚠️ الأصل غير مؤكد")
    if gap > BIG_GAP_WARN:
        flags.append("⚠️ فرق كبير جداً")
    if flags:
        lines.append(" | ".join(flags))
    return "\n".join(lines)


def send_list(title, blocks):
    if blocks:
        send_chunks(title + "\n\n" + "\n\n".join(blocks))



# ---------- wallet swap quotes (aggregator routes, same engines wallets use) ----------
STABLE = {  # chain -> (USDT/USDC address, decimals)
    "bsc": ("0x55d398326f99059fF775485246999027B3197955", 18),
    "base": ("0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
    "polygon": ("0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
    "arbitrum": ("0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9", 6),
    "optimism": ("0x94b008aA00579c1307B0EF2c499aD98a8ce58e58", 6),
    "avalanche": ("0x9702230A8Ea53601f5cD2dc00fDBc13d4dF4A8c7", 6),
    "zksync": ("0x493257fD37EDB34451f62EDf8D2a0C418852bA4C", 6),
}
RPC = {
    "bsc": "https://bsc-dataseed.binance.org", "base": "https://mainnet.base.org",
    "polygon": "https://polygon-rpc.com", "arbitrum": "https://arb1.arbitrum.io/rpc",
    "optimism": "https://mainnet.optimism.io", "avalanche": "https://api.avax.network/ext/bc/C/rpc",
    "zksync": "https://mainnet.era.zksync.io",
}
DEC_CACHE = {}


def token_decimals(chain, addr):
    key = (chain, addr.lower())
    if key not in DEC_CACHE:
        r = requests.post(RPC[chain], timeout=15, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                          "params": [{"to": addr, "data": "0x313ce567"}, "latest"]})
        DEC_CACHE[key] = int(r.json()["result"], 16)
    return DEC_CACHE[key]


def kyber_out(chain, token_in, token_out, amount_raw):
    r = requests.get(f"https://aggregator-api.kyberswap.com/{chain}/api/v1/routes", timeout=20,
                     params={"tokenIn": token_in, "tokenOut": token_out, "amountIn": str(int(amount_raw))},
                     headers={"x-client-id": "arb-alert", "User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    return int(r.json()["data"]["routeSummary"]["amountOut"])


def wallet_net(direction, ex, sym, chain, pool, bid, ask, extra_usd):
    """Net % using a real swap quote for TRADE_SIZE (price impact + route fees included)."""
    if chain not in STABLE:
        raise ValueError("chain not supported for quotes")
    st_addr, st_dec = STABLE[chain]
    tok = pool["addr"]
    tdec = token_decimals(chain, tok)
    mult = split_multiplier(sym)[1]
    fee = FEES.get(ex, 0.1) / 100
    if direction == "dex2cex":
        out_tok = kyber_out(chain, st_addr, tok, TRADE_SIZE * 10 ** st_dec) / 10 ** tdec
        usd = out_tok / mult * bid * (1 - fee)
    else:
        tokens_cex = TRADE_SIZE / ask * (1 - fee)
        usd = kyber_out(chain, tok, st_addr, tokens_cex * mult * 10 ** tdec) / 10 ** st_dec
    return (usd / TRADE_SIZE - 1) * 100 - extra_usd / TRADE_SIZE * 100


def wallet_confirm(alerts):
    out, checked = [], 0
    for a in alerts:
        net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v = a
        if checked >= WALLET_MAX or chain not in STABLE:
            out.append(a)
            continue
        checked += 1
        extra = EXTRA_COST + (v["fee_usd"] if direction == "cex2dex" else 0)
        try:
            wn = wallet_net(direction, ex, sym, chain, pool, bid, ask, extra)
        except Exception as e:
            print("wallet quote failed", sym, chain, e, file=sys.stderr)
            v["wallet"] = "لم أتمكن من تأكيدها بعرض سعر المحفظة"
            out.append(a)
            continue
        if wn <= 0:
            continue  # the real swap route kills the opportunity
        v["wallet"] = f"✅ مؤكدة بعرض سعر المحفظة (KyberSwap): صافي {wn:+.2f}%"
        out.append((wn,) + tuple(a[1:]))
    return out


def diag_report(diag, near, wide, state, now):
    print("diag:", json.dumps(diag))
    if DIAG_EVERY_MIN <= 0 or now - state.get("last_diag", 0) < DIAG_EVERY_MIN * 60 - 120:
        return
    state["last_diag"] = now
    low = diag["pools"] - diag["tier_pass"]
    lines = [
        "🔎 تقرير الفحص (لماذا لا توجد فرص؟)",
        f"عملات فُحصت: {diag['symbols']} (بحث DEX جديد: {diag['lookups']})",
        f"لها بركة على DEX في الشبكات المفعّلة: {diag['with_pool']}",
        f"برك استُبعدت لضعف السيولة/الحجم: {low}",
        f"عقود ملتبسة (أكثر من عقد بنفس الرمز): {diag['ambiguous']}",
        f"قُورنت بسعر المنصة: {diag['evaluated']}",
        f"فروق فوق الحد ({MAX_SPREAD:g}%) استُبعدت: {diag['too_wide']}",
        f"تجاوزت حد الربح ({MIN_NET:g}%): {diag['above_thr']} | رُفضت بسبب الشبكة: {diag['no_network']}",
        f"فرص بين المنصتين: {diag.get('cc', 0)} | فرص بين منصات DEX: {diag.get('dd', 0)}",
    ]
    near.sort(key=lambda r: -r[0])
    if near:
        lines.append("")
        lines.append("أقرب 5 فروق (صافي بعد التكاليف):")
        for net, sym, ex, chain, gap, liq, risky in near[:5]:
            lines.append(f"- {sym} ({EX_NAMES.get(ex, ex)}/{chain_name(chain)}): صافي {net:+.1f}% | فرق إجمالي {gap:.1f}% | سيولة ${liq:,.0f}")
    wide.sort(reverse=True)
    if wide:
        lines.append("")
        lines.append("أكبر فروق استُبعدت لأنها فوق الحد (غالباً أصل مختلف):")
        for gap, sym, ex, chain, liq in wide[:3]:
            lines.append(f"- {sym} ({EX_NAMES.get(ex, ex)}/{chain_name(chain)}): فرق {gap:.0f}% | سيولة ${liq:,.0f}")
    send("\n".join(lines))


def main():
    global BINGX_NETS
    allowed = {k.upper(): v for k, v in load_json(ALLOWED_FILE, {}).items()}
    state = load_json(STATE_FILE, {})
    if "cool" not in state:
        state = {"cool": {}, "nodex": {}}
    state.setdefault("nodex", {})
    now = time.time()

    books = {}
    for ex in EXCHANGES:
        fn = FETCHERS.get(ex)
        if not fn:
            print("unknown exchange:", ex)
            continue
        try:
            books[ex] = fn()
            print(f"{ex}: {len(books[ex])} USDT pairs")
        except Exception as e:
            print(f"{ex} fetch failed: {e}", file=sys.stderr)
    if not books:
        sys.exit(1)
    if "bingx" in books:
        BINGX_NETS = bingx_networks()

    top_vol = {}
    for bk in books.values():
        for s, v in bk.items():
            top_vol[s] = max(top_vol.get(s, 0), v[2])
    symbols = [s for s in sorted(top_vol, key=top_vol.get, reverse=True)
               if s not in BLOCKLIST and split_multiplier(s)[0] not in BLOCKLIST
               and top_vol[s] >= MIN_CEX_VOL][:MAX_SYMBOLS]

    dsyms = list(dict.fromkeys(split_multiplier(s)[0] for s in symbols))
    todo = [d for d in dsyms if now - state["nodex"].get(d, 0) > NEG_CACHE_H * 3600]
    print(f"symbols: {len(symbols)}, dex lookups this run: {len(todo)}, chains: {CHAINS}")

    cache = {d: {} for d in dsyms}

    t_start = time.time()
    skipped = {"n": 0}

    def work(d):
        if time.time() - t_start > BUDGET_MIN * 60:
            skipped["n"] += 1
            return d, None
        try:
            return d, dex_pools(d)
        except Exception as e:
            print("dex error", d, e, file=sys.stderr)
            return d, None

    with ThreadPoolExecutor(max_workers=THREADS) as pool_ex:
        for d, res in pool_ex.map(work, todo):
            if res is None:
                continue
            cache[d] = res
            if not res:
                state["nodex"][d] = now
    for d in dsyms:
        if cache[d]:
            state["nodex"].pop(d, None)
    if skipped["n"]:
        print(f"time budget reached: {skipped['n']} lookups deferred to the next run")

    alerts, near, wide = [], [], []
    diag = {"symbols": len(symbols), "lookups": len(todo),
            "with_pool": sum(1 for d in dsyms if cache[d]), "pools": 0, "tier_pass": 0,
            "ambiguous": 0, "evaluated": 0, "too_wide": 0, "above_thr": 0, "no_network": 0}
    for sym in symbols:
        dsym, mult = split_multiplier(sym)
        for chain, pool in cache.get(dsym, {}).items():
            diag["pools"] += 1
            t = tier(pool)
            if not t or not allowed_ok(allowed, sym, chain):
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
                cap = MEME_MAX_SPREAD if risky else MAX_SPREAD
                if cap > 0 and gap > cap:
                    diag["too_wide"] += 1
                    wide.append((gap, sym, ex, chain, pool["liq"]))
                    continue
                diag["evaluated"] += 1
                near.append((max(net_pct(d, ex, bid, ask, dex_price, pool["liq"], risky, EXTRA_COST)
                                 for d in ("dex2cex", "cex2dex")), sym, ex, chain, gap, pool["liq"], risky))
                for direction in ("dex2cex", "cex2dex"):
                    net = net_pct(direction, ex, bid, ask, dex_price, pool["liq"], risky, EXTRA_COST)
                    if net < thr or net <= 0:
                        continue
                    diag["above_thr"] += 1
                    v = verify(ex, sym, chain, direction, pool["addr"], mid)
                    if v is None:
                        diag["no_network"] += 1
                        continue
                    if v["fee_usd"]:
                        net = net_pct(direction, ex, bid, ask, dex_price, pool["liq"], risky,
                                      EXTRA_COST + v["fee_usd"])
                        if net < thr or net <= 0:
                            continue
                    key = f"{ex}:{sym}:{chain}:{direction}"
                    if now - state["cool"].get(key, 0) < COOLDOWN_MIN * 60:
                        continue
                    state["cool"][key] = now
                    alerts.append((net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v))

    alerts.sort(key=lambda a: -a[0])
    if WALLET_CONFIRM:
        alerts = wallet_confirm(alerts)
        alerts.sort(key=lambda a: -a[0])
    blocks = []
    for i, (net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky, v) in enumerate(alerts[:MAX_ALERTS], 1):
        exn, chn = EX_NAMES.get(ex, ex), chain_name(chain)
        gap = abs(dex_price / ((bid + ask) / 2) - 1) * 100
        if direction == "dex2cex":
            label = f"اشتر من DEX ← بع في {exn}"
            need = f"ستودع {sym} على شبكة {chn} في {exn}"
        else:
            label = f"اشتر من {exn} ← بع في DEX"
            need = f"ستسحب {sym} من {exn} على شبكة {chn}"
        lines = [f"{i}) {sym} | {exn} ↔ {chn} ({pool['dex']})",
                 f"{label}",
                 f"صافي {net:+.2f}% (نحو {net * TRADE_SIZE / 100:.2f}$ على {TRADE_SIZE:g}$) | فرق إجمالي {gap:.1f}%",
                 f"{exn}: {bid} / {ask}" + ("" if exact else " (تقريبي)") + f" | DEX: {dex_price:.8g}",
                 f"سيولة ${pool['liq']:,.0f} | حجم 24س ${pool['vol']:,.0f}",
                 f"العقد: {pool['addr']}",
                 pool["url"] or ""]
        flags = []
        if pool["liq"] < THIN_LIQ:
            flags.append("⚠️ سيولة ضعيفة")
        if gap > BIG_GAP_WARN:
            flags.append("⚠️ فرق كبير جداً (غالباً أصل مختلف)")
        if pool["ambiguous"]:
            flags.append("⚠️ أكثر من عقد بنفس الرمز")
        if v.get("wallet"):
            flags.append(v["wallet"])
        if v["status"] == "confirmed":
            flags.append(f"✅ الشبكة مؤكدة ({need})")
            if v["fee_usd"]:
                flags.append(f"رسوم السحب محسوبة {v['fee_usd']:.2f}$")
            if v["match"]:
                flags.append("✅ العقد مطابق للمنصة")
        else:
            flags.append(f"الشبكة غير مؤكدة: {need}")
        lines.append(" | ".join(flags))
        blocks.append("\n".join(lines))
    if blocks:
        msg = "📈 فرص أربتراج (مرتبة بصافي الربح؛ تحقق قبل أي تنفيذ)\n\n"
        for blk in blocks:
            if len(msg) + len(blk) > 3600:
                send(msg)
                msg = ""
            msg += blk + "\n\n"
        if msg.strip():
            send(msg)

    if CC_ENABLED and len(books) > 1:
        cc = cc_opps(books, cache, state, now)
        diag["cc"] = len(cc)
        send_list("🔁 فرص بين المنصتين (مرتبة بصافي الربح؛ تحقق من الشبكة قبل أي تنفيذ)",
                  [format_cc(i, o) for i, o in enumerate(cc[:MAX_EXTRA_ALERTS], 1)])
    if DD_ENABLED:
        dd = dd_all_opps(dsyms, state, now)
        diag["dd"] = len(dd)
        send_list("🔄 فرص بين منصات DEX (مرتبة بصافي الربح؛ تحقق من العقد والسيولة)",
                  [format_dd(i, o) for i, o in enumerate(dd[:MAX_EXTRA_ALERTS], 1)])
    new_listings(books, state, now)
    movers(books, cache, state, now)
    diag_report(diag, near, wide, state, now)

    state["cool"] = {k: t for k, t in state["cool"].items() if now - t < 86400}
    state["nodex"] = {k: t for k, t in state["nodex"].items() if now - t < NEG_CACHE_H * 3600}
    with open(STATE_FILE, "w") as fh:
        json.dump(state, fh)
    print(f"Done. Alerts sent: {min(len(alerts), MAX_ALERTS)}")


# ---------- on-demand check mode: ask the bot about any coin ----------
CHECK_STATE_FILE = "check_state.json"
STOP = {"DEX", "CEX", "USDT", "BINGX", "LBANK", "BSC", "API", "OK", "THE", "AND", "FOR"}
CHECK_MAX_POOLS = int(envf("CHECK_MAX_POOLS", 3))
HELP = ("أرسل لي رمز عملة أو أعد توجيه تنبيه من البوت، وسأفحصها فوراً في BingX وLBank وDEX.\n"
        "أمثلة: /check PEPE   أو   /check ZK BONK\n"
        "يصلك الرد خلال دقائق قليلة (الفحص يعمل كل 5 دقائق تقريباً).")


def send_chunks(text, limit=3600):
    msg = ""
    for part in text.split("\n\n"):
        if len(msg) + len(part) > limit and msg:
            send(msg)
            msg = ""
        msg += part + "\n\n"
    if msg.strip():
        send(msg)


def extract_symbols(text, known):
    t = (text or "").strip()
    if t.lower().startswith("/check"):
        toks = [x.upper() for x in re.findall(r"[A-Za-z0-9]+", t[6:])]
    else:
        toks = re.findall(r"\b[A-Z0-9]{2,15}\b", t)
    out = []
    for x in toks:
        if x not in STOP and x in known and x not in out:
            out.append(x)
    return out[:8]


def check_report(sym, books):
    dsym, mult = split_multiplier(sym)
    cex = {ex: bk[sym] for ex, bk in books.items() if sym in bk}
    lines = [f"🔍 فحص {sym}"]
    for ex, (bid, ask, vol, exact) in cex.items():
        chg = CHG.get(ex, {}).get(sym)
        lines.append(f"{EX_NAMES.get(ex, ex)}: bid {bid} / ask {ask} | حجم 24س ${vol:,.0f}"
                     + (f" | 24س {chg:+.1f}%" if chg else "") + ("" if exact else " (سعر تقريبي)"))
    try:
        pools = dex_pools(dsym)
    except Exception as e:
        return "\n".join(lines + [f"تعذر البحث في DexScreener: {e}"])
    if not pools:
        return "\n".join(lines + ["لا توجد بركة لها على الشبكات المفعّلة."])
    best_gain = None
    for chain, p in sorted(pools.items(), key=lambda cp: -cp[1]["liq"])[:CHECK_MAX_POOLS]:
        dp = p["price"] * mult
        lines.append("")
        lines.append(f"{chain_name(chain)} ({p['dex']}): {dp:.8g} | سيولة ${p['liq']:,.0f} | حجم ${p['vol']:,.0f} | عمر البركة {p['age_h']:.0f} ساعة")
        lines.append(f"العقد: {p['addr']}")
        lines.append(p["url"] or "")
        if p["ambiguous"]:
            lines.append("⚠️ يوجد أكثر من عقد بنفس الرمز على هذه الشبكة")
        if p["liq"] < THIN_LIQ:
            lines.append("⚠️ سيولة ضعيفة")
        for ex, (bid, ask, vol, exact) in cex.items():
            exn, mid = EX_NAMES.get(ex, ex), (bid + ask) / 2
            gap = (dp / mid - 1) * 100
            risky = p["liq"] < THIN_LIQ
            nets_by_dir = {d: net_pct(d, ex, bid, ask, dp, p["liq"], risky, EXTRA_COST) for d in ("dex2cex", "cex2dex")}
            d_best = max(nets_by_dir, key=nets_by_dir.get)
            label = f"اشتر DEX ← بع {exn}" if d_best == "dex2cex" else f"اشتر {exn} ← بع DEX"
            nets = get_networks(ex, sym)
            if nets is None:
                status = "الشبكة غير مؤكدة (لا بيانات)"
            elif chain not in nets:
                status = f"❌ {chain_name(chain)} غير مدعومة في {exn}؛ المتاح: " + ("، ".join(chain_name(c) for c in nets) or "لا شيء")
            else:
                n, parts = nets[chain], ["✅ الشبكة مدعومة"]
                if n["dep"] is False:
                    parts.append("الإيداع مغلق ❌")
                if n["wd"] is False:
                    parts.append("السحب مغلق ❌")
                if n["fee"]:
                    parts.append(f"رسوم السحب {n['fee']:g} {sym} (~{n['fee'] * mid:.2f}$)")
                if n.get("contract"):
                    parts.append("العقد مطابق ✅" if n["contract"].lower() == (p["addr"] or "").lower() else "العقد مختلف ❌")
                status = " | ".join(parts)
            lines.append(f"  {exn}: فرق {gap:+.1f}% | {label}: صافي {nets_by_dir[d_best]:+.2f}% | {status}")
            if best_gain is None or nets_by_dir[d_best] > best_gain:
                best_gain = nets_by_dir[d_best]
    for o in dd_opps(sym, DD.get(dsym, []))[:3]:
        lines.append("")
        lines.append("🔄 DEX↔DEX:\n" + format_dd(1, o))
    if len(cex) > 1:
        st = {"cool": {}}
        for o in cc_opps({ex: {sym: v} for ex, v in cex.items()}, {dsym: pools}, st, time.time()):
            lines.append("")
            lines.append("🔁 بين المنصتين:\n" + format_cc(1, o))
    lines.append("")
    lines.append("الخلاصة: " + ("لا توجد فرصة بعد التكاليف." if (best_gain or 0) <= 0
                                else f"أفضل صافي تقديري {best_gain:+.2f}% (قبل رسوم السحب إن وجدت)؛ تحقق من الشبكة والعقد قبل أي قرار."))
    return "\n".join(lines)


def check_mode():
    state = load_json(CHECK_STATE_FILE, {})
    global BINGX_NETS
    books = {}
    for ex in EXCHANGES:
        fn = FETCHERS.get(ex)
        if fn:
            try:
                books[ex] = fn()
            except Exception as e:
                print(f"{ex} fetch failed: {e}", file=sys.stderr)
    if not books:
        sys.exit(1)
    if "bingx" in books:
        BINGX_NETS = bingx_networks()
    known = set().union(*[set(bk) for bk in books.values()])
    now = time.time()

    manual = env("CHECK_SYMBOLS", "")
    if manual:
        toks = [x.upper() for x in re.findall(r"[A-Za-z0-9]+", manual)]
        for sym in toks[:8]:
            send_chunks(check_report(sym, books) if sym in known else f"{sym}: غير موجودة في BingX أو LBank (أزواج USDT).")

    if TG_TOKEN and TG_CHAT:
        try:
            r = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getUpdates",
                             params={"offset": state.get("tg_offset", 0), "timeout": 0}, timeout=20)
            updates = r.json().get("result", []) if r.ok else []
        except Exception as e:
            print("getUpdates failed:", e, file=sys.stderr)
            updates = []
        for u in updates:
            state["tg_offset"] = u["update_id"] + 1
            m = u.get("message") or {}
            if str((m.get("chat") or {}).get("id")) != str(TG_CHAT):
                continue
            if now - m.get("date", 0) > 1800:
                continue
            text = m.get("text") or m.get("caption") or ""
            if text.strip().lower() in ("/start", "/help"):
                send(HELP)
                continue
            syms = extract_symbols(text, known)
            if syms:
                for sym in syms:
                    send_chunks(check_report(sym, books))
            elif text.strip().lower().startswith("/check"):
                send("لم أجد هذه العملة بين أزواج USDT في BingX أو LBank.")
    with open(CHECK_STATE_FILE, "w") as fh:
        json.dump(state, fh)


if __name__ == "__main__":
    check_mode() if "--check" in sys.argv else main()
