"""Opt-in observation history for the continuous synthetic factory."""

from supplypulse.db import get_engine
from supplypulse.streaming.erp import active
from supplypulse.streaming.public import refresh

if __name__ == "__main__":
    if not active():
        raise SystemExit("Requires the continuous synthetic factory workspace")
    results = refresh(get_engine(), archive_only=True)
    for name, status, inserted in results:
        print(f"{name} | {status} | {inserted} new observations")
    raise SystemExit(int(any(status != "archived" for _, status, _ in results)))
