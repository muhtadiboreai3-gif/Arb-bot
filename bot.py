"""Arbitrage alert bot: CEX (BingX, LBank) <-> DEX (DexScreener data).
Alert only: no wallet, no trading.
"""
import os, re, sys, time, json, requests


def env(name, default):
    v = os.getenv(name)
    return v.strip() if v and v.strip() else str(default)


def envf(name, default):
    return float(env(name, default))


CHAIN_NAMES = {
    "bsc": "BSC", "base": "Base", "polygon": "Polygon",
    "arbitrum": "Arbitrum", "solana": "Solana", "ethereum": "Ethereum",
}
CHAINS = [c.strip().lower() for c in env("CHAINS", "bsc,base,polygon,arbitrum,solana").split(",") if c.strip()]
EXCHANGES = [e.strip().lower() for e in env("EXCHANGES", "bingx,lbank").split(",") if e.strip()]
EX_NAMES = {"bingx": "BingX", "lbank": "LBank"}

TRADE_SIZE = envf("TRADE_SIZE", 10)              # USDT per trade
FEES = {"bingx": envf("BINGX_FEE_PCT", 0.1), "lbank": envf("LBANK_FEE_PCT", 0.1)}
DEX_FEE = envf("DEX_FEE_PCT", 0.25)
SLIPPAGE = envf("SLIPPAGE_PCT", 0.3)             # base slippage per DEX leg
EXTRA_COST = envf("EXTRA_COST_USDT", 0.5)          # gas + transfer per round trip
MIN_NET = envf("MIN_NET_PCT", 3)
MAX_SPREAD = envf("MAX_SPREAD_PCT", 15)
MIN_LIQ = envf("MIN_LIQUIDITY_USD", 50000)
MIN_VOL = envf("MIN_DEX_VOLUME_24H", 20000)
MIN_CEX_VOL = envf("MIN_CEX_VOLUME_24H", 3000)

MEME_MODE = env("MEME_MODE", "1") == "1"
MEME_MIN_LIQ = envf("MEME_MIN_LIQUIDITY_USD", 15000)
MEME_MIN_VOL = envf("MEME_MIN_DEX_VOLUME_24H", 10000)
MEME_MIN_AGE_H = envf("MEME_MIN_AGE_HOURS", 48)
MEME_MIN_TXNS = envf("MEME_MIN_TXNS_24H", 150)
MEME_MIN_NET = envf("MEME_MIN_NET_PCT", 6)
MEME_SLIPPAGE = envf("MEME_EXTRA_SLIPPAGE_PCT", 2)
MEME_MAX_SPREAD = envf("MEME_MAX_SPREAD_PCT", 30)

SKIP_AMBIGUOUS = env("SKIP_AMBIGUOUS", "1") == "1"
AMBIG_MIN_LIQ = 5000
MAX_SYMBOLS = int(envf("MAX_SYMBOLS", 400))
MAX_ALERTS = int(envf("MAX_ALERTS", 10))
COOLDOWN_MIN = envf("COOLDOWN_MIN", 60)
BLOCKLIST = {s.strip().upper() for s in env("BLOCKLIST", "CFX,ACT,SCR,ZK").split(",") if s.strip()}

BINGX = "https://open-api.bingx.com"
LBANK = env("LBANK_HOST", "https://api.lbkex.com")
DEXS = "https://api.dexscreener.com/latest/dex/search"
STATE_FILE = "state.json"
ALLOWED_FILE = "allowed.json"

TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")

PREFIX = re.compile(r"^(1000000|100000|10000|1000|1M)([A-Z][A-Z0-9]*)$")
MULT = {"1000000": 1e6, "100000": 1e5, "10000": 1e4, "1000": 1e3, "1M": 1e6}


def get(url, **params):
    r = requests.get(url, params=params, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    return r.json()


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


# ---------- CEX fetchers: {BASE: (bid, ask, quote_volume, exact_book)} ----------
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
            out[sym[:-5].upper()] = (bid, ask, vol, True)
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
        if bid > 0 and ask > 0:
            out[base] = (bid, ask, vol, True)
        else:
            out[base] = (latest, latest, vol, False)
    return out


FETCHERS = {"bingx": fetch_bingx, "lbank": fetch_lbank}


# ---------- DEX ----------
def split_multiplier(sym):
    m = PREFIX.match(sym)
    if m:
        return m.group(2), MULT[m.group(1)]
    return sym, 1.0


def dex_pools(dsym):
    data = get(DEXS, q=dsym)
    by_chain = {}
    for p in data.get("pairs") or []:
        chain = p.get("chainId")
        if chain not in CHAINS:
            continue
        bt = p.get("baseToken") or {}
        if (bt.get("symbol") or "").upper() != dsym:
            continue
        price = f(p.get("priceUsd"))
        liq = f((p.get("liquidity") or {}).get("usd"))
        if price <= 0 or liq <= 0:
            continue
        tx = (p.get("txns") or {}).get("h24") or {}
        created = f(p.get("pairCreatedAt"))
        rec = {
            "price": price, "liq": liq,
            "vol": f((p.get("volume") or {}).get("h24")),
            "txn": f(tx.get("buys")) + f(tx.get("sells")),
            "age_h": (time.time() * 1000 - created) / 3.6e6 if created else 0,
            "dex": p.get("dexId"), "url": p.get("url"), "addr": bt.get("address"),
        }
        toks = by_chain.setdefault(chain, {})
        cur = toks.get(rec["addr"])
        if cur is None or liq > cur["liq"]:
            toks[rec["addr"]] = rec
    out = {}
    for chain, toks in by_chain.items():
        ranked = sorted(toks.values(), key=lambda r: -r["liq"])
        best = ranked[0]
        best["ambiguous"] = len(ranked) > 1 and ranked[1]["liq"] >= max(AMBIG_MIN_LIQ, 0.25 * best["liq"])
        out[chain] = best
    return out


def tier(pool):
    if pool["liq"] >= MIN_LIQ and pool["vol"] >= MIN_VOL:
        return "normal"
    if (MEME_MODE and pool["liq"] >= MEME_MIN_LIQ and pool["vol"] >= MEME_MIN_VOL
            and pool["age_h"] >= MEME_MIN_AGE_H and pool["txn"] >= MEME_MIN_TXNS):
        return "risky"
    return None


def evaluate(ex, bid, ask, dex, liq, risky):
    impact = 2 * TRADE_SIZE / liq * 100
    slip = (SLIPPAGE + impact + (MEME_SLIPPAGE if risky else 0)) / 100
    fee = FEES.get(ex, 0.1) / 100
    extra = EXTRA_COST / TRADE_SIZE * 100
    d2c = bid * (1 - fee) / (dex * (1 + slip) * (1 + DEX_FEE / 100)) - 1
    c2d = dex * (1 - slip) * (1 - DEX_FEE / 100) / (ask * (1 + fee)) - 1
    return max([("dex2cex", d2c * 100 - extra), ("cex2dex", c2d * 100 - extra)], key=lambda o: o[1])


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
    r = requests.post(
        f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
        json={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True},
        timeout=20,
    )
    if not r.ok:
        print("Telegram error:", r.text, file=sys.stderr)


def allowed_ok(allowed, sym, chain):
    if not allowed:
        return True
    chains = allowed.get(sym)
    return bool(chains) and CHAIN_NAMES[chain].lower() in [c.lower() for c in chains]


def main():
    allowed = {k.upper(): v for k, v in load_json(ALLOWED_FILE, {}).items()}
    state = load_json(STATE_FILE, {})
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

    top_vol = {}
    for bk in books.values():
        for s, v in bk.items():
            top_vol[s] = max(top_vol.get(s, 0), v[2])
    symbols = [s for s in sorted(top_vol, key=top_vol.get, reverse=True)
               if s not in BLOCKLIST and split_multiplier(s)[0] not in BLOCKLIST
               and top_vol[s] >= MIN_CEX_VOL][:MAX_SYMBOLS]
    print(f"scanning {len(symbols)} symbols on chains {CHAINS}")

    cache, alerts = {}, []
    for sym in symbols:
        dsym, mult = split_multiplier(sym)
        if dsym not in cache:
            try:
                cache[dsym] = dex_pools(dsym)
            except Exception as e:
                print("dex error", dsym, e)
                cache[dsym] = {}
                time.sleep(1)
            time.sleep(0.3)
        for chain, pool in cache[dsym].items():
            t = tier(pool)
            if not t or not allowed_ok(allowed, sym, chain):
                continue
            if pool["ambiguous"] and SKIP_AMBIGUOUS:
                continue
            risky = t == "risky"
            dex_price = pool["price"] * mult
            for ex, bk in books.items():
                if sym not in bk or bk[sym][2] < MIN_CEX_VOL:
                    continue
                bid, ask, _, exact = bk[sym]
                gap = abs(dex_price / ((bid + ask) / 2) - 1) * 100
                if gap > (MEME_MAX_SPREAD if risky else MAX_SPREAD):
                    continue
                direction, net = evaluate(ex, bid, ask, dex_price, pool["liq"], risky)
                if net < (MEME_MIN_NET if risky else MIN_NET):
                    continue
                key = f"{ex}:{sym}:{chain}:{direction}"
                if now - state.get(key, 0) < COOLDOWN_MIN * 60:
                    continue
                state[key] = now
                alerts.append((net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky))

    alerts.sort(key=lambda a: -a[0])
    for net, sym, ex, chain, direction, bid, ask, exact, dex_price, pool, risky in alerts[:MAX_ALERTS]:
        exn, chn = EX_NAMES.get(ex, ex), CHAIN_NAMES[chain]
        if direction == "dex2cex":
            label = f"اشتر من DEX ← بع في {exn}"
            need = f"ستودع {sym} على شبكة {chn} في {exn}"
        else:
            label = f"اشتر من {exn} ← بع في DEX"
            need = f"ستسحب {sym} من {exn} على شبكة {chn}"
        lines = []
        if risky:
            lines.append("⚠️ مخاطرة عالية (سيولة منخفضة / ميم)")
        lines += [
            f"فرصة أربتراج: {sym}",
            f"المنصة: {exn} | الشبكة: {chn} ({pool['dex']})",
            f"الاتجاه: {label}",
            f"صافي الربح التقديري: {net:.2f}% على {TRADE_SIZE:g} USDT (نحو {net * TRADE_SIZE / 100:.2f}$)",
            f"{exn}: bid {bid} / ask {ask}" + ("" if exact else " (سعر تقريبي)"),
            f"DEX: {dex_price:.8g}",
            f"السيولة: ${pool['liq']:,.0f} | حجم 24س: ${pool['vol']:,.0f}",
            f"عقد الأصل: {pool['addr']}",
            pool["url"] or "",
            f"{need}؛ تأكد أن الشبكة مدعومة قبل أي تنفيذ.",
        ]
        if risky:
            lines.append("افحص العقد (honeypot.is لشبكات EVM، rugcheck.xyz لسولانا)؛ ضريبة البيع قد تلغي الربح.")
        send("\n".join(lines))

    state = {k: v for k, v in state.items() if now - v < 86400}
    with open(STATE_FILE, "w") as fh:
        json.dump(state, fh)
    print(f"Done. Alerts sent: {min(len(alerts), MAX_ALERTS)}")


if __name__ == "__main__":
    main()
