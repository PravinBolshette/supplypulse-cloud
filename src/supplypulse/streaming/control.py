import os

from sqlalchemy import text

from supplypulse.config import get_settings


def enabled():
    cfg = get_settings()
    return (
        os.getenv("STREAMING_ENABLED") == "true"
        and cfg.environment == "demo"
        and cfg.postgres_db.startswith("supplypulse_demo_stream")
    )


def toggle(conn, running: bool):
    conn.execute(
        text("""UPDATE serving.stream_control SET running=:run,
        generation=generation+CASE WHEN :run AND NOT running THEN 1 ELSE 0 END,
        sent=CASE WHEN :run AND NOT running THEN 0 ELSE sent END"""),
        {"run": running},
    )


def factory_mode():
    return enabled() and os.getenv("STREAM_MODE") == "factory"


def sales_pending(conn, day):
    """Only a committed day explicitly requesting sales can be sent to the external simulator."""
    return conn.scalar(
        text("""SELECT EXISTS(SELECT 1 FROM serving.processed_events
            WHERE event_type='factory.day' AND processing_status='processed'
              AND details->>'snapshot'=:stamp AND details->>'sales_required'='true')
            AND NOT EXISTS(SELECT 1 FROM serving.live_imports WHERE kind='sale' AND filename=:ref)"""),
        dict(stamp=str(day), ref="sales-" + str(day)),
    )
