"""PAPER-only CEX/DEX spot scanner with verified contracts and resilient alerts."""
from __future__ import annotations
import csv, datetime as dt, json, os, re, time
from pathlib import Path
import requests
import agent

PLATFORM = {"bsc":"binance-smart-chain","base":"base","polygon":"polygon-pos"}
RPC = {"bsc":"https://bsc-rpc.publicnode.com","base":"https://base-rpc.publicnode.com","polygon":"https://polygon-bor-rpc.publicnode.com"}
CG = "https://api.coingecko.com/api/v3"
MIN_GAP = float(os.getenv("MIN_GAP_PCT", "0.01"))
CONFIRM_BUDGET_SEC = int(os.getenv("CONFIRM_BUDGET_SEC", "480"))
RUN_BUDGET_SEC = int(os.getenv("RUN_BUDGET_SEC", "1500"))
CACHE, STATE = Path("tokens_cache.json"), Path("alerts_state.json")
ADDRESS_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent":"arb-bot-paper-scanner/2.0"})
MIN_REPORT_NET_USD = float(os.getenv("MIN_REPORT_NET_USD","0.10"))
MAX_PLAUSIBLE_NET_USD = float(os.getenv("MAX_PLAUSIBLE_NET_USD",str(agent.SIZE_USD*0.50)))
ALERT_COOLDOWN_SEC = int(os.getenv("ALERT_COOLDOWN_SEC","14400"))
ALERT_CHANGE_PCT = float(os.getenv("ALERT_CHANGE_PCT","0.25"))
MIN_CEX_ARB_PCT = max(0.0, float(os.getenv("MIN_CEX_ARB_PCT", os.getenv("CEX_CEX_MIN_NET_PCT", "1.0"))))
MAX_PLAUSIBLE_CEX_NET_PCT = max(MIN_CEX_ARB_PCT, float(os.getenv("MAX_PLAUSIBLE_CEX_NET_PCT", "10.0")))
MIN_CEX_QUOTE_VOL = max(0.0, float(os.getenv("MIN_CEX_QUOTE_VOL", "0")))
CEX_CEX_SIZE_USD = 0.0 if agent.TRADE_MODE == "MONITOR" else (10.0 if agent.TRADE_MODE == "AUTO" else max(1.0, float(os.getenv("CEX_CEX_SIZE_USD", str(agent.SIZE_USD)))))
CEX_CEX_MAX_PAIRS = max(1, int(os.getenv("CEX_CEX_MAX_PAIRS", "100")))
FUNDING_ENABLED = False  # Hard lock: this repository scanner is Spot-only.
FUNDING_MIN_ABS_PCT = max(0.0, float(os.getenv("FUNDING_MIN_ABS_PCT", "0.05")))


def load_state():
    try:
        data=json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(data,dict):
            raw_sent=data.get("sent") if isinstance(data.get("sent"),dict) else {}
            migrated={}
            for key,value in raw_sent.items():
                key=str(key)
                if key.startswith(("DEX|","CEX|")):
                    key="ASSET|"+key.split("|",1)[1].strip().upper()
                previous=migrated.get(key)
                try:
                    if previous is None or float((value or {}).get("ts",0)) >= float((previous or {}).get("ts",0)):
                        migrated[key]=value
                except (AttributeError,TypeError,ValueError):
                    migrated[key]=value
            data["sent"]=migrated
            data.setdefault("cursor",0)
            return data
    except (OSError,ValueError,TypeError): pass
    return {"sent":{},"cursor":0}

def save_state(state):
    cutoff=time.time()-7*86400; cleaned={}
    for key,value in (state.get("sent") or {}).items():
        try:
            if isinstance(value,dict) and float(value.get("ts",0))>=cutoff: cleaned[key]=value
        except (TypeError,ValueError): continue
    state["sent"]=cleaned
    temp=STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding="utf-8")
    temp.replace(STATE)

def get(url,**params):
    last_error=None
    for attempt in range(5):
        try:
            response=SESSION.get(url,params=params,timeout=25)
            if response.status_code==429:
                try: wait=int(response.headers.get("Retry-After",""))
                except (TypeError,ValueError): wait=5*(attempt+1)
                time.sleep(max(1,min(45,wait))); continue
            response.raise_for_status(); return response.json()
        except (requests.RequestException,ValueError) as exc:
            last_error=exc
            if attempt==4: break
            time.sleep(min(20,2**attempt))
    raise RuntimeError(f"GET failed for {url}: {type(last_error).__name__ if last_error else 'rate limited'}")

def decimals(chain,addr):
    if chain not in RPC or not ADDRESS_RE.fullmatch(addr): raise ValueError("invalid chain or EVM contract address")
    last_error=None
    for attempt in range(3):
        try:
            response=SESSION.post(RPC[chain],timeout=15,json={"jsonrpc":"2.0","id":1,"method":"eth_call","params":[{"to":addr,"data":"0x313ce567"},"latest"]})
            response.raise_for_status(); result=response.json().get("result")
            if not isinstance(result,str) or not result.startswith("0x") or result=="0x": raise ValueError("token decimals call returned no result")
            value=int(result,16)
            if not 0<=value<=36: raise ValueError(f"implausible token decimals: {value}")
            return value
        except (requests.RequestException,ValueError,TypeError) as exc:
            last_error=exc
            if attempt<2: time.sleep(1+attempt)
    raise RuntimeError(f"RPC decimals lookup failed: {type(last_error).__name__ if last_error else 'unknown'}")

def build_tokens():
    """Resolve exchange-listed USDT tickers to CoinGecko IDs and exact EVM contracts."""
    if CACHE.exists():
        try:
            old=json.loads(CACHE.read_text(encoding="utf-8"))
            cached_cexes = set(old.get("cexes") or [])
            if (time.time()-float(old.get("time",0))<21600 and old.get("tokens")
                    and set(agent.CEXES).issubset(cached_cexes)):
                return old["tokens"]
        except (OSError,ValueError,TypeError): pass
    coin_rows=get(CG+"/coins/list",include_platform="true")
    coins={row["id"]:row.get("platforms") or {} for row in coin_rows if isinstance(row,dict) and row.get("id")}
    tokens={}
    for cex in agent.CEXES:
        for page in range(1,60):
            try:
                payload=get(f"{CG}/exchanges/{cex}/tickers",page=page)
            except Exception as exc:
                print(f"CoinGecko tickers skipped for {cex} page {page}: {type(exc).__name__}")
                break
            tickers=payload.get("tickers",[]) if isinstance(payload,dict) else []
            if not tickers: break
            for ticker in tickers:
                if not isinstance(ticker,dict) or str(ticker.get("target","")).upper()!="USDT": continue
                symbol=str(ticker.get("base") or "").strip().upper(); coin_id=ticker.get("coin_id")
                if not symbol or not coin_id: continue
                platforms=coins.get(coin_id,{})
                for chain,platform in PLATFORM.items():
                    address=str(platforms.get(platform) or "").strip()
                    if ADDRESS_RE.fullmatch(address) and address.lower()!=agent.STABLE[chain][0].lower():
                        tokens[f"{cex}|{symbol}|{chain}|{address.lower()}"]=[cex,symbol,chain,address]
            time.sleep(0.5)
    if not tokens: raise RuntimeError("CoinGecko returned no exchange-listed tokens with supported contracts")
    result=list(tokens.values()); temp=CACHE.with_suffix(".tmp")
    temp.write_text(json.dumps({
        "time": time.time(), "cexes": sorted(agent.CEXES), "tokens": result
    }), encoding="utf-8"); temp.replace(CACHE)
    return result

def dex_prices(chain,addresses):
    """DEX prices are discovery references only; route quotes confirm candidates."""
    best={}; todo=sorted({str(a).lower() for a in addresses if ADDRESS_RE.fullmatch(str(a))})
    for offset in range(0,len(todo),30):
        batch=todo[offset:offset+30]
        try: pairs=get(f"https://api.dexscreener.com/tokens/v1/{chain}/{','.join(batch)}")
        except Exception as exc:
            print(f"DEX lookup failed {chain} batch {offset}: {type(exc).__name__}"); continue
        if not isinstance(pairs,list): continue
        requested=set(batch)
        for pair in pairs:
            if not isinstance(pair,dict): continue
            try:
                liquidity=float((pair.get("liquidity") or {}).get("usd") or 0)
                base_price=float(pair.get("priceUsd") or 0)
            except (TypeError,ValueError): continue
            if base_price<=0: continue
            base=pair.get("baseToken") or {}; quote_token=pair.get("quoteToken") or {}
            base_addr=str(base.get("address") or "").lower(); quote_addr=str(quote_token.get("address") or "").lower()
            if base_addr in requested and (base_addr not in best or liquidity>best[base_addr][1]):
                best[base_addr]=(base_price,liquidity)
            if quote_addr in requested:
                try:
                    native_price=float(pair.get("priceNative") or 0)
                    quote_price=base_price/native_price if native_price>0 else 0
                except (TypeError,ValueError): quote_price=0
                if quote_price>0 and (quote_addr not in best or liquidity>best[quote_addr][1]):
                    best[quote_addr]=(quote_price,liquidity)
        time.sleep(0.2)
    return {address:value[0] for address,value in best.items()}

def candidates(tokens,cex_prices,dex):
    """Broad 1% price-gap prefilter; deliberately no liquidity or 24h-volume cutoff."""
    found=[]
    for cex,symbol,chain,address in tokens:
        ticker=cex_prices.get(cex,{}).get(f"{symbol}/USDT") or {}
        if not isinstance(ticker,dict): continue
        try:
            dex_price=float(dex.get(chain,{}).get(address.lower()) or 0)
            bid=float(ticker.get("bid") or 0); ask=float(ticker.get("ask") or 0)
        except (TypeError,ValueError): continue
        if dex_price<=0: continue
        gaps=[abs(value/dex_price-1) for value in (bid,ask) if value>0]
        gap=max(gaps,default=0.0)
        if gap>=MIN_GAP: found.append((gap,cex,symbol,chain,address))
    return sorted(found,key=lambda row:(row[0],row[1],row[2],row[3],row[4].lower()),reverse=True)

def normalize_asset_symbol(value):
    """Normalize a market/base symbol so the same coin is grouped across route types."""
    base = str(value or "").strip().upper()
    if "/" in base:
        base = base.split("/", 1)[0]
    if ":" in base:
        base = base.split(":", 1)[0]
    return re.sub(r"[^A-Z0-9._-]", "", base)


def asset_alert_key(symbol, chain=None, contract=None):
    """Stable asset identity: chain+contract for CEX-DEX; ticker fallback for CEX-only."""
    base = normalize_asset_symbol(symbol)
    if not base:
        return ""
    network = str(chain or "").strip().lower()
    address = str(contract or "").strip().lower()
    if network and ADDRESS_RE.fullmatch(address):
        return f"TOKEN|{network}|{address}"
    return f"ASSET|{base}"


def route_asset_identity(row):
    """Return the strongest identity available for a confirmed CEX-DEX row."""
    try:
        symbol, chain, contract = row[3], row[2], row[6]
    except (IndexError, TypeError):
        return asset_alert_key("")
    return asset_alert_key(symbol, chain, contract)


def select_best_routes_per_asset(dex_rows, cex_rows):
    """Choose exactly one highest-net-USD confirmed Spot route per normalized symbol."""
    best_dex = {}
    best_cex = {}
    suppressed = dust = 0

    for row in dex_rows:
        try:
            asset = route_asset_identity(row)
            net_usd = float(row[5])
        except (IndexError, TypeError, ValueError, OverflowError):
            suppressed += 1
            continue
        if not asset:
            suppressed += 1
            continue
        if net_usd < MIN_REPORT_NET_USD:
            dust += 1
            continue
        previous = best_dex.get(asset)
        if previous is None or net_usd > float(previous[5]):
            if previous is not None:
                suppressed += 1
            best_dex[asset] = row
        else:
            suppressed += 1

    for row in cex_rows:
        asset = normalize_asset_symbol(row.get("symbol", ""))
        if not asset:
            suppressed += 1
            continue
        try:
            net_usd = float(row.get("net_usd", 0))
        except (TypeError, ValueError, OverflowError):
            suppressed += 1
            continue
        previous = best_cex.get(asset)
        if previous is None or net_usd > float(previous.get("net_usd", 0)):
            if previous is not None:
                suppressed += 1
            best_cex[asset] = row
        else:
            suppressed += 1

    dex_winners = []
    cex_winners = []
    # DEX assets use chain+contract; CEX-only assets use normalized ticker.
    # Different contracts sharing a ticker must never be collapsed together.
    dex_winners = list(best_dex.values())
    cex_winners = list(best_cex.values())
    return dex_winners, cex_winners, suppressed, dust


def should_notify(key,net_usd,sent,now_ts):
    prev=sent.get(key)
    # Migrate old ticker-only state conservatively during the first contract-keyed run.
    if not isinstance(prev,dict) and key.startswith("TOKEN|"):
        legacy_symbol = key.rsplit("|", 1)[-1].upper()
        prev=sent.get("ASSET|"+legacy_symbol)
    if not isinstance(prev,dict): return True
    try: elapsed=now_ts-float(prev.get("ts",0)); prev_net=float(prev.get("net",0))
    except (TypeError,ValueError): return True
    if elapsed>=ALERT_COOLDOWN_SEC or prev_net<=0: return True
    return abs(net_usd-prev_net)/prev_net>=ALERT_CHANGE_PCT


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 and number < float("inf") else None


def _buy_book_fill(asks, budget_usd):
    remaining = float(budget_usd)
    quantity = spent = 0.0
    for level in asks or []:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue
        price, amount = _positive(level[0]), _positive(level[1])
        if price is None or amount is None:
            continue
        take = min(amount, remaining / price)
        quantity += take
        cost = take * price
        spent += cost
        remaining -= cost
        if remaining <= max(1e-8, budget_usd * 1e-10):
            return quantity, spent
    return None


def _sell_book_fill(bids, quantity):
    remaining, proceeds = float(quantity), 0.0
    for level in bids or []:
        if not isinstance(level, (list, tuple)) or len(level) < 2:
            continue
        price, amount = _positive(level[0]), _positive(level[1])
        if price is None or amount is None:
            continue
        take = min(amount, remaining)
        proceeds += take * price
        remaining -= take
        if remaining <= max(1e-10, quantity * 1e-10):
            return proceeds
    return None


def _market_taker_fee(exchange, symbol):
    market = getattr(exchange, "markets", {}).get(symbol, {})
    fee = market.get("taker") if isinstance(market, dict) else None
    try:
        fee = float(fee)
        if 0 <= fee <= 0.05:
            return fee
    except (TypeError, ValueError, OverflowError):
        pass
    return float(agent.CEXES.get(getattr(exchange, "id", ""), 0.001))


def cex_cex_candidates(exchanges, prices):
    """Build every cross-venue Spot direction; no default 24h-volume filter."""
    by_symbol = {}
    for name, tickers in prices.items():
        exchange = exchanges.get(name)
        if exchange is None or not isinstance(tickers, dict):
            continue
        markets = getattr(exchange, "markets", {})
        for symbol, ticker in tickers.items():
            if not isinstance(symbol, str) or not symbol.endswith("/USDT") or not isinstance(ticker, dict):
                continue
            market = markets.get(symbol)
            if not isinstance(market, dict) or market.get("spot") is not True or market.get("active") is False:
                continue
            bid, ask = _positive(ticker.get("bid")), _positive(ticker.get("ask"))
            if bid is None or ask is None or ask < bid:
                continue
            volume = _positive(ticker.get("quoteVolume"))
            if MIN_CEX_QUOTE_VOL > 0 and volume is not None and volume < MIN_CEX_QUOTE_VOL:
                continue
            by_symbol.setdefault(symbol, []).append((name, bid, ask, volume))
    candidates = []
    for symbol, venues in by_symbol.items():
        for buy in venues:
            for sell in venues:
                if buy[0] == sell[0]:
                    continue
                gross_pct = (sell[1] - buy[2]) / buy[2] * 100.0
                buy_fee = _market_taker_fee(exchanges[buy[0]], symbol)
                sell_fee = _market_taker_fee(exchanges[sell[0]], symbol)
                net_estimate = gross_pct - (buy_fee + sell_fee) * 100.0
                if net_estimate >= MIN_CEX_ARB_PCT:
                    known_volumes = [v for v in (buy[3], sell[3]) if v is not None]
                    candidates.append({
                        "symbol": symbol, "buy_ex": buy[0], "sell_ex": sell[0],
                        "gross_pct": gross_pct, "estimated_net_pct": net_estimate,
                        "min_volume": min(known_volumes) if known_volumes else None,
                    })
    candidates.sort(key=lambda row: row["estimated_net_pct"], reverse=True)
    return candidates[:CEX_CEX_MAX_PAIRS]



def _inspect_book_snapshot(book, max_age_ms=12000, now_ms=None):
    """Validate order-book integrity and reject stale timestamped snapshots.

    A missing timestamp is not proof of freshness. It is rejected from the
    confirmed CEX-CEX path by default; operators may explicitly opt into
    timestamp-less books for monitoring with ORDERBOOK_ALLOW_UNKNOWN_TIMESTAMP=1.
    """
    if not isinstance(book, dict):
        return {"ok": False, "reason": "book_missing", "freshness": "unknown"}
    bids, asks = book.get("bids"), book.get("asks")
    if not isinstance(bids, list) or not isinstance(asks, list) or not bids or not asks:
        return {"ok": False, "reason": "book_side_missing", "freshness": "unknown"}
    try:
        best_bid = float(bids[0][0])
        best_ask = float(asks[0][0])
        if not (best_bid > 0 and best_ask > 0):
            raise ValueError("non-positive top price")
        if best_bid > best_ask:
            return {"ok": False, "reason": "crossed_book", "freshness": "unknown"}
        for side in (bids, asks):
            for level in side:
                if not isinstance(level, (list, tuple)) or len(level) < 2:
                    return {"ok": False, "reason": "malformed_level", "freshness": "unknown"}
                if float(level[0]) <= 0 or float(level[1]) <= 0:
                    return {"ok": False, "reason": "invalid_level", "freshness": "unknown"}
    except (TypeError, ValueError, IndexError, OverflowError):
        return {"ok": False, "reason": "invalid_top_of_book", "freshness": "unknown"}
    stamp = book.get("timestamp")
    if stamp is None:
        allow_unknown = os.getenv("ORDERBOOK_ALLOW_UNKNOWN_TIMESTAMP", "0").strip() == "1"
        return {
            "ok": allow_unknown,
            "reason": "" if allow_unknown else "orderbook_timestamp_missing",
            "freshness": "unknown", "age_ms": None,
        }
    try:
        stamp = float(stamp)
        if stamp <= 0:
            raise ValueError("invalid timestamp")
        # CCXT timestamps are milliseconds; tolerate seconds from custom adapters.
        if stamp < 100000000000:
            stamp *= 1000
        current = float(now_ms if now_ms is not None else time.time() * 1000)
        age = current - stamp
        if age < -5000:
            return {"ok": False, "reason": "future_orderbook_timestamp", "freshness": "unknown"}
        age = max(0.0, age)
    except (TypeError, ValueError, OverflowError):
        return {"ok": False, "reason": "invalid_timestamp", "freshness": "unknown"}
    if age > max(1, int(max_age_ms)):
        return {"ok": False, "reason": "stale_orderbook", "freshness": "stale", "age_ms": age}
    return {"ok": True, "reason": "", "freshness": "fresh", "age_ms": age}

def confirm_cex_cex(exchanges, prices):
    """Confirm both books independently at each configured PAPER size."""
    confirmed, books = [], {}
    sizes = agent.EVALUATION_SIZES
    if not sizes:
        return confirmed
    for candidate in cex_cex_candidates(exchanges, prices):
        buy_name, sell_name, symbol = candidate["buy_ex"], candidate["sell_ex"], candidate["symbol"]
        try:
            for name in (buy_name, sell_name):
                key = (name, symbol)
                if key not in books:
                    books[key] = exchanges[name].fetch_order_book(symbol, limit=20)
            max_age_ms = int(os.getenv("ORDERBOOK_MAX_AGE_MS", "12000"))
            buy_quality = _inspect_book_snapshot(books[(buy_name, symbol)], max_age_ms=max_age_ms)
            sell_quality = _inspect_book_snapshot(books[(sell_name, symbol)], max_age_ms=max_age_ms)
            if not buy_quality["ok"] or not sell_quality["ok"]:
                reason = buy_quality.get("reason") if not buy_quality["ok"] else sell_quality.get("reason")
                print(f"CEX-CEX orderbook rejected {symbol} {buy_name}->{sell_name}: {reason}")
                continue
            buy_fee = _market_taker_fee(exchanges[buy_name], symbol)
            sell_fee = _market_taker_fee(exchanges[sell_name], symbol)
            for size in sizes:
                bought = _buy_book_fill(books[(buy_name, symbol)].get("asks"), size)
                if not bought:
                    continue
                quantity, spent = bought
                proceeds = _sell_book_fill(books[(sell_name, symbol)].get("bids"), quantity)
                if proceeds is None:
                    continue
                net_usd = proceeds * (1 - sell_fee) - spent * (1 + buy_fee)
                net_pct = net_usd / (spent * (1 + buy_fee)) * 100.0
                if net_pct >= MIN_CEX_ARB_PCT:
                    confirmed.append({
                        **candidate, "net_usd": net_usd, "net_pct": net_pct,
                        "spent_usd": spent, "proceeds_usd": proceeds, "size_usd": size,
                        "buy_orderbook_freshness": buy_quality["freshness"],
                        "sell_orderbook_freshness": sell_quality["freshness"],
                        "buy_orderbook_age_ms": buy_quality.get("age_ms"),
                        "sell_orderbook_age_ms": sell_quality.get("age_ms"),
                        "suspicious": (net_pct > MAX_PLAUSIBLE_CEX_NET_PCT or net_usd > MAX_PLAUSIBLE_NET_USD),
                    })
        except Exception as exc:
            print(f"CEX-CEX confirmation skipped {symbol} {buy_name}->{sell_name}: {type(exc).__name__}")
    return sorted(confirmed, key=lambda row: row["net_pct"], reverse=True)


def fetch_funding_snapshot(limit=5):
    """Funding is derivative-only context, never a Spot signal or part of Spot profit."""
    if not FUNDING_ENABLED:
        return []
    try:
        import ccxt
    except ImportError:
        return []
    rows = []
    for name in ("bingx", "binance", "bybit"):
        if name not in agent.CEXES:
            continue
        try:
            exchange = getattr(ccxt, name)({
                "enableRateLimit": True, "timeout": 20000,
                "options": {"defaultType": "swap"},
            })
            if not exchange.has.get("fetchFundingRates"):
                continue
            exchange.load_markets()
            for symbol, info in (exchange.fetch_funding_rates() or {}).items():
                if not isinstance(info, dict) or info.get("fundingRate") is None:
                    continue
                rate = float(info["fundingRate"]) * 100.0
                if abs(rate) >= FUNDING_MIN_ABS_PCT:
                    rows.append({
                        "exchange": name, "symbol": symbol, "funding_pct": rate,
                        "interval": info.get("interval") or info.get("fundingInterval"),
                    })
        except Exception as exc:
            print(f"Funding context unavailable for {name}: {type(exc).__name__}")
    rows.sort(key=lambda row: abs(row["funding_pct"]), reverse=True)
    return rows[:limit]


def format_cex_sections(confirmed, funding, sent, now_ts):
    fresh, suspicious, pending = [], [], {}
    suppressed = 0
    seen_symbols = set()
    # confirmed is sorted by net profit: keep only the best route per Spot asset.
    for row in sorted(confirmed, key=lambda item: item.get("net_usd", 0), reverse=True):
        base_symbol = normalize_asset_symbol(row.get("symbol", ""))
        if not base_symbol or base_symbol in seen_symbols:
            suppressed += 1
            continue
        seen_symbols.add(base_symbol)
        key = asset_alert_key(base_symbol)
        if not should_notify(key, row["net_usd"], sent, now_ts):
            suppressed += 1
            continue
        pending[key] = {"ts": now_ts, "net": row["net_usd"], "symbol": base_symbol}
        (suspicious if row["suspicious"] else fresh).append(row)
    lines = [
        f"فرص CEX↔CEX بعد فحص العمق والرسوم: {len(fresh)} | مشبوهة: {len(suspicious)} | مكررة مكتومة: {suppressed}",
        f"حجم المحاكاة: {CEX_CEX_SIZE_USD:.2f} USDT | حد الصافي: {MIN_CEX_ARB_PCT:.2f}% | حد تصنيف الشبهة: {MAX_PLAUSIBLE_CEX_NET_PCT:.2f}% | حد حجم 24س: {MIN_CEX_QUOTE_VOL:.0f} (صفر = بلا حد)",
    ]
    if fresh:
        lines.append("فرص CEX↔CEX PAPER جديدة:")
        for row in fresh[:15]:
            volume = "غير متاح" if row["min_volume"] is None else "$" + f"{row['min_volume']:,.0f}"
            lines.append(
                f"{row['symbol'].split('/')[0]} | شراء {row['buy_ex']} ← بيع {row['sell_ex']} | "
                f"صافي {row['net_pct']:+.3f}% (" + "$" + f"{row['net_usd']:+.4f}" + ") | حجم أدنى معروف: " + volume
                + f" | حداثة الدفتر: شراء={row.get('buy_orderbook_freshness', 'unknown')}، بيع={row.get('sell_orderbook_freshness', 'unknown')}"
            )
    else:
        lines.append("لا توجد فرص CEX↔CEX جديدة اجتازت فحص عمق دفتر الأوامر والرسوم في هذه الدورة.")
    if suspicious:
        lines.append("⚠️ فجوات مرتفعة بصورة غير معتادة — لا تعتمدها دون تحقق مستقل:")
        for row in suspicious[:10]:
            lines.append(
                f"{row['symbol']} | {row['buy_ex']} → {row['sell_ex']} | "
                f"{row['net_pct']:.2f}% | " + "$" + f"{row['net_usd']:.4f}"
            )
    if funding:
        lines.append("معلومات Funding من أسواق العقود فقط (ليست فرص Spot ولا تدخل في حساب الربح):")
        for row in funding:
            interval = f" | الفترة: {row['interval']}" if row["interval"] else ""
            lines.append(f"• {row['exchange']} | {row['symbol']} | {row['funding_pct']:+.4f}%{interval}")
    return "\n".join(lines), pending


def _append_rows(rows):
    new_file=not os.path.exists(agent.LOG)
    with open(agent.LOG,"a",newline="",encoding="utf-8") as handle:
        writer=csv.writer(handle)
        if new_file: writer.writerow(["time_utc","cex","chain","symbol","direction","net_usd"])
        writer.writerows([row[:6] for row in rows])

def _make_report(tokens,found,checked,failed,rows,issues,fresh,suspicious,suppressed,dust):
    header=("🧪 تقرير ماسح PAPER — Spot فقط\n"
      "قراءة ومحاكاة فقط: لا أوامر شراء/بيع، لا توقيع، لا تحويلات.\n"
      "الأسعار وعروض المسارات تقديرية وليست ضمانًا لإمكانية التنفيذ.\n"
      f"الرموز: {len(tokens)} | المرشحات: {len(found)} | فحوص التأكيد: {checked} | أخطاء المرشحين: {failed} | نتائج PAPER: {len(rows)}\n"
      f"فرص جديدة منطقية: {len(fresh)} | فجوات مشبوهة: {len(suspicious)} | مكررة مكتومة: {suppressed} | أقل من حد التقرير: {dust}")
    sections=[header]
    if fresh:
        sections.append("فرص PAPER الجديدة (تحقق يدويًا من العقد وحالة الإيداع/السحب):\n"+"\n".join(
          f"{r[3]} | {r[2]} | {r[1]} | {r[4]} | صافي تقديري: {r[5]:.4f} USD" for r in fresh[:40]))
    else: sections.append("لا توجد فرص جديدة اجتازت فحص العمق وعروض المسارات في هذه الدورة.")
    if suspicious:
        sections.append("⚠️ فجوات غير منطقية / مشبوهة — لا تعتمدها كفرص:\n"+"\n".join(
          f"{r[3]} | {r[2]} | {r[1]} | {r[4]} | {r[5]:.4f} USD" for r in suspicious[:15]))
    if issues:
        sections.append("مشكلات المصادر (مختصر): "+"؛ ".join(issues[:6])+(f"؛ ومشكلات أخرى: {len(issues)-6}" if len(issues)>6 else ""))
    return "\n\n".join(sections)

def main():
    if os.getenv("PAUSED","").strip()=="1":
        print("scan paused by PAUSED=1"); return
    run_started=time.monotonic(); state=load_state(); sent=state["sent"]; now_ts=time.time()
    tokens=build_tokens(); exchanges={}; prices={}; issues=[]
    for name in agent.CEXES:
        if time.monotonic()-run_started>RUN_BUDGET_SEC:
            issues.append("تجاوز وقت التشغيل أثناء تحميل الأسواق"); break
        try:
            import ccxt
            exchange=getattr(ccxt,name)({"enableRateLimit":True,"timeout":30000})
            exchange.load_markets()
            exchanges[name] = exchange
            raw_tickers = exchange.fetch_tickers()
            # Strict Spot-only universe; derivative and unknown market types are excluded.
            prices[name] = {
                symbol: ticker for symbol, ticker in (raw_tickers or {}).items()
                if isinstance(ticker, dict)
                and isinstance(exchange.markets.get(symbol), dict)
                and exchange.markets[symbol].get("spot") is True
                and exchange.markets[symbol].get("active") is not False
            }
        except Exception as exc:
            issues.append(f"{name}: {type(exc).__name__}"); print(f"{name} market data unavailable: {type(exc).__name__}")
    if not exchanges: raise RuntimeError("all CEX adapters failed; no scan performed")
    dex={}
    for chain in PLATFORM:
        if time.monotonic()-run_started>RUN_BUDGET_SEC:
            issues.append("تجاوز وقت التشغيل قبل اكتمال استعلامات DEX"); dex[chain]={}; continue
        dex[chain]=dex_prices(chain,[row[3] for row in tokens if row[2]==chain])
    found=candidates(tokens,prices,dex); rows=[]; checked=failed=0; decimals_cache={}
    confirm_started=time.monotonic(); cursor=int(state.get("cursor",0))%len(found) if found else 0
    ordered=found[cursor:]+found[:cursor] if found else []; processed=0
    for _,cex,symbol,chain,address in ordered:
        if time.monotonic()-confirm_started>CONFIRM_BUDGET_SEC or time.monotonic()-run_started>RUN_BUDGET_SEC:
            print("confirmation budget reached; remaining candidates deferred"); break
        processed+=1
        if cex not in exchanges: continue
        try:
            market_symbol=f"{symbol}/USDT"; market=exchanges[cex].markets.get(market_symbol)
            if not isinstance(market,dict) or market.get("spot") is not True or market.get("active") is False: continue
            key=(chain,address.lower())
            if key not in decimals_cache: decimals_cache[key]=decimals(chain,address)
            book=exchanges[cex].fetch_order_book(market_symbol,limit=20)
            checked += 1
            if agent.TRADE_MODE != "MONITOR":
                for size in agent.EVALUATION_SIZES:
                    results=agent.evaluate(book,agent.CEXES[cex],chain,address,decimals_cache[key],size=size)
                    for side,net in results:
                        if net>agent.minimum_net_usd(size):
                            timestamp=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                            rows.append([timestamp,cex,chain,symbol,side,round(net,4),address.lower(),size])
        except Exception as exc:
            failed+=1; issues.append(f"{cex}/{symbol}/{chain}: {type(exc).__name__}")
            print(f"candidate failed {cex}/{symbol}/{chain}: {type(exc).__name__}")
        time.sleep(0.2)
    state["cursor"]=(cursor+processed)%len(found) if found else 0
    # Persist progress, but do not mark alert cooldowns before Telegram confirms delivery.
    save_state(state); _append_rows(rows)
    # Select the highest confirmed net-USD route per asset across both Spot strategies.
    cex_confirmed=[] if agent.TRADE_MODE == "MONITOR" else confirm_cex_cex(exchanges, prices)
    dex_winners, winning_cex, suppressed, dust = select_best_routes_per_asset(rows, cex_confirmed)

    fresh=[]; suspicious=[]; pending={}
    for row in sorted(dex_winners,key=lambda item:-float(item[5])):
        asset=str(row[3]).strip().upper()
        net_usd=float(row[5])
        alert_key=route_asset_identity(row)
        if not should_notify(alert_key,net_usd,sent,now_ts):
            suppressed += 1
            continue
        pending[alert_key]={"ts":now_ts,"net":net_usd,"symbol":asset,"chain":str(row[2]).lower(),"contract":str(row[6]).lower()}
        (suspicious if net_usd>MAX_PLAUSIBLE_NET_USD else fresh).append(row)

    message = _make_report(tokens, found, checked, failed, rows, issues, fresh, suspicious, suppressed, dust)
    if agent.TRADE_MODE == "MONITOR":
        message = "👁 وضع المراقبة فقط — لا رأس مال افتراضي ولا حساب أرباح نقدية.\n" + message
    elif agent.TRADE_MODE == "AUTO":
        message = "🧪 AUTO PAPER — فحص مستقل عند 5 و10 USDT؛ النتائج تقديرية.\n" + message
    cex_section, cex_pending = format_cex_sections(winning_cex, [], sent, now_ts)
    message += "\n\n" + cex_section
    pending.update(cex_pending)
    delivered=agent.telegram(message)
    if delivered:
        sent.update(pending); state["sent"]=sent; save_state(state)
    else: print("Telegram delivery not confirmed; alert cooldown state was not advanced.")
    print(f"tokens={len(tokens)} candidates={len(found)} checked={checked} failed={failed} paper_opportunities={len(rows)} fresh={len(fresh)} suspicious={len(suspicious)} suppressed={suppressed} dust={dust} telegram_delivered={delivered}")

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print(f"fatal scanner error: {type(exc).__name__}")
        try: agent.telegram("⚠️ تعذر إكمال دورة ماسح PAPER.\n"+f"نوع الخطأ: {type(exc).__name__}.\nراجع سجل GitHub Actions. لم يتم تنفيذ أي صفقة أو تحويل.")
        except Exception as notify_exc: print(f"Telegram failure notice could not be sent: {type(notify_exc).__name__}")
        raise
