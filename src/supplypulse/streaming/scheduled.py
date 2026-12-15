"""Airflow tasks for the dedicated wall-clock factory only."""

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.streaming.business import day, setup
from supplypulse.streaming.calendar_day import tick, today
from supplypulse.streaming.erp import active
from supplypulse.streaming.workspaces import LIVE

FEEDS = {
    "weather": ["Weather"],
    "maritime": ["PortWatch ports", "PortWatch chokepoints"],
    "news": ["News"],
    "economic": ["World Bank LPI", "NY Fed GSCPI", "Commodity prices"],
}


def backup():
    path = Path("/opt/airflow/archives") / f"factory-{today()}.dump"
    temp = path.with_suffix(".partial")
    env = dict(os.environ, PGPASSWORD=os.environ["POSTGRES_PASSWORD"])
    subprocess.run(
        ["pg_dump", "-Fc", "-h", env["POSTGRES_HOST"], "-U", env["POSTGRES_USER"], "-f", str(temp), LIVE], env=env, check=True
    )
    subprocess.run(["pg_restore", "--list", str(temp)], stdout=subprocess.DEVNULL, check=True)
    temp.replace(path)
    for old in sorted(path.parent.glob("factory-????-??-??.dump"))[:-7]:
        old.unlink()
    return f"Verified archive directory · {path.name}"


def perform(engine, job):
    if job == "backup":
        return backup()
    if job == "calendar":
        count = 0
        while tick(engine):
            count += 1
        with engine.connect() as c:
            if day(c) != today():
                raise RuntimeError("Check calendar progress")
        return f"{today()} · advanced {count} day(s)"
    if job in FEEDS:
        from supplypulse.streaming.public import apply_ready, refresh

        results = refresh(engine, force=True, names=FEEDS[job])
        apply_ready(engine)
        if any(s not in {"ready", "stale"} for _, s, _ in results):
            raise ValueError("Check public source status: " + str(results))
        return " · ".join(f"{name} {status} ({count})" for name, status, count in results)
    if job in {"daily", "training"}:
        from supplypulse.streaming.briefing import refresh_briefing
        from supplypulse.streaming.continuous import monitor

        monitor(engine, train=job == "training", force=True)
        refresh_briefing(engine)
        with engine.connect() as c:
            row = c.execute(
                text("""SELECT report,candidate IS NOT NULL trained FROM serving.live_training
                         WHERE as_of_date=:d"""),
                dict(d=day(c)),
            ).first()
            return (
                f"{row.report['matured_rows']} completed observations · {len(row.report.get('drift_flags', []))} monitoring notes · "
                + ("Candidate available" if row.trained else "No new candidate")
                if row
                else "Waiting for complete outcomes"
            )
    if job in {"quality", "review"}:
        with engine.connect() as c:
            result = (
                c.execute(
                    text("""SELECT count(*) points,
             count(*) FILTER(WHERE i.on_hand<0 OR i.on_order<0 OR s.score IS NULL OR s.score NOT BETWEEN 0 AND 100
             OR d.demand_qty IS NULL OR d.demand_qty<0) invalid,
             (SELECT count(*) FROM serving.forecasts WHERE generated_on=:date) forecasts,
             (SELECT count(*) FROM serving.business_events WHERE state='failed') failed_events
             FROM dwh.fact_inventory_daily i LEFT JOIN serving.risk_scores_stockpoint s
             ON i.component_id=s.component_id AND i.warehouse_id=s.warehouse_id AND s.as_of_date=i.date
             LEFT JOIN dwh.fact_demand_daily d ON d.date=i.date AND d.component_id=i.component_id AND d.warehouse_id=i.warehouse_id
             WHERE i.date=:date"""),
                    dict(date=day(c)),
                )
                .mappings()
                .one()
            )
            if result.invalid or not result.points or not result.forecasts or result.failed_events:
                raise ValueError(str(dict(result)))
            if job == "review":
                return (
                    str(dict(result))
                    + " · last 30 days "
                    + str(
                        c.execute(
                            text("""SELECT count(*) events,
                   count(*) FILTER (WHERE state='applied') applied FROM serving.business_events
                   WHERE created>now()-interval '30 days'""")
                        ).one()
                    )
                )
            return f"{result.points} stockpoints checked · {result.invalid} invalid · {result.forecasts} forecast rows"
    raise ValueError("Unknown job")


def run(job):
    engine = get_engine()
    if not active() or engine.url.database != LIVE or os.getenv("OPERATING_MODE") != "real":
        raise RuntimeError("Requires real-time synthetic workspace")
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(7823490)"))
        setup(c)
        c.execute(
            text("""INSERT INTO serving.schedule_runs(job,started,result) VALUES(:j,now(),'Running')
        ON CONFLICT(job) DO UPDATE SET started=now(),finished=NULL,result='Running'"""),
            dict(j=job),
        )
    result = "Interrupted"
    try:
        result = perform(engine, job)
        print(result)
    except Exception as exc:
        result = "Failed · " + (str(exc)[:250] if type(exc) is ValueError else type(exc).__name__)
        raise
    finally:
        with engine.begin() as c:
            c.execute(text("UPDATE serving.schedule_runs SET finished=now(),result=:r WHERE job=:j"), dict(j=job, r=result))


if __name__ == "__main__":
    run(sys.argv[1])
