"""Continuous public-feed CEX/USDT spot screener. Read-only; no trading or transfers."""
import concurrent.futures, datetime as dt, logging, os, signal, sqlite3, threading, time
from pathlib import Path
import requests
try:
    import ccxt
except ImportError:
    ccxt=None
LOG=logging.getLogger("realtime_screener")
DEFAULT=("bingx","binance","bybit","okx","kucoin","lbank")
EXCHANGES=tuple(x.strip().lower() for x in os.getenv("SCREENER_EXCHANGES",",".join(DEFAULT)).split(",") if x.strip() and x.strip().lower() not in {"gate","gateio","gate.io"})
INTERVAL=max(5,int(os.getenv("SCAN_INTERVAL_SEC","10")))
MIN_SPREAD=max(0,float(os.getenv("MIN_SPREAD_PCT","0.8")))
MIN_VOL=max(0,float(os.getenv("MIN_CEX_QUOTE_VOL","0")))
SIZE=max(1,float(os.getenv("SCREENER_TRADE_SIZE_USDT","100")))
FEE=max(0,float(os.getenv("SCREENER_TAKER_FEE_PCT","0.1")))
COOLDOWN=max(30,int(os.getenv("SCREENER_COOLDOWN_SEC","1800")))
STOP=threading.Event()

def pos(v):
    try: n=float(v)
    except (TypeError,ValueError,OverflowError): return None
    return n if n>0 else None

def normalize(raw):
    out={}
    for sym,t in (raw or {}).items():
        if not isinstance(sym,str) or not sym.endswith("/USDT") or not isinstance(t,dict): continue
        bid,ask=pos(t.get("bid")),pos(t.get("ask"))
        if not bid or not ask or ask<bid: continue
        vol=pos(t.get("quoteVolume"))
        if MIN_VOL and vol is not None and vol<MIN_VOL: continue
        out[sym]={"bid":bid,"ask":ask,"volume":vol}
    return out

def candidates(data,min_spread=MIN_SPREAD):
    symbols=set().union(*(set(x) for x in data.values())) if data else set()
    out=[]
    for sym in symbols:
        venues=[(ex,q[sym]) for ex,q in data.items() if sym in q]
        for buy,bq in venues:
            for sell,sq in venues:
                if buy==sell: continue
                spread=(sq["bid"]-bq["ask"])/bq["ask"]*100
                if spread>=min_spread:
                    out.append({"symbol":sym,"buy_ex":buy,"sell_ex":sell,"gross_pct":spread})
    return sorted(out,key=lambda x:x["gross_pct"],reverse=True)

def buy_fill(asks,budget):
    remain,base,spent=budget,0.,0.
    for p,q in asks or []:
        p,q=pos(p),pos(q)
        if not p or not q: continue
        take=min(q,remain/p); cost=take*p
        base+=take; spent+=cost; remain-=cost
        if remain<=1e-8: break
    return (base,spent) if base and remain<=1e-6 else None

def sell_fill(bids,amount):
    remain,total=amount,0.
    for p,q in bids or []:
        p,q=pos(p),pos(q)
        if not p or not q: continue
        take=min(q,remain); total+=take*p; remain-=take
        if remain<=1e-9: break
    return total if remain<=1e-7 and total>0 else None

def executable(symbol,buy_ex,sell_ex,buy_book,sell_book,size=SIZE,buy_fee=FEE,sell_fee=FEE):
    filled=buy_fill(buy_book.get("asks"),size)
    if not filled: return None
    base,spent=filled; proceeds=sell_fill(sell_book.get("bids"),base)
    if proceeds is None: return None
    bf=spent*buy_fee/100; sf=proceeds*sell_fee/100
    net=proceeds-sf-spent-bf
    return {"symbol":symbol,"buy_ex":buy_ex,"sell_ex":sell_ex,"net_usdt":net,
            "net_pct":net/(spent+bf)*100,"gross_pct":(proceeds-spent)/spent*100}

class Lifecycle:
    def __init__(self,path=None):
        self.path=Path(path or os.getenv("SCREENER_DB_PATH","realtime_spreads.sqlite3"))
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.db() as c:
            c.execute("CREATE TABLE IF NOT EXISTS spread(k TEXT PRIMARY KEY,first REAL,last REAL,alert REAL,net REAL,active INTEGER)")
            c.execute("CREATE TABLE IF NOT EXISTS event(id INTEGER PRIMARY KEY,k TEXT,event TEXT,at REAL,net REAL)")
    def db(self):
        c=sqlite3.connect(self.path,timeout=20); c.execute("PRAGMA journal_mode=WAL"); return c
    def update(self,rows,now=None):
        now=time.time() if now is None else now
        current={f"{r['symbol']}|{r['buy_ex']}->{r['sell_ex']}":r for r in rows}
        alerts=[]; closed=[]
        with self.db() as c:
            old={r[0]:r[1:] for r in c.execute("SELECT k,first,alert,net,active FROM spread")}
            for k,r in current.items():
                p=old.get(k); first,alert,net,active=p if p else (now,0,0,0)
                changed=abs(r["net_pct"]-net)>=.5
                if not active or now-alert>=COOLDOWN or changed:
                    r["status"]="جديدة" if not active else "تغيرت"; r["age_min"]=(now-first)/60
                    alerts.append(r); alert,net=now,r["net_pct"]
                    c.execute("INSERT INTO event(k,event,at,net) VALUES(?,?,?,?)",(k,"new" if not active else "updated",now,net))
                c.execute("""INSERT INTO spread VALUES(?,?,?,?,?,1) ON CONFLICT(k) DO UPDATE SET
                    last=excluded.last,alert=excluded.alert,net=excluded.net,active=1""",(k,first,now,alert,net))
            for k,p in old.items():
                if k not in current and p[3]:
                    closed.append(k); c.execute("UPDATE spread SET active=0 WHERE k=?",(k,))
                    c.execute("INSERT INTO event(k,event,at,net) VALUES(?,?,?,?)",(k,"closed",now,p[2]))
        return alerts,closed

def notify(rows):
    stamp=dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S UTC")
    lines=[f"⚡ ماسح CEX-CEX الفوري (Spot/PAPER) — {stamp}",
           f"قراءة فقط | حجم الاختبار {SIZE:.2f} USDT | صافي بعد رسوم المنصتين وعمق الدفتر",
           "لا يشمل رسوم التحويل/الشبكة أو مخاطر زمن النقل؛ ليس ربحًا مضمونًا."]
    for r in rows[:15]:
        lines.append(f"{r['status']} | {r['symbol']} | شراء {r['buy_ex']} ← بيع {r['sell_ex']} | صافي {r['net_pct']:+.3f}% ({r['net_usdt']:+.4f} USDT) | العمر {r['age_min']:.1f}د")
    message="\n".join(lines)
    token=os.getenv("TELEGRAM_TOKEN","").strip(); chat=os.getenv("TELEGRAM_CHAT_ID","").strip()
    if not token or not chat: LOG.info("%s",message); return
    response=requests.post(f"https://api.telegram.org/bot{token}/sendMessage",json={"chat_id":chat,"text":message[:3900],"disable_web_page_preview":True},timeout=15)
    response.raise_for_status()

def fetch(name):
    if ccxt is None: raise RuntimeError("ccxt missing")
    if name in {"gate","gateio","gate.io"}: raise ValueError("Gate excluded")
    cls=getattr(ccxt,name,None)
    if cls is None: raise ValueError("unsupported exchange")
    ex=cls({"enableRateLimit":True,"timeout":15000})
    markets=ex.load_markets(); rows=normalize(ex.fetch_tickers())
    rows={s:q for s,q in rows.items() if s in markets and markets[s].get("spot") is True and markets[s].get("active") is not False}
    return name,ex,rows

def scan_once(exchange_names=EXCHANGES):
    clients={}; data={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,min(8,len(exchange_names)))) as pool:
        for f in concurrent.futures.as_completed([pool.submit(fetch,n) for n in exchange_names]):
            try: n,e,q=f.result(); clients[n]=e; data[n]=q
            except Exception as exc: LOG.warning("exchange fetch failed: %s",type(exc).__name__)
    found=[]
    for cand in candidates(data):
        b,s=clients.get(cand["buy_ex"]),clients.get(cand["sell_ex"])
        if b is None or s is None: continue
        try:
            bb=b.fetch_order_book(cand["symbol"],limit=20); sb=s.fetch_order_book(cand["symbol"],limit=20)
            bf=pos(b.market(cand["symbol"]).get("taker")); sf=pos(s.market(cand["symbol"]).get("taker"))
            r=executable(cand["symbol"],cand["buy_ex"],cand["sell_ex"],bb,sb,
                         buy_fee=bf*100 if bf is not None else FEE,
                         sell_fee=sf*100 if sf is not None else FEE)
            if r and r["net_pct"]>=MIN_SPREAD: found.append(r)
        except Exception as exc: LOG.debug("orderbook skipped: %s",type(exc).__name__)
    return sorted(found,key=lambda x:x["net_pct"],reverse=True)

def run():
    store=Lifecycle()
    LOG.info("continuous Spot scanner started; exchanges=%s interval=%ss",EXCHANGES,INTERVAL)
    while not STOP.is_set():
        start=time.monotonic()
        try:
            rows=scan_once(); alerts,closed=store.update(rows)
            if alerts: notify(alerts)
            LOG.info("opportunities=%d alerts=%d closed=%d",len(rows),len(alerts),len(closed))
        except Exception: LOG.exception("scan cycle failed")
        STOP.wait(max(1,INTERVAL-(time.monotonic()-start)))

def stop(_sig,_frame): STOP.set()
if __name__=="__main__":
    logging.basicConfig(level=os.getenv("LOG_LEVEL","INFO"))
    signal.signal(signal.SIGINT,stop); signal.signal(signal.SIGTERM,stop); run()
