"""Delayed paper observations for confirmed read-only arbitrage signals.

Tracks whether an alert remains observable at +15s, +1m and +5m on subsequent
scanner cycles. It does not simulate fills or claim realized PnL: a surviving
net edge is still a quote snapshot, not execution.
"""
from __future__ import annotations
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable


def _db(path: str | Path):
    db = sqlite3.connect(str(path), timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=15000")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS paper_signals(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      signal_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, symbol TEXT NOT NULL,
      route TEXT NOT NULL, first_seen REAL NOT NULL, last_seen REAL NOT NULL,
      initial_net_pct REAL NOT NULL, last_net_pct REAL NOT NULL,
      seen_15s INTEGER, net_1m REAL, net_5m REAL, status TEXT NOT NULL DEFAULT 'pending'
    );
    CREATE INDEX IF NOT EXISTS idx_paper_signals_status ON paper_signals(status,first_seen);
    """)
    return db


def observe_scan(path: str | Path, opportunities: Iterable[dict[str, Any]],
                 now: float | None = None) -> dict[str, int]:
    stamp = time.time() if now is None else float(now)
    current: dict[str, dict[str, Any]] = {}
    for item in opportunities:
        try:
            kind = str(item["kind"])
            symbol = str(item["symbol"])
            route = str(item["route"])
            net = float(item["net_pct"])
            key = "|".join((kind, symbol, route))
            current[key] = {"kind": kind, "symbol": symbol, "route": route, "net": net}
        except (KeyError, TypeError, ValueError):
            continue

    counts = {"new": 0, "seen": 0, "vanished_15s": 0, "rechecked_1m": 0, "rechecked_5m": 0}
    with _db(path) as db:
        rows = db.execute(
            "SELECT id,kind,symbol,route,first_seen,seen_15s,net_1m,net_5m FROM paper_signals WHERE status='pending'"
        ).fetchall()
        pending = {"|".join((str(r[1]),str(r[2]),str(r[3]))): r for r in rows}
        for key, item in current.items():
            row = pending.get(key)
            if row is None:
                db.execute(
                    "INSERT OR IGNORE INTO paper_signals(signal_key,kind,symbol,route,first_seen,last_seen,initial_net_pct,last_net_pct) VALUES(?,?,?,?,?,?,?,?)",
                    (f"{key}|{stamp:.6f}",item["kind"],item["symbol"],item["route"],stamp,stamp,item["net"],item["net"])
                )
                counts["new"] += 1
                continue
            signal_id, _, _, _, first, seen15, net1, net5 = row
            age = max(0.0, stamp - first)
            if age >= 15 and seen15 is None:
                db.execute("UPDATE paper_signals SET seen_15s=1 WHERE id=?", (signal_id,))
            if age >= 60 and net1 is None:
                db.execute("UPDATE paper_signals SET net_1m=? WHERE id=?", (item["net"],signal_id))
                counts["rechecked_1m"] += 1
            if age >= 300 and net5 is None:
                db.execute("UPDATE paper_signals SET net_5m=?,status='complete' WHERE id=?", (item["net"],signal_id))
                counts["rechecked_5m"] += 1
            db.execute("UPDATE paper_signals SET last_seen=?,last_net_pct=? WHERE id=?",
                       (stamp,item["net"],signal_id))
            counts["seen"] += 1

        for key, row in pending.items():
            if key in current:
                continue
            signal_id, _, _, _, first, seen15, _, _ = row
            age = stamp - first
            if age >= 300 and seen15 is not None:
                db.execute("UPDATE paper_signals SET status='vanished_after_15s' WHERE id=?",
                           (signal_id,))
            elif age >= 15 and seen15 is None:
                db.execute("UPDATE paper_signals SET seen_15s=0,status='vanished' WHERE id=?",
                           (signal_id,))
                counts["vanished_15s"] += 1
    return counts


def pending_symbols(path: str | Path) -> set[str]:
    """Symbols needing follow-up scans; bypass alert cooldown without re-alerting."""
    with _db(path) as db:
        rows = db.execute("SELECT DISTINCT symbol FROM paper_signals WHERE status='pending'").fetchall()
    return {str(row[0]) for row in rows if row and row[0]}


def summary(path: str | Path) -> dict[str, Any]:
    with _db(path) as db:
        totals = db.execute(
            "SELECT COUNT(*),SUM(CASE WHEN seen_15s=0 THEN 1 ELSE 0 END),"
            "AVG(CASE WHEN net_1m IS NOT NULL THEN net_1m-initial_net_pct END),"
            "AVG(CASE WHEN net_5m IS NOT NULL THEN net_5m-initial_net_pct END) FROM paper_signals"
        ).fetchone()
        groups = db.execute(
            "SELECT kind,COUNT(*),AVG(initial_net_pct),"
            "AVG(CASE WHEN net_1m IS NOT NULL THEN net_1m-initial_net_pct END),"
            "AVG(CASE WHEN net_5m IS NOT NULL THEN net_5m-initial_net_pct END),"
            "SUM(CASE WHEN seen_15s=0 THEN 1 ELSE 0 END) "
            "FROM paper_signals GROUP BY kind ORDER BY kind"
        ).fetchall()
    total, vanished, delta1, delta5 = totals or (0,0,None,None)
    return {"count": total or 0, "vanished_15s": vanished or 0,
            "vanished_pct": (100.0*vanished/total) if total else None,
            "avg_net_change_1m": delta1, "avg_net_change_5m": delta5,
            "by_strategy": [{"kind":r[0],"count":r[1],"avg_initial_net_pct":r[2],
                             "avg_change_1m":r[3],"avg_change_5m":r[4],
                             "vanished_15s":r[5] or 0} for r in groups]}


def summary_text(path: str | Path) -> str:
    report = summary(path)
    vanished = "غير متاح" if report["vanished_pct"] is None else f"{report['vanished_pct']:.1f}%"
    d1 = "غير متاح" if report["avg_net_change_1m"] is None else f"{report['avg_net_change_1m']:+.3f}%"
    d5 = "غير متاح" if report["avg_net_change_5m"] is None else f"{report['avg_net_change_5m']:+.3f}%"
    lines = ["🧪 متابعة Paper Trading بعد التنبيه",
             f"الإشارات: {report['count']} | اختفت بعد 15 ثانية: {report['vanished_15s']} ({vanished})",
             f"متوسط تغير صافي الفارق بعد دقيقة: {d1} | بعد 5 دقائق: {d5}"]
    for row in report["by_strategy"]:
        lines.append(f"{row['kind']}: {row['count']} إشارة | اختفت خلال 15ث: {row['vanished_15s']}")
    lines.append("ملاحظة: إعادة رصد السعر ليست محاكاة تعبئة؛ لا تتضمن انزلاق تنفيذ أو رسوم فعلية ولا تمثل أرباحاً محققة.")
    return "\n".join(lines)
