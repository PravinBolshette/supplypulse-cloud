"""Unified cloud entrypoint: runs FastAPI locally and serves Dash via Gunicorn on $PORT."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _seed_demo_if_empty() -> None:
    if os.getenv("ENVIRONMENT", "demo").lower() != "demo":
        return
    if os.getenv("ALLOW_CLOUD_DEMO_SEED", "false").lower() != "true":
        return

    from scripts.expand_synthetic_portfolio import expand
    from scripts.restore_jury_demo import SNAPSHOT, TABLES, fill_planning_details
    from supplypulse.data_gen.industry_case import reproduce
    from supplypulse.db import get_engine

    eng = get_engine()
    with eng.connect() as conn:
        inv_count = conn.execute(text("SELECT count(*) FROM dwh.fact_inventory_daily")).scalar_one()
        if inv_count > 0:
            print(f"[cloud] Database already populated ({inv_count} inventory rows); skipping demo seed.")
            return

    print("[cloud] Database is empty; loading packaged 61-supplier demo snapshot...")
    with gzip.open(SNAPSHOT, "rt", encoding="utf-8") as stream:
        snapshot = json.load(stream)

    with eng.begin() as conn, conn.connection.cursor() as cur:
        for table in TABLES:
            rows = snapshot["tables"][table]
            if not rows:
                continue
            schema, name = table.split(".")
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position",
                (schema, name),
            )
            columns = [k for (k,) in cur.fetchall() if k in rows[0]]
            names = ", ".join('"' + k.replace('"', '""') + '"' for k in columns)
            cur.execute(
                f"INSERT INTO {table} ({names}) SELECT {names} "
                f"FROM json_populate_recordset(NULL::{table}, %s::json) ON CONFLICT DO NOTHING",
                (json.dumps(rows),),
            )
        for table, key in (("serving.alerts", "alert_id"), ("serving.alert_evidence", "evidence_id")):
            cur.execute(f"SELECT setval(pg_get_serial_sequence(%s,%s), coalesce(max({key}), 1)) FROM {table}", (table, key))
        row_count = sum(map(len, snapshot["tables"].values()))
        fill_planning_details(conn, snapshot)
        cur.execute(
            """INSERT INTO dwh.erp_ingestion_registry
               (file_name,file_checksum,entity_type,source_system,batch_id,row_count,valid_count,rejected_count,status)
               VALUES (%s,%s,'demo_snapshot','synthetic_demo_restore',%s,%s,%s,0,'SUCCESS')
               ON CONFLICT (file_checksum) DO NOTHING""",
            (SNAPSHOT.name, hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest(), snapshot["as_of"], row_count, row_count),
        )

    with eng.begin() as conn:
        reproduce(conn)
    with eng.begin() as conn:
        summary = expand(conn)
    print(f"[cloud] Demo seed complete: {summary}")


def main() -> None:
    os.environ.setdefault("API_BASE_URL", "http://127.0.0.1:8000")
    port = os.getenv("PORT", "8050")

    _seed_demo_if_empty()

    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "supplypulse.api.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=str(ROOT),
    )

    for _ in range(30):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=2) as resp:
                if resp.status == 200:
                    break
        except Exception:
            if api_proc.poll() is not None:
                raise SystemExit("FastAPI exited unexpectedly during startup.")
            time.sleep(1)

    os.execvp(
        sys.executable,
        [
            sys.executable,
            "-m",
            "gunicorn",
            "--bind",
            f"0.0.0.0:{port}",
            "--workers",
            "1",
            "--threads",
            "4",
            "--timeout",
            "120",
            "supplypulse.dashboard.app:server",
        ],
    )


if __name__ == "__main__":
    main()
