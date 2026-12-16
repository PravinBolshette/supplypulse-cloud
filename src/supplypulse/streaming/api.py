"""Read persisted telemetry. No broker connection or subprocess in FastAPI."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text

from supplypulse.streaming.control import enabled, factory_mode, toggle


def metrics(conn):
    result = dict(
        conn.execute(
            text("""SELECT count(*) received,
        count(*) FILTER(WHERE processing_status<>'failed') processed,
        count(*) FILTER(WHERE processing_status='failed') failed,
        count(*) FILTER(WHERE processing_status<>'failed' AND processed_at>now()-interval '60 seconds') processed_last_minute,
        max(processed_at) FILTER(WHERE processing_status<>'failed') last_processed,
        round(avg(latency_ms)::numeric,1) average_ms,coalesce(sum(alerts_generated),0) alerts
        FROM serving.processed_events""")
        )
        .mappings()
        .one()
    )
    result["by_topic"] = dict(conn.execute(text("SELECT topic,count(*) FROM serving.processed_events GROUP BY topic")).all())
    workers = {
        r.role: r
        for r in conn.execute(
            text("""SELECT role,state,lag,connected AND heartbeat>now()-interval '20 seconds' alive
        FROM serving.stream_workers""")
        )
    }
    result["broker"] = "connected" if any(w.alive for w in workers.values()) else "unconfirmed"
    for role in ("producer", "consumer"):
        w = workers.get(role)
        result[role] = w.state if w and w.alive else "offline"
    result["lag"] = workers["consumer"].lag if result["consumer"] == "listening" else None
    result.update(
        conn.execute(text("SELECT running,generated,last_sent,send_errors FROM serving.stream_control")).mappings().one()
    )
    return result


def router(engine, require):
    routes = APIRouter(prefix="/streaming")

    import os

    if factory_mode():
        from supplypulse.streaming import business
        business.register_activity(routes, engine, require)

    if os.getenv("MODE_EPOCH"):
        from supplypulse.streaming import business, workspaces
        from supplypulse.streaming.calendar_day import today

        business.register(routes, engine, require)

        @routes.get("/workspace")
        def workspace(user=Depends(require("dashboard.read"))):
            mode, name, epoch, speed = workspaces.current()
            if str(epoch) != os.environ["MODE_EPOCH"] or name != engine.url.database:
                raise HTTPException(409, "Workspace is switching")
            with engine.connect() as conn:
                row = conn.execute(text("""
                    SELECT (SELECT max(date) FROM dwh.fact_inventory_daily) AS day, running,
                    to_char((SELECT max(occurred_at) FROM serving.live_changes)
                        AT TIME ZONE 'Asia/Kolkata','DD Mon YYYY HH24:MI:SS') AS updated
                    FROM serving.stream_control""")).one()
                return dict(mode=mode, label=workspaces.LABEL[mode], epoch=epoch, today=today(),
                            speed=speed, day=row.day, running=row.running,
                            updated=row.updated + " IST" if row.updated else "No change recorded")

        @routes.post("/workspace/{action}")
        def change_workspace(action: str, epoch: int, speed: int = 60, user=Depends(require("pipeline.manage"))):
            if user.role != "admin":
                raise HTTPException(403, "Administrator required")
            return workspaces.change(action, speed, epoch)

    @routes.get("/status")
    @routes.get("/metrics")
    def report(user=Depends(require("lineage.read"))):
        if not enabled():
            return {"enabled": False}
        with engine.connect() as conn:
            result = metrics(conn)
            if factory_mode():
                result.update(mode="factory", business_date=conn.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily")))
            rows = conn.execute(
                text("""SELECT * FROM (SELECT topic,event_type,entity_id,event_timestamp,processed_at,
                processing_status,error_message,details,row_number() OVER(PARTITION BY topic ORDER BY processed_at DESC) AS n
                FROM serving.processed_events WHERE (topic LIKE 'factory-days-%')=:factory)
                r WHERE n<=3 ORDER BY processed_at DESC"""),
                {"factory": factory_mode()},
            ).mappings()
            return dict(result, enabled=True, recent=[dict(r) for r in rows])

    @routes.post("/simulator/{action}")
    def control(action: str, user=Depends(require("pipeline.manage"))):
        if os.getenv("OPERATING_MODE", "simulation") != "simulation" or not enabled() or action not in {"start", "stop"}:
            raise HTTPException(409, "Simulator disabled or invalid operation")
        with engine.begin() as conn:
            toggle(conn, action == "start")
        return {"requested": action}

    return routes
