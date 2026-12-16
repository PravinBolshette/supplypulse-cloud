"""Advance the synthetic factory only through the local calendar day."""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from supplypulse.db import get_engine
from supplypulse.streaming.events import next_day
from supplypulse.streaming.processing import process


def today():
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def tick(engine):
    with engine.connect() as conn:
        event = next_day(conn, 7)
    if event.snapshot >= today():
        return False
    result = process(engine, event, dict(topic="calendar", part=0, pos=event.snapshot.toordinal()))
    print(event.snapshot, result, flush=True)
    return result == "processed"


if __name__ == "__main__":
    engine = get_engine()
    if engine.url.database != "supplypulse_demo_streamlive":
        raise RuntimeError("Calendar must use its own database")
    while True:
        try:
            if tick(engine):
                continue
        except Exception:
            logging.exception("Calendar retry")
        time.sleep(30)
