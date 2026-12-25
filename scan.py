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

def load_state():
    try:
        data=json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(data,dict):
            data.setdefault("sent",{}); data.setdefault("cursor",0)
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
            if time.time()-float(old.get("time",0))<21600 and old.get("tokens"): return old["tokens"]
        except (OSError,ValueError,TypeError): pass
    coin_rows=get(CG+"/coins/list",include_platform="true")
    coins={row["id"]:row.get("platforms") or {} for row in coin_rows if isinstance(row,dict) and row.get("id")}
    tokens={}
    for cex in agent.CEXES:
        for page in range(1,60):
            payload=get(f"{CG}/exchanges/{cex}/tickers",page=page)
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
    temp.write_text(json.dumps({"time":time.time(),"tokens":result}),encoding="utf-8"); temp.replace(CACHE)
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

def should_notify(key,net_usd,sent,now_ts):
    prev=sent.get(key)
    if not isinstance(prev,dict): return True
    try: elapsed=now_ts-float(prev.get("ts",0)); prev_net=float(prev.get("net",0))
    except (TypeError,ValueError): return True
    if elapsed>=ALERT_COOLDOWN_SEC or prev_net<=0: return True
    return abs(net_usd-prev_net)/prev_net>=ALERT_CHANGE_PCT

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
            exchange.load_markets(); exchanges[name]=exchange; prices[name]=exchange.fetch_tickers()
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
            results=agent.evaluate(book,agent.CEXES[cex],chain,address,decimals_cache[key]); checked+=1
            for side,net in results:
                if net>agent.MIN_NET_USD:
                    timestamp=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                    rows.append([timestamp,cex,chain,symbol,side,round(net,4),address.lower()])
        except Exception as exc:
            failed+=1; issues.append(f"{cex}/{symbol}/{chain}: {type(exc).__name__}")
            print(f"candidate failed {cex}/{symbol}/{chain}: {type(exc).__name__}")
        time.sleep(0.2)
    state["cursor"]=(cursor+processed)%len(found) if found else 0
    # Persist progress, but do not mark alert cooldowns before Telegram confirms delivery.
    save_state(state); _append_rows(rows)
    fresh=[]; suspicious=[]; pending={}; suppressed=dust=0
    for row in sorted(rows,key=lambda r:-r[5]):
        _,cex,chain,symbol,side,net_usd,address=row
        if net_usd<MIN_REPORT_NET_USD: dust+=1; continue
        alert_key=f"{cex}|{chain}|{address}|{side}"
        if not should_notify(alert_key,net_usd,sent,now_ts): suppressed+=1; continue
        if alert_key in pending: continue
        pending[alert_key]={"ts":now_ts,"net":net_usd,"symbol":symbol}
        (suspicious if net_usd>MAX_PLAUSIBLE_NET_USD else fresh).append(row)
    message=_make_report(tokens,found,checked,failed,rows,issues,fresh,suspicious,suppressed,dust)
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
