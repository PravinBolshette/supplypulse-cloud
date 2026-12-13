"""Record one minute probes during a bounded continuous test. Never start or pause a workspace."""

import argparse
import json
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.streaming.erp import active


def snapshot(engine, api, ui):
    with engine.connect() as c:
        row = dict(
            c.execute(
                text("""
          SELECT running, generation, sent,
            (SELECT max(date) FROM dwh.fact_inventory_daily) AS operating_day,
            (SELECT count(*) FROM serving.processed_events WHERE processing_status='failed') AS failed,
            (SELECT count(*) FROM serving.stream_workers WHERE connected AND heartbeat>now()-interval '30 seconds') AS up,
            (SELECT lag FROM serving.stream_workers WHERE role='consumer') AS lag,
            (SELECT count(*) FROM serving.live_imports WHERE kind='sale' AND status='imported') AS sales
          FROM serving.stream_control
        """)
            )
            .mappings()
            .one()
        )
    for name, url in (("api", api + "/openapi.json"), ("dashboard", ui + "/login")):
        row[name] = requests.get(url, timeout=10, allow_redirects=False).status_code
    return row


def observe(hours, ui):
    if not active() or urlsplit(ui).hostname not in ("localhost", "127.0.0.1", "soak-ui", "dashboard"):
        raise SystemExit("Use a dedicated synthetic continuous workspace and local dashboard")
    engine = get_engine()
    start = time.monotonic()
    previous = start
    while True:
        tick = time.monotonic()
        try:
            row = snapshot(engine, "http://127.0.0.1:8000", ui)
        except Exception as exc:
            row = {"error": type(exc).__name__}
        row.update(
            checked_at=datetime.now(timezone.utc), gap_seconds=round(tick - previous, 1), elapsed_seconds=round(tick - start, 1)
        )
        print(json.dumps(row, default=str), flush=True)
        if tick - start >= hours * 3600:
            break
        previous = tick
        time.sleep(max(0, 60 - (time.monotonic() - tick)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, choices=range(1, 73), default=24)
    parser.add_argument("--ui", default="http://dashboard:8050")
    args = parser.parse_args()
    observe(args.hours, args.ui)
