"""BingX Spot <-> DEX (BSC / Base / Polygon) arbitrage alert bot.
Alert only: no wallet, no trading. Prices from BingX public API and DexScreener.
"""
import os, sys, time, json, requests

BINGX = "https://open-api.bingx.com"
DEXS = "https://api.dexscreener.com/latest/dex/search"
CHAINS = {"bsc": "BSC", "base": "Base", "polygon": "Polygon"}

def env(name, default):
    return float(os.getenv(name, default))

TRADE_SIZE = env("TRADE_SIZE", 500)          # USDT per trade
BINGX_FEE = env("BINGX_FEE_PCT", 0.1)        # % taker fee
DEX_FEE = env("DEX_FEE_PCT", 0.25)           # % swap fee
SLIPPAGE = env("SLIPPAGE_PCT", 0.5)          # % per leg on DEX
EXTRA_COST = env("EXTRA_COST_USDT", 3)       # gas + transfer, per round trip
MIN_NET_PCT = env("MIN_NET_PCT", 1.0)        # alert threshold on net profit %
MIN_LIQ = env("MIN_LIQUIDITY_USD", 50000)
MIN_VOL = env("MIN_DEX_VOLUME_24H", 20000)
MAX_SPREAD = env("MAX_SPREAD_PCT", 25)       # bigger gap = probably a different asset
MAX_SYMBOLS = int(env("MAX_SYMBOLS", 300))
COOLDOWN_MIN = env("COOLDOWN_MIN", 60)       # don't repeat same alert within this time
STATE_FILE = "state.json"
BLOCKLIST = {s.strip().upper() for s in os.getenv("BLOCKLIST", "CFX,ACT,SCR").split(",") if s.strip()}

TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")


def get(url, **params):
    r = requests.get(url, params=params, timeout=20)
    r.raise_for_status()
    return r.json()


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def bingx_tickers():
    """Return {SYMBOL: (bid, ask, quote_volume)} for USDT pairs."""
    data = get(BINGX + "/openApi/spot/v1/ticker/24hr", timestamp=int(time.time() * 1000))
    items = data.get("data", [])
    if isinstance(items, dict):
        items = items.get("tickers", [items])
    out = {}
    for t in items:
        sym = t.get("symbol", "")
        if not sym.endswith("-USDT"):
            continue
        base = sym[:-5].upper()
        bid = f(t.get("bidPrice"))
        ask = f(t.get("askPrice"))
        vol = f(t.get("quoteVolume") or t.get("volume"))
        if bid > 0 and ask > 0:
            out[base] = (bid, ask, vol)
    return out


def dex_pools(symbol):
    data = get(DEXS, q=symbol)
    best = {}
    for p in data.get("pairs") or []:
        chain = p.get("chainId")
        if chain not in CHAINS:
            continue
        if (p.get("baseToken", {}).get("symbol") or "").upper() != symbol:
            continue
        price = f(p.get("priceUsd"))
        liq = f((p.get("liquidity") or {}).get("usd"))
        vol = f((p.get("volume") or {}).get("h24"))
        if price <= 0 or liq < MIN_LIQ or vol < MIN_VOL:
            continue
        if chain not in best or liq > best[chain]["liq"]:
            best[chain] = {
                "price": price, "liq": liq, "vol": vol,
                "dex": p.get("dexId"), "url": p.get("url"),
                "addr": p.get("baseToken", {}).get("address"),
            }
    return best


def evaluate(symbol, bid, ask, pool):
    dex = pool["price"]
    slip = SLIPPAGE / 100
    extra = EXTRA_COST / TRADE_SIZE * 100
    results = []
    # Direction 1: buy on DEX, sell on BingX
    cost = dex * (1 + slip) * (1 + DEX_FEE / 100)
    revenue = bid * (1 - BINGX_FEE / 100)
    net1 = (revenue / cost - 1) * 100 - extra
    results.append(("اشتر DEX ← بع BingX", net1))
    # Direction 2: buy on BingX, sell on DEX
    cost = ask * (1 + BINGX_FEE / 100)
    revenue = dex * (1 - slip) * (1 - DEX_FEE / 100)
    net2 = (revenue / cost - 1) * 100 - extra
    results.append(("اشتر BingX ← بع DEX", net2))
    return max(results, key=lambda r: r[1])


def load_state():
    try:
        with open(STATE_FILE) as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as fh:
        json.dump(state, fh)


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


def main():
    state = load_state()
    now = time.time()
    tickers = bingx_tickers()
    symbols = sorted(tickers, key=lambda s: tickers[s][2], reverse=True)
    symbols = [s for s in symbols if s not in BLOCKLIST][:MAX_SYMBOLS]
    print(f"BingX USDT pairs: {len(tickers)}, scanning {len(symbols)}")

    alerts = []
    for sym in symbols:
        try:
            pools = dex_pools(sym)
        except Exception as e:
            print("dex error", sym, e)
            time.sleep(1)
            continue
        bid, ask, _ = tickers[sym]
        for chain, pool in pools.items():
            gap = abs(pool["price"] / ((bid + ask) / 2) - 1) * 100
            if gap > MAX_SPREAD:
                continue
            direction, net = evaluate(sym, bid, ask, pool)
            if net < MIN_NET_PCT:
                continue
            key = f"{sym}:{chain}:{direction}"
            if now - state.get(key, 0) < COOLDOWN_MIN * 60:
                continue
            state[key] = now
            alerts.append((net, sym, chain, direction, bid, ask, pool))
        time.sleep(0.3)

    alerts.sort(reverse=True)
    for net, sym, chain, direction, bid, ask, pool in alerts[:10]:
        send(
            f"فرصة أربتراج: {sym}\n"
            f"الشبكة: {CHAINS[chain]} ({pool['dex']})\n"
            f"الاتجاه: {direction}\n"
            f"صافي الربح التقديري: {net:.2f}% على {TRADE_SIZE:.0f} USDT\n"
            f"BingX: bid {bid} / ask {ask}\n"
            f"DEX: {pool['price']}\n"
            f"السيولة: ${pool['liq']:,.0f} | حجم 24س: ${pool['vol']:,.0f}\n"
            f"عقد الأصل: {pool['addr']}\n"
            f"{pool['url']}\n"
            f"تحقق من هوية الأصل وشبكة الإيداع والسحب في BingX قبل أي تنفيذ."
        )
    state = {k: v for k, v in state.items() if now - v < 86400}
    save_state(state)
    print(f"Done. Alerts sent: {min(len(alerts), 10)}")


if __name__ == "__main__":
    main()
