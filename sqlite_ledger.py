"""SQLite scan ledger and Telegram read-only command helpers."""
from __future__ import annotations
import sqlite3
import time
from pathlib import Path
from typing import Any


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS scans (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
      symbols INTEGER NOT NULL DEFAULT 0, candidates INTEGER NOT NULL DEFAULT 0,
      confirmed INTEGER NOT NULL DEFAULT 0, alerts_sent INTEGER NOT NULL DEFAULT 0,
      diagnostic_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS opportunities (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
      kind TEXT NOT NULL, symbol TEXT NOT NULL, route TEXT NOT NULL,
      net_pct REAL, confidence TEXT NOT NULL, payload_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE TABLE IF NOT EXISTS paper_trades (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
      kind TEXT NOT NULL, symbol TEXT NOT NULL, route TEXT NOT NULL,
      notional_usd REAL NOT NULL, net_pct REAL NOT NULL, pnl_usd REAL NOT NULL,
      status TEXT NOT NULL DEFAULT 'snapshot_simulation',
      payload_json TEXT NOT NULL DEFAULT '{}'
    );
    CREATE INDEX IF NOT EXISTS idx_paper_trades_ts ON paper_trades(ts DESC);
    CREATE INDEX IF NOT EXISTS idx_opportunities_ts ON opportunities(ts DESC);
    """)
    return db


def record_scan(path: str | Path, diag: dict[str, Any]) -> None:
    import json
    with connect(path) as db:
        db.execute(
            "INSERT INTO scans(ts,symbols,candidates,confirmed,alerts_sent,diagnostic_json) VALUES(?,?,?,?,?,?)",
            (time.time(), int(diag.get("symbols", 0) or 0),
             int(diag.get("candidates", 0) or 0),
             int(diag.get("quote_confirmed", 0) or 0) + int(diag.get("cex_cex_confirmed", 0) or 0),
             int(diag.get("alerts_sent", 0) or 0),
             json.dumps(diag, ensure_ascii=False, default=str)),
        )


def record_opportunity(path: str | Path, kind: str, symbol: str, route: str,
                       net_pct: float | None, confidence: str,
                       payload: dict[str, Any] | None = None) -> None:
    import json
    with connect(path) as db:
        db.execute(
            "INSERT INTO opportunities(ts,kind,symbol,route,net_pct,confidence,payload_json) VALUES(?,?,?,?,?,?,?)",
            (time.time(), str(kind), str(symbol), str(route),
             None if net_pct is None else float(net_pct), str(confidence),
             json.dumps(payload or {}, ensure_ascii=False, default=str)),
        )


def status_text(path: str | Path) -> str:
    with connect(path) as db:
        row = db.execute(
            "SELECT COUNT(*), COALESCE(MAX(ts),0), COALESCE(SUM(confirmed),0), COALESCE(SUM(alerts_sent),0) FROM scans"
        ).fetchone()
        last = db.execute(
            "SELECT symbols,candidates,confirmed,alerts_sent FROM scans ORDER BY ts DESC LIMIT 1"
        ).fetchone()
    if not row or row[0] == 0:
        return "📊 لا توجد عمليات فحص مسجلة في قاعدة البيانات بعد."
    stamp = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(row[1]))
    latest = last or (0, 0, 0, 0)
    return (
        "📊 حالة ماسح Spot\n"
        f"عدد الفحوصات المسجلة: {row[0]}\nآخر فحص: {stamp}\n"
        f"آخر فحص: رموز {latest[0]} | مرشحات {latest[1]} | مؤكدة {latest[2]} | تنبيهات {latest[3]}\n"
        f"الإجمالي المؤكد: {row[2]} | إجمالي التنبيهات: {row[3]}\n"
        "قراءة فقط؛ لا توجد صفقات تلقائية."
    )


def history_text(path: str | Path, limit: int = 8) -> str:
    with connect(path) as db:
        rows = db.execute(
            "SELECT ts,kind,symbol,route,net_pct,confidence FROM opportunities ORDER BY ts DESC LIMIT ?",
            (max(1, min(20, int(limit))),),
        ).fetchall()
    if not rows:
        return "📚 لا يوجد سجل فرص بعد."
    lines = ["📚 آخر الفرص المسجلة:"]
    for ts, kind, symbol, route, net, confidence in rows:
        stamp = time.strftime("%m-%d %H:%M UTC", time.gmtime(ts))
        estimate = "غير محسوب" if net is None else f"{net:+.3f}%"
        lines.append(f"{stamp} | {kind} | {symbol} | {estimate} | {confidence}\n{route}")
    return "\n".join(lines)


def record_paper_trade(path: str | Path, kind: str, symbol: str, route: str,
                       notional_usd: float, net_pct: float,
                       payload: dict[str, Any] | None = None) -> None:
    """Record a one-shot simulated round-trip snapshot; never sends an order."""
    import json
    notional = max(0.0, float(notional_usd))
    net = float(net_pct)
    pnl = notional * net / 100.0
    with connect(path) as db:
        db.execute(
            "INSERT INTO paper_trades(ts,kind,symbol,route,notional_usd,net_pct,pnl_usd,status,payload_json) VALUES(?,?,?,?,?,?,?,?,?)",
            (time.time(), str(kind), str(symbol), str(route), notional, net, pnl,
             "snapshot_simulation", json.dumps(payload or {}, ensure_ascii=False, default=str)),
        )


def paper_summary_text(path: str | Path) -> str:
    with connect(path) as db:
        row = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(notional_usd),0), COALESCE(SUM(pnl_usd),0), COALESCE(AVG(net_pct),0) FROM paper_trades"
        ).fetchone()
        recent = db.execute(
            "SELECT ts,kind,symbol,net_pct,pnl_usd FROM paper_trades ORDER BY ts DESC LIMIT 5"
        ).fetchall()
    count, volume, pnl, avg_net = row or (0, 0, 0, 0)
    lines = [
        "🧪 تقرير Paper Trading (محاكاة لقطة سعرية)",
        f"عدد المحاكاة: {count} | إجمالي الحجم الافتراضي: {volume:.2f} USDT",
        f"صافي الربح/الخسارة الافتراضي: {pnl:+.4f} USDT | متوسط الصافي: {avg_net:+.3f}%",
        "هذه نتائج حسابية على عروض مؤكدة لحظة الفحص، وليست صفقات منفذة أو أرباحاً محققة.",
    ]
    for ts, kind, symbol, net, value in recent:
        stamp = time.strftime("%m-%d %H:%M UTC", time.gmtime(ts))
        lines.append(f"{stamp} | {kind} | {symbol} | {net:+.3f}% | {value:+.4f} USDT")
    return "\n".join(lines)


def poll_commands(token: str, chat_id: str, state: dict[str, Any],
                  db_path: str | Path, http_get, send_message) -> int:
    """Poll only the configured chat; persist offset to avoid replaying commands."""
    if not token or not chat_id:
        return 0
    offset = int(state.get("telegram_update_offset", 0) or 0)
    response = http_get(
        f"https://api.telegram.org/bot{token}/getUpdates",
        params={"offset": offset, "timeout": 0, "allowed_updates": '["message"]'},
        timeout=15,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or body.get("ok") is not True:
        return 0
    handled = 0
    for update in body.get("result", []):
        update_id = int(update.get("update_id", 0))
        state["telegram_update_offset"] = max(offset, update_id + 1)
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        if str(chat.get("id", "")) != str(chat_id):
            continue
        command = str(message.get("text") or "").strip().split()[0].split("@")[0].lower()
        if command == "/status":
            send_message(status_text(db_path))
            handled += 1
        elif command == "/history":
            send_message(history_text(db_path))
            handled += 1
        elif command == "/paper":
            from paper_observer import summary_text as delayed_paper_summary_text
            send_message(delayed_paper_summary_text(db_path))
            handled += 1
    return handled
