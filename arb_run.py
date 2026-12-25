#!/usr/bin/env python3
"""Safe read-only overlay for arb_alert_bot.py.

Adds contract-address fallback discovery and richer Telegram alerts. Transfer
availability is reported only when exchange metadata explicitly confirms the
relevant direction. Uses the LBank V3 adapter, not the retired LBank V2 endpoint.
"""
from __future__ import annotations

import time

import requests

import arb_alert_bot as m
from wallet_links import bitget_wallet_pancakeswap_url, is_pancakeswap_pool
from telegram_card import format_telegram_card

EXCHANGE_NAMES = {
    "bingx": "BingX", "binance": "Binance", "bybit": "Bybit", "okx": "OKX",
    "kucoin": "KuCoin", "lbank": "LBank", "kraken": "Kraken",
    "coinbase": "Coinbase",
}


def format_alert(row: tuple) -> str:
    actual, symbol, exchange_id, chain, direction, bid, ask, _exact, price, pool, risky, network = row[:12]
    cex = EXCHANGE_NAMES.get(str(exchange_id).lower(), str(exchange_id))
    cfg = m.CHAIN_CONFIG.get(chain, {})
    chain_name = cfg.get("name", chain)
    dex_name = "Jupiter" if cfg.get("solana") else "KyberSwap"
    dex = f"{dex_name} ({chain_name})"
    buy, sell = (dex, cex) if direction == "dex2cex" else (cex, dex)
    transfer = "الإيداع" if direction == "dex2cex" else "السحب"

    # The route checker confirms only the transfer leg required by this direction.
    deposit_open = True if direction == "dex2cex" and (network or {}).get("network_confirmed") is True else None
    withdrawal_open = True if direction == "cex2dex" and (network or {}).get("network_confirmed") is True else None
    required_min_pct = m.profit_threshold(risky)
    strategy = "CEX↔DEX Spot"
    lines = format_telegram_card(
        strategy=strategy,
        symbol=symbol,
        chain=chain_name,
        buy_venue=buy,
        sell_venue=sell,
        trade_size_usd=m.TRADE_SIZE,
        net_profit_pct=actual,
        required_min_pct=required_min_pct,
        contract=str(pool.get("addr") or ""),
        deposit_open=deposit_open,
        withdrawal_open=withdrawal_open,
    ).split("\n")
    lines.extend([
        f"{cex} (متوسط تعبئة لحجم الصفقة): bid {bid:.8g} / ask {ask:.8g}",
        f"سعر DEX الأولي {price:.8g} | السيولة ${m.num(pool.get('liq')):,.0f} | حجم 24س ${m.num(pool.get('vol')):,.0f} | عمر المجمع {m.num(pool.get('age_h')):.0f} ساعة",
        "✅ عنوان العقد مطابق لهوية CoinGecko؛ السعر يتغير بسرعة وقابلية التنفيذ غير مضمونة.",
    ])

    if is_pancakeswap_pool(pool):
        lines.append("مصدر بيانات المجمع: PancakeSwap (مفهرس عبر DexScreener؛ وليس تأكيداً لإمكانية التنفيذ).")
        wallet_url = bitget_wallet_pancakeswap_url(chain, pool, direction, cfg)
        if wallet_url:
            lines.append("👛 افتح زوج PancakeSwap في Bitget Wallet للمراجعة اليدوية فقط: " + wallet_url)

    if (network or {}).get("network_confirmed") is True:
        status = f"تم التحقق آلياً من تطابق العقد وتفعيل {transfer} على الشبكة لدى المنصة؛ قد تتغير الحالة بعد الفحص."
    elif (network or {}).get("match"):
        status = f"تطابق الشبكة/العقد فقط؛ تفعيل {transfer} لدى المنصة غير مؤكد."
    else:
        status = f"تفعيل {transfer} على الشبكة لدى المنصة غير مؤكد؛ لا تعتمد على التنبيه للتحويل."
    lines.append(f"⚠️ {status}; تحقق من المنصة قبل أي تحويل.")

    fee_usd = m.num((network or {}).get("fee_usd"))
    if direction == "cex2dex" and fee_usd > 0:
        lines.append(f"تقدير تكلفة السحب المحتسب في صافي الربح: نحو ${fee_usd:.2f}؛ لا يؤكد توفر الشبكة.")
    if risky:
        lines.append(
            f"شروط الميم: عمر ≥{m.MEME_MIN_AGE_H:g} ساعة، صافي ≥{m.MEME_MIN_NET:g}%، "
            f"وانزلاق إضافي {m.MEME_SLIPPAGE:g}%."
        )
    if pool.get("url"):
        lines.append(str(pool["url"]))

    # Security evidence coverage is shown separately from route profitability.
    try:
        from risk_agent import assess_security
        goplus = pool.get("goplus_security")
        owner_controls = pool.get("owner_controls")
        if not isinstance(owner_controls, dict) and isinstance(goplus, dict):
            owner_controls = {
                "mintable": goplus.get("is_mintable"),
                "blacklist": goplus.get("is_blacklisted"),
                "pausable": goplus.get("transfer_pausable"),
                "owner_can_change_tax": goplus.get("slippage_modifiable"),
            }
        risk_report = assess_security(
            goplus, pool.get("honeypot_security"),
            pool.get("tokensniffer_security"), owner_controls
        )
        risk_label = "محجوب بإشارة خطر" if risk_report["blocked"] else (
            "بيانات مكتملة بلا إشارة حظر" if risk_report["status"] == "reviewed_no_flags"
            else "بيانات أمان غير مكتملة"
        )
        lines.append(f"🛡️ وكيل المخاطر: {risk_label} | اكتمال الأدلة {risk_report['confidence']}/100")
        if risk_report["reasons"]:
            lines.append("أسباب/نواقص الأمان: " + "؛ ".join(risk_report["reasons"][:3]))
    except Exception as exc:
        print(f"risk agent review skipped ({type(exc).__name__})")

    try:
        from context_agent import format_context
        lines.append(format_context(symbol))
    except Exception as exc:
        print(f"announcement context review skipped ({type(exc).__name__})")

    # Deterministic specialist agents review the already-confirmed row only.
    # Their score is advisory and cannot alter eligibility or calculated profit.
    try:
        from premium_intelligence import analyze_verified_row, format_candidate_review
        report = analyze_verified_row(row)
        lines.append(format_candidate_review(report))
    except Exception as exc:
        print(f"premium agent review skipped ({type(exc).__name__})")

    return "\n".join(lines) + "\n"


m.format_alert = format_alert

# Fallback by CoinGecko-listed contract addresses, used only when the symbol search
# did not already return a verified contract for that chain.
SYM_ADDR: dict[str, dict[str, list[str]]] = {}
_orig_load_coingecko = m.load_coingecko
_orig_dex_pools = m.dex_pools


def load_coingecko() -> None:
    _orig_load_coingecko()
    SYM_ADDR.clear()
    for (chain, address), rows in m.CG_INDEX.items():
        symbols = {row[1].upper() for row in rows if row[1]}
        if len(symbols) == 1:
            symbol = next(iter(symbols))
            values = SYM_ADDR.setdefault(symbol, {}).setdefault(chain, [])
            if address not in values:
                values.append(address)


m.load_coingecko = load_coingecko


def pool_by_address(symbol: str, chain: str, addresses: list[str]) -> dict | None:
    dex_chain = str(m.CHAIN_CONFIG[chain].get("dex_chain_id", chain))
    allowed = {m.token_address(chain, address) for address in addresses if address}
    allowed.discard("")
    if not allowed:
        return None

    pairs: list = []
    address_list = list(allowed)
    for offset in range(0, len(address_list), 30):
        batch = address_list[offset:offset + 30]
        batch_pairs = None
        for attempt in range(3):
            m.LIMITER_DEX.wait()
            response = requests.get(
                f"https://api.dexscreener.com/tokens/v1/{dex_chain}/{','.join(batch)}",
                headers={"User-Agent": "arb-alert/5.0"}, timeout=25,
            )
            if response.status_code == 429 or response.status_code >= 500:
                if attempt < 2:
                    time.sleep(4 * (attempt + 1))
                    continue
            response.raise_for_status()
            candidate = response.json()
            batch_pairs = candidate if isinstance(candidate, list) else []
            break
        if batch_pairs is None:
            return None
        pairs.extend(batch_pairs)

    best = None
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        token = pair.get("baseToken") or {}
        if str(token.get("symbol") or "").upper() != symbol.upper():
            continue
        address = m.token_address(chain, token.get("address"))
        price = m.num(pair.get("priceUsd"))
        if address not in allowed or price <= 0:
            continue
        liquidity = m.num((pair.get("liquidity") or {}).get("usd"))
        transactions = (pair.get("txns") or {}).get("h24") or {}
        created = m.num(pair.get("pairCreatedAt"))
        record = {
            "price": price,
            "liq": liquidity,
            "vol": m.num((pair.get("volume") or {}).get("h24")),
            "txn": m.num(transactions.get("buys")) + m.num(transactions.get("sells")),
            "age_h": max(0, (time.time() * 1000 - created) / 3.6e6) if created else 0,
            "dex": str(pair.get("dexId") or ""),
            "url": str(pair.get("url") or ""),
            "addr": address,
            "ambiguous": False,
        }
        if best is None or liquidity > best["liq"]:
            best = record
    return best


def dex_pools(symbol: str) -> dict[str, dict]:
    result = _orig_dex_pools(symbol)
    addresses_by_chain: dict[str, set[str]] = {}
    for source in (SYM_ADDR.get(symbol.upper(), {}), m.COINCARP_ADDR.get(symbol.upper(), {})):
        for chain, addresses in source.items():
            addresses_by_chain.setdefault(chain, set()).update(addresses)
    for chain, address_set in addresses_by_chain.items():
        if chain not in m.CHAINS:
            continue
        current = result.get(chain)
        if current and m.contract_is_verified(chain, current["addr"], symbol):
            continue
        try:
            record = pool_by_address(symbol, chain, sorted(address_set))
        except Exception as exc:
            print(f"address lookup skipped {symbol}/{chain} ({type(exc).__name__})")
            continue
        if record:
            result[chain] = record
    return result


m.dex_pools = dex_pools

# Optional AI advisory layer. It runs only after deterministic checks have selected
# alerts, and it cannot change candidate eligibility, prices, profit, or execution.
from ai_review import review_alerts as _review_alerts

_original_send_alerts = m.send_alerts

def _send_alerts_with_ai(alerts: list[str]) -> bool:
    return _original_send_alerts(_review_alerts(alerts))

m.send_alerts = _send_alerts_with_ai

# Optional P2P.Army observer. It is a separate P2P signal channel and never
# enters Spot CEX/DEX eligibility or the scanner's profit calculation.
_original_main = m.main

def _main_with_p2p_observer():
    result = _original_main()
    try:
        from p2p_army import scan_p2p_army, format_p2p_alert
        p2p_rows, diagnostics = scan_p2p_army()
        print("P2P.Army diagnostics:", diagnostics, flush=True)
        if p2p_rows:
            # Send derived aggregate signals only; raw ad rows are not persisted or relayed.
            m.send_alerts([format_p2p_alert(row) for row in p2p_rows[:5]])
    except Exception as exc:
        print(f"P2P.Army observer skipped ({type(exc).__name__})", flush=True)
    return result

m.main = _main_with_p2p_observer

if __name__ == "__main__":
    m.main()
