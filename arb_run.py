#!/usr/bin/env python3
"""Runner for arb_alert_bot.py: same bot, with four upgrades (no edits to the big file).

1. Rich Telegram alert: ticker, buy/sell venues, verified net %, contract, liquidity, link, funding status.
2. Exchange funding check: rejects a network the exchange does not support (deposit/withdraw flags,
   or the exchange lists other networks but not this one) and uses the real withdrawal fee when known.
3. DexScreener lookup by VERIFIED contract address when a symbol search returns only look-alikes.
4. Default exchanges = BingX + LBank unless the EXCHANGES variable is set.
"""
import os
import time

import requests

# Must run before the bot module is imported (it reads settings at import time).
if not os.environ.get("EXCHANGES", "").strip():
    os.environ["EXCHANGES"] = "bingx,lbank"

import arb_alert_bot as m  # noqa: E402

# ---------------------------------------------------------------- 1) alert text
EXCHANGE_NAMES = {"bingx": "BingX", "binance": "Binance", "bybit": "Bybit", "okx": "OKX", "kucoin": "KuCoin",
                  "gate": "Gate.io", "lbank": "LBank", "kraken": "Kraken", "coinbase": "Coinbase"}


def format_alert(row):
    actual, symbol, ex, chain, direction, bid, ask, exact, price, pool, risky, network = row[:12]
    cex = EXCHANGE_NAMES.get(str(ex).lower(), str(ex))
    cfg = m.CHAIN_CONFIG.get(chain, {})
    chain_name = cfg.get("name", chain)
    dex = f"{'Jupiter' if cfg.get('solana') else 'KyberSwap'} ({chain_name})"
    buy, sell = (dex, cex) if direction == "dex2cex" else (cex, dex)
    lines = [
        f"🔔 {symbol} | شراء من: {buy} | بيع إلى: {sell}",
        f"صافي مؤكد بعرض سعر حقيقي: {actual:+.2f}% (نحو {actual * m.TRADE_SIZE / 100:.2f}$ على {m.TRADE_SIZE:g}$)",
        f"{cex}: bid {bid:.8g} / ask {ask:.8g} | DEX: {price:.8g}",
        f"سيولة ${pool['liq']:,.0f} | حجم 24س ${pool['vol']:,.0f} | عمر البركة {pool['age_h']:.0f} ساعة",
        f"الشبكة: {chain_name} | العقد: {pool['addr']}",
        "✅ العقد موثّق في CoinGecko",
    ]
    funding = network.get("funding")
    need = "الإيداع" if direction == "dex2cex" else "السحب"
    if funding is True:
        lines.append(f"✅ {cex} يدعم {need} على شبكة {chain_name}")
    else:
        lines.append(f"⚠️ حالة {need} على شبكة {chain_name} غير مؤكدة في {cex}؛ تحقق قبل أي تنفيذ")
    if direction == "cex2dex" and network.get("fee_usd"):
        lines.append(f"رسوم السحب المحسوبة: نحو {network['fee_usd']:.2f}$")
    if risky:
        lines.append("⚠️ بركة منخفضة السيولة/عمرها قصير")
    if pool.get("url"):
        lines.append(pool["url"])
    return "\n".join(lines) + "\n"


m.format_alert = format_alert

# ---------------------------------------------------------------- 2) exchange funding check
_orig_verify = m.verify_network
_bingx_loaded = {"done": False}


def _fee_usd(record, symbol, base, ask):
    fee = m.num(record.get("fee"))
    asset = str(record.get("fee_asset") or base).upper()
    if fee <= 0:
        return 0.0
    if asset in {symbol.upper(), base.upper()}:
        return fee * ask
    if asset in m.QUOTES:
        return fee
    return 0.0


_LB_CACHE = {}


def lbank_records(base):
    """LBank's V3 adapter publishes no network data, so read its public withdrawal config (best effort)."""
    key = base.upper()
    if key not in _LB_CACHE:
        rows = []
        try:
            r = requests.get("https://api.lbkex.com/v2/withdrawConfigs.do", params={"assetCode": key.lower()},
                             headers={"User-Agent": "arb-alert/5.0"}, timeout=20)
            r.raise_for_status()
            for item in (r.json().get("data") or []):
                chain = m.net_to_chain(item.get("chain"))
                if chain:
                    rows.append({"chain": chain, "dep": None, "wd": m.flag(item.get("canWithDraw")),
                                 "fee": m.num(item.get("fee")), "fee_asset": key, "contract": ""})
        except Exception as exc:
            print(f"lbank network lookup skipped {key} ({type(exc).__name__})")
        _LB_CACHE[key] = rows
    return _LB_CACHE[key]


def verify_network(exchange_id, currencies, symbol, chain, direction, dex_address, ask):
    result = _orig_verify(exchange_id, currencies, symbol, chain, direction, dex_address, ask)
    if result is None:
        return None
    result["funding"] = None
    if m.CHAIN_CONFIG.get(chain, {}).get("solana"):
        return result
    base, _ = m.split_multiplier(symbol)
    currency = next((v for k, v in (currencies or {}).items() if str(k).upper() in {symbol.upper(), base.upper()}), None)
    records = m.cex_network_records(currency, base) if isinstance(currency, dict) else []
    if exchange_id == "bingx" and not records:
        if not m.BINGX_NETWORKS and not _bingx_loaded["done"]:
            _bingx_loaded["done"] = True
            m.BINGX_NETWORKS = m.bingx_networks()  # needs the read-only BingX key; prints a note if missing
        records = list((m.BINGX_NETWORKS.get(symbol) or m.BINGX_NETWORKS.get(base) or {}).values())
    withdraw_list_only = False
    if exchange_id == "lbank" and not records:
        records = lbank_records(base)
        withdraw_list_only = True  # this list covers withdrawals only; deposits stay unknown
    if not records:
        return result  # the exchange does not publish networks for this coin: unknown
    mine = [r for r in records if r.get("chain") == chain]
    if not mine:
        if withdraw_list_only and direction == "dex2cex":
            return result
        return None  # the exchange lists other networks but not this one
    need = "dep" if direction == "dex2cex" else "wd"
    states = [r.get(need) for r in mine]
    if all(s is False for s in states):
        return None  # deposit/withdraw is explicitly closed
    result["funding"] = True if any(s is True for s in states) else None
    if direction == "cex2dex":
        fees = [f for f in (_fee_usd(r, symbol, base, ask) for r in mine if r.get(need) is not False) if f > 0]
        if fees:
            result["fee_usd"] = min(fees)
    return result


m.verify_network = verify_network

# ---------------------------------------------------------------- 3) DexScreener by verified address
SYM_ADDR = {}
_orig_cg = m.load_coingecko


def load_coingecko():
    _orig_cg()
    SYM_ADDR.clear()
    for (chain, addr), rows in m.CG_INDEX.items():
        symbols = {r[1] for r in rows if r[1]}
        if len(symbols) == 1:
            SYM_ADDR.setdefault(next(iter(symbols)), {}).setdefault(chain, []).append(addr)


m.load_coingecko = load_coingecko


def pool_by_address(symbol, chain, addrs):
    dex_chain = str(m.CHAIN_CONFIG[chain].get("dex_chain_id", chain))
    pairs = None
    for attempt in range(3):
        m.LIMITER_DEX.wait()
        r = requests.get(f"https://api.dexscreener.com/tokens/v1/{dex_chain}/{','.join(addrs[:30])}",
                         headers={"User-Agent": "arb-alert/5.0"}, timeout=25)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(4 * (attempt + 1))
            continue
        r.raise_for_status()
        pairs = r.json()
        break
    if not isinstance(pairs, list):
        return None
    allowed, best = set(addrs), None
    for p in pairs:
        token = p.get("baseToken") or {}
        if str(token.get("symbol") or "").upper() != symbol.upper():
            continue
        addr = m.token_address(chain, token.get("address"))
        price = m.num(p.get("priceUsd"))
        if addr not in allowed or price <= 0:
            continue
        liq = m.num((p.get("liquidity") or {}).get("usd"))
        tx = (p.get("txns") or {}).get("h24") or {}
        created = m.num(p.get("pairCreatedAt"))
        rec = {"price": price, "liq": liq, "vol": m.num((p.get("volume") or {}).get("h24")),
               "txn": m.num(tx.get("buys")) + m.num(tx.get("sells")),
               "age_h": max(0, (time.time() * 1000 - created) / 3.6e6) if created else 0,
               "dex": str(p.get("dexId") or ""), "url": str(p.get("url") or ""), "addr": addr, "ambiguous": False}
        if best is None or liq > best["liq"]:
            best = rec
    return best


_orig_pools = m.dex_pools


def dex_pools(symbol):
    result = _orig_pools(symbol)
    for chain, addrs in SYM_ADDR.get(symbol.upper(), {}).items():
        if chain not in m.CHAINS:
            continue
        current = result.get(chain)
        if current and m.contract_is_verified(chain, current["addr"], symbol):
            continue  # the symbol search already found the verified token
        try:
            rec = pool_by_address(symbol, chain, addrs)
        except Exception as exc:
            print(f"address lookup skipped {symbol}/{chain} ({type(exc).__name__})")
            continue
        if rec:
            result[chain] = rec
    return result


m.dex_pools = dex_pools

if __name__ == "__main__":
    m.main()
