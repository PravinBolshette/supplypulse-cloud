"""Expand a fresh, dedicated scale-test fixture and rescore it atomically."""

import time

from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.streaming.briefing import refresh_briefing
from supplypulse.streaming.erp import active, rescore

TABLES = {
    "dim_supplier": ("supplier_id", "backup_supplier_id"),
    "dim_component": ("component_id",),
    "supplier_components": ("component_id", "supplier_id"),
    "fact_inventory_daily": ("component_id",),
    "fact_demand_daily": ("component_id",),
    "fact_orders": ("order_id", "component_id", "supplier_id"),
    "fact_shipments": ("order_id", "shipment_id"),
}


def main():
    engine = get_engine()
    if not active() or not engine.url.database.startswith("supplypulse_demo_streamscale"):
        raise SystemExit("Use a dedicated supplypulse_demo_streamscale copy in continuous mode")
    start = time.perf_counter()
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        ready = c.scalar(
            text("""SELECT NOT running AND (SELECT count(*) FROM dwh.dim_supplier)=61
            AND EXISTS (SELECT 1 FROM dwh.erp_ingestion_registry WHERE source_system='synthetic_demo_restore'
                AND entity_type='demo_snapshot' AND status='SUCCESS') FROM serving.stream_control""")
        )
        if not ready or str(day) != "2026-10-31":
            raise SystemExit("Requires a fresh expanded 61-supplier fixture and stopped simulator")
        for table, keys in TABLES.items():
            updates = ",".join(f"'{key}',('T'||n||'-'||r.{key})" for key in keys)
            where = {"fact_inventory_daily": "WHERE date=:day", "fact_demand_daily": "WHERE date>:day-28"}.get(table, "")
            sql = f"""INSERT INTO dwh.{table}
                SELECT (jsonb_populate_record(NULL::dwh.{table},to_jsonb(r)||jsonb_build_object({updates}))).*
                FROM dwh.{table} r CROSS JOIN generate_series(1,32) n {where}"""
            count = c.execute(text(sql), dict(day=day)).rowcount
            print(table, count, flush=True)
        print("Loaded in", round(time.perf_counter() - start, 2), flush=True)
        result = rescore(c, day)
        if result["stockpoints"] != 2112 or result["suppliers"] != 2013:
            raise ValueError("Incomplete score coverage")
        print(result, flush=True)
    refresh_briefing(engine)
    print("Committed and briefed in", round(time.perf_counter() - start, 2))


if __name__ == "__main__":
    main()
