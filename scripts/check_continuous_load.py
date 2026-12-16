"""Bounded concurrent HTTP checks against a private continuous simulation."""

import argparse
import json
import math
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import requests

from supplypulse.users_db import DEMO_EMPLOYEE_ACCOUNTS


def run(base, clients, rounds):
    base = base + "/v1/"
    paths = [
        "continuous/status",
        "overview",
        "summary/latest",
        "overview/stockpoints",
        "shipments/in-transit?limit=20",
        "suppliers?limit=50",
        "alerts?limit=5",
        "orders/analytics",
        "scorecard",
        "continuous/health",
    ]
    tokens = {}
    for name, _, _, _, role, password in DEMO_EMPLOYEE_ACCOUNTS:
        if role not in ("planner", "admin", "manager", "viewer"):
            continue
        r = requests.post(base + "auth/login", json=dict(username=name, password=password), timeout=30, allow_redirects=False)
        r.raise_for_status()
        tokens[role] = r.json()["access_token"]
    if len(tokens) != 4:
        raise RuntimeError("Expected four demo roles")

    def worker(index):
        role = list(tokens)[index % len(tokens)]
        timings = []
        with requests.Session() as session:
            session.headers["Authorization"] = "Bearer " + tokens[role]
            for step in range(rounds):
                path = paths[(index + step) % len(paths)]
                tick = time.perf_counter()
                result = "ok"
                try:
                    r = session.get(base + path, timeout=45, allow_redirects=False)
                    if r.status_code != 200:
                        result = str(r.status_code)
                    else:
                        obj = r.json()
                        if path == "overview" and (
                            obj["stockpoints_total"] != obj["stockpoints_scored"]
                            or obj["suppliers_scored"] != obj["suppliers_total"]
                        ):
                            result = "partial coverage"
                        if path == "summary/latest" and not obj.get("summary_text"):
                            result = "missing summary"
                except (requests.RequestException, ValueError, KeyError) as error:
                    result = type(error).__name__
                timings.append((path, role, result, time.perf_counter() - tick))
        return timings

    start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=clients) as pool:
        values = [v for batch in pool.map(worker, range(clients)) for v in batch]
    seconds = time.perf_counter() - start
    elapsed = sorted(v[-1] for v in values)
    failures = Counter(f"{path} {role} {status}" for path, role, status, _ in values if status != "ok")
    print(
        json.dumps(
            dict(
                clients=clients,
                requests=len(values),
                duration=round(seconds, 2),
                per_second=round(len(values) / seconds, 2),
                median=round(statistics.median(elapsed), 3),
                p95=round(elapsed[math.ceil(0.95 * len(values)) - 1], 3),
                worst=round(elapsed[-1], 3),
                failures=failures,
            )
        )
    )
    return bool(failures)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--target",
        choices=["http://127.0.0.1:8000", "http://factory-api:8000", "http://api:8000", "http://scale-api:8000"],
        default="http://127.0.0.1:8000",
    )
    parser.add_argument("--clients", type=int, choices=range(1, 65), default=16)
    parser.add_argument("--rounds", type=int, choices=range(1, 101), default=20)
    args = parser.parse_args()
    raise SystemExit(run(args.target, args.clients, args.rounds))
