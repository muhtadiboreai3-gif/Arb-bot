#!/usr/bin/env python3
"""Persistent VPS supervisor for the existing read-only scan pipeline.

Runs one complete scan at a time. The configured interval is a minimum delay
between completed scans, not a promise of a 15-second end-to-end scan.
"""
from __future__ import annotations

import fcntl
import os
import signal
import sys
import time
from pathlib import Path

import dashboard_export

RUNNING = True
LOCK_PATH = Path(os.getenv("ARB_LOCK_PATH", "/tmp/arb-bot-scan.lock"))
INTERVAL = max(5, min(3600, int(os.getenv("ARB_LOOP_INTERVAL_SECONDS", "15"))))


def stop(_signum, _frame):
    global RUNNING
    RUNNING = False


def main() -> int:
    global RUNNING
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("w") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another arb scanner process holds the lock; exiting.", flush=True)
            return 2

        print(f"Persistent read-only scanner started; minimum pause={INTERVAL}s", flush=True)
        while RUNNING:
            dashboard_export.NEW.clear()
            dashboard_export._scan_started = time.time()
            started = time.monotonic()
            ok, error = False, None
            try:
                dashboard_export.m.main()
                ok = True
            except Exception as exc:
                error = type(exc).__name__
                print(f"scan_failed: {error}", file=sys.stderr, flush=True)
            finally:
                try:
                    dashboard_export.export(ok, error)
                except Exception as exc:
                    print(f"dashboard_export_failed: {type(exc).__name__}", file=sys.stderr, flush=True)

            elapsed = time.monotonic() - started
            pause = max(0.0, INTERVAL - elapsed)
            print(f"scan_finished ok={ok} elapsed={elapsed:.1f}s next_pause={pause:.1f}s", flush=True)
            deadline = time.monotonic() + pause
            while RUNNING and time.monotonic() < deadline:
                time.sleep(min(1.0, deadline - time.monotonic()))
        print("Persistent scanner stopped cleanly.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
