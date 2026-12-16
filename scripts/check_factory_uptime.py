"""Validate an uninterrupted probe log before reconciling a completed synthetic run."""

import argparse
import json
from datetime import date, datetime
from pathlib import Path


def validate(samples, hours, events):
    if len(samples) < 2:
        raise ValueError("Insufficient probes")
    start = samples[0]
    end = samples[-1]
    stamps = [datetime.fromisoformat(r["checked_at"]) for r in samples]
    elapsed = (stamps[-1] - stamps[0]).total_seconds()
    gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
    if min(elapsed, end["elapsed_seconds"]) < hours * 3600 - 2 or max(gaps) > 90 or min(gaps) < 0:
        raise ValueError("Incomplete duration or gap in the minute probes")
    for row in samples:
        if (row.get("error") or row["up"] != 2 or row["api"] != 200 or row["dashboard"] != 200
                or row["generation"] != start["generation"] or row["failed"]):
            raise ValueError(f"Service failure or generation change at {row['checked_at']}")
    if end["running"] or end["sent"] != events or end["lag"] != 0:
        raise ValueError("Factory has not completed the requested events")
    if any(a["sent"] > b["sent"] or a["sales"] > b["sales"] or a["operating_day"] > b["operating_day"]
           for a, b in zip(samples, samples[1:])):
        raise ValueError("Factory counters moved backwards")
    return dict(probes=len(samples), hours=round(elapsed/3600, 3), longest_gap=max(gaps), events=events)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("first", type=date.fromisoformat)
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--events", type=int, default=145)
    args = parser.parse_args()
    readings = [json.loads(line) for line in args.log.read_text(encoding="utf-8-sig").splitlines()]
    print(json.dumps(validate(readings, args.hours, args.events)))
    if (date.fromisoformat(readings[-1]["operating_day"]) - args.first).days + 1 != args.events:
        raise SystemExit("Unexpected number of operating days")
    from check_continuous_history import verify

    verify(args.first)
