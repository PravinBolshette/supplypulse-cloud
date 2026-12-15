"""Role-checked live change feed, read-only score history and external sales events."""

from datetime import date as CalendarDay

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text

from supplypulse.streaming.control import sales_pending
from supplypulse.streaming.erp import active, sale


class SaleLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    warehouse_id: str = Field(min_length=1, max_length=80)
    component_id: str = Field(min_length=1, max_length=80)
    units: int = Field(strict=True, gt=0, le=1000000)


class Sales(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reference: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,80}$")
    date: CalendarDay
    items: list[SaleLine] = Field(min_length=1, max_length=5000)


def router(engine, require):
    api = APIRouter(prefix="/continuous")

    def guard():
        if not active():
            raise HTTPException(409, "Enable the continuous factory workspace first.")

    @api.get("/operations-status")
    def operations_status(user=Depends(require("dashboard.read"))):
        guard()
        with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c:
            data = dict(c.execute(text("""
                SELECT count(*) total,count(r.score) scored,max(i.date) AS inventory_date,
                    (SELECT to_char(max(scored_at) AT TIME ZONE 'Asia/Kolkata','DD Mon HH24:MI')
                     FROM serving.scoring_runs) last_ist
                FROM dwh.fact_inventory_daily i LEFT JOIN serving.risk_scores_stockpoint r
                ON (r.component_id,r.warehouse_id,r.as_of_date)=(i.component_id,i.warehouse_id,i.date)
                WHERE i.date=(SELECT max(date) FROM dwh.fact_inventory_daily)
            """)).mappings().one())
            if c.scalar(text("SELECT to_regclass('serving.business_control')")):
                from supplypulse.streaming.business import Settings, activity

                control = c.execute(text("""SELECT config, heartbeat>now()-interval '90 seconds' connected
                        FROM serving.business_control WHERE id=1""")).first()
                if control:
                    data["activity"] = activity(c, Settings(**control.config)) if control.connected else "Worker offline"
            if c.scalar(text("SELECT to_regclass('serving.schedule_runs')")):
                data["jobs"] = dict(c.execute(text("""
                    SELECT count(*) total,
                        count(*) FILTER (WHERE result LIKE 'Failed%' OR result='Interrupted') failed,
                        count(*) FILTER (WHERE result='Running') running FROM serving.schedule_runs
                """)).mappings().one())
            if c.scalar(text("SELECT to_regclass('serving.live_sources')")):
                data["errors"] = dict(c.execute(text("""
                    SELECT name, CASE WHEN lower(reason) LIKE '%access token%' THEN 'Token required'
                        ELSE 'Refresh failed' END FROM serving.live_sources WHERE status='error'
                """)).all())
            return data

    @api.get("/status")
    def status(user=Depends(require("dashboard.read"))):
        guard()
        with engine.connect() as c:
            day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
            version = c.scalar(text("SELECT concat(count(*),'-',max(transaction_id)) FROM serving.live_changes"))
            critical = (
                c.execute(
                    text("""SELECT a.alert_id,a.entity_id,a.warehouse_id FROM serving.alerts a
                LEFT JOIN serving.risk_scores_stockpoint s ON a.entity_type='component' AND s.component_id=a.entity_id
                  AND s.warehouse_id=a.warehouse_id AND s.as_of_date=:day
                LEFT JOIN serving.risk_scores_supplier p ON a.entity_type='supplier' AND p.supplier_id=a.entity_id
                  AND p.as_of_date=:day
                WHERE a.status='open' AND NOT a.is_shadow AND coalesce(s.level,p.level)='critical'
                ORDER BY a.alert_id DESC"""),
                    dict(day=day),
                )
                .mappings()
                .all()
            )
            return dict(day=day, version=version, critical=[dict(r) for r in critical], pending=sales_pending(c, day))

    @api.get("/history")
    def history(day: CalendarDay, warehouse: str | None = None, user=Depends(require("inventory.read"))):
        guard()
        with engine.connect() as c:
            rows = (
                c.execute(
                    text("""SELECT r.warehouse_id,r.component_id,r.level,round(r.score::numeric,1) score,
                    i.on_hand,i.safety_stock,round(r.cover_days::numeric,1) cover_days
                FROM serving.risk_scores_stockpoint r JOIN dwh.fact_inventory_daily i ON i.component_id=r.component_id
                    AND i.warehouse_id=r.warehouse_id AND i.date=r.as_of_date
                WHERE r.as_of_date=:d AND (CAST(:w AS text) IS NULL OR r.warehouse_id=:w)
                ORDER BY r.score DESC,r.component_id,r.warehouse_id"""),
                    dict(d=day, w=warehouse),
                )
                .mappings()
                .all()
            )
            return dict(date=day, rows=[dict(r) for r in rows])

    @api.get("/health")
    def health(user=Depends(require("lineage.read"))):
        guard()
        with engine.connect() as c:

            def rows(sql):
                return [dict(r) for r in c.execute(text(sql)).mappings()]

            return dict(
                sources=rows("""SELECT name,status,reason,attempted_at,succeeded_at,observed,eligible,applied,
                applied_count,jsonb_array_length(records) records,CASE WHEN name='News' THEN records
                ELSE '[]'::jsonb END headlines FROM serving.live_sources ORDER BY name"""),
                missing=rows("SELECT supplier_id FROM dwh.dim_supplier WHERE lat IS NULL OR lon IS NULL"),
                weather=rows("""WITH locations AS (
                    SELECT 'supplier' kind,supplier_id id FROM dwh.dim_supplier
                    UNION ALL SELECT 'warehouse',warehouse_id FROM dwh.dim_warehouse
                ), observations AS (
                    SELECT DISTINCT item->>'kind' kind,item->>'id' id
                    FROM serving.live_sources s CROSS JOIN LATERAL jsonb_array_elements(s.records) AS item
                    WHERE s.name='Weather'
                )
                SELECT l.kind,count(*) total,count(o.id) covered FROM locations l
                LEFT JOIN observations o USING(kind,id) GROUP BY l.kind ORDER BY l.kind"""),
                imports=rows(
                    "SELECT filename,kind,status,note,checked_at FROM serving.live_imports ORDER BY checked_at DESC LIMIT 20"
                ),
                history=rows("""SELECT name,min(observed) first_day,max(observed) last_day,
                                count(DISTINCT (observed,item->>'kind',item->>'id',item->>'country',item->>'code')) observations,
                                count(*) versions
                                FROM serving.public_history GROUP BY name ORDER BY name"""),
                delays=rows("""SELECT DISTINCT ON(task) task,as_of_date,effective_from,result-'artifact' AS result
                               FROM serving.delay_evaluations ORDER BY task,as_of_date DESC"""),
                active_delays=rows("""SELECT 'supplier' task, model_version FROM serving.risk_scores_supplier
                                  WHERE as_of_date=(SELECT max(date) FROM dwh.fact_inventory_daily)
                                  UNION SELECT 'shipment', model_version FROM serving.risk_scores_shipment
                                  WHERE as_of_date=(SELECT max(date) FROM dwh.fact_inventory_daily)"""),
                training=rows("""SELECT as_of_date,report FROM serving.live_training ORDER BY as_of_date DESC LIMIT 1"""),
                served=rows("""SELECT model_version,count(*) AS points,as_of_date
                               FROM serving.risk_scores_stockpoint
                               WHERE as_of_date=(SELECT max(date) FROM dwh.fact_inventory_daily)
                               GROUP BY model_version,as_of_date ORDER BY model_version"""),
                candidate=rows("""SELECT as_of_date,candidate FROM serving.live_training WHERE candidate IS NOT NULL
                                 ORDER BY as_of_date DESC LIMIT 1"""),
            )

    @api.get("/sales-plan")
    def sales_plan(user=Depends(require("erp.ingest"))):
        guard()
        with engine.connect() as c:
            day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
            running = sales_pending(c, day)
            points = c.execute(
                text("""SELECT DISTINCT ON (warehouse_id) warehouse_id,component_id
                FROM dwh.fact_inventory_daily WHERE date=:d
                AND NOT EXISTS(SELECT 1 FROM serving.live_imports WHERE filename=:ref AND kind='sale')
                ORDER BY warehouse_id,component_id"""),
                dict(d=day, ref="sales-" + str(day)),
            ).mappings()
            return dict(date=day, running=running, items=[dict(r) for r in points])

    @api.post("/sales")
    def sales(body: Sales, user=Depends(require("erp.ingest"))):
        guard()
        with engine.begin() as c:
            return sale(c, body, user.user)

    return api
