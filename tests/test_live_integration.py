"""Continuous schema and services against a populated database. Roll back test transactions."""

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from supplypulse.api import continuous
from supplypulse.dashboard import live, planning
from supplypulse.db import get_engine
from supplypulse.risk.receipts import outstanding_receipts
from supplypulse.streaming import delay_models, worker


def test_live_reads_and_guard(db_ready, monkeypatch):
    app = FastAPI()
    app.include_router(continuous.router(get_engine(), lambda permission: lambda: SimpleNamespace(user="test")))
    with TestClient(app) as client:
        monkeypatch.setattr(continuous, "active", lambda: False)
        assert client.get("/continuous/status").status_code == 409
        monkeypatch.setattr(continuous, "active", lambda: True)
        status = client.get("/continuous/status").json()
        assert status["day"] and status["version"]
        plan = client.get("/continuous/sales-plan").json()
        assert plan["date"] == status["day"]
        assert len({item["warehouse_id"] for item in plan["items"]}) == len(plan["items"])
        data = client.get("/continuous/health").json()
        assert {"training", "delays", "active_delays", "history", "imports"} <= data.keys()
        assert "Public observation history" in str(live.health(lambda _: data))
        history = client.get("/continuous/history", params=dict(day=status["day"])).json()
        assert history["date"] == status["day"]
        assert all(0 <= row["score"] <= 100 for row in history["rows"])
        assert client.get("/continuous/history?day=bad").status_code == 422
        assert client.get("/continuous/history", params=dict(day=status["day"], warehouse="UNLISTED")).json()["rows"] == []
        sale = dict(reference="sales-test", date=status["day"], items=[dict(component_id="A", warehouse_id="B", units=1)])
        assert client.post("/continuous/sales", json=sale).status_code == 403
        sale["items"][0]["units"] = 0
        assert client.post("/continuous/sales", json=sale).status_code == 422


def test_future_fixture_projection_cannot_reopen_a_delivered_order(db_ready):
    with get_engine().connect() as conn:
        row = (
            conn.execute(
                text("""SELECT * FROM dwh.fact_orders WHERE source='synthetic_erp'
            AND qty_ordered>1 ORDER BY order_id LIMIT 1""")
            )
            .mappings()
            .one()
        )
        params = dict(id=row.order_id, stamp=date(2092, 1, 1))
        conn.execute(
            text("""UPDATE dwh.fact_orders SET source_updated_at=:stamp,status='delivered',
                qty_received=qty_ordered,state_date=:stamp WHERE order_id=:id"""),
            params,
        )
        conn.execute(
            text("""INSERT INTO dwh.order_plan_revision
              (order_id,source_updated_at,qty_ordered,promised_date,qty_received,status,batch_id)
              SELECT order_id,source_updated_at+interval '2 days',qty_ordered,promised_date,qty_ordered-1,'partial',batch_id
              FROM dwh.fact_orders WHERE order_id=:id"""),
            params,
        )
        plan = outstanding_receipts(
            conn, params["stamp"] + timedelta(days=3), component_id=row.component_id, warehouse_id=row.warehouse_id
        )
        assert row.order_id not in plan.order_id.values
        assert planning.fmt(1, " units") == "1 unit"
        assert planning.fmt(0, " units") == "0 units"


@pytest.mark.parametrize("task", ["supplier", "shipment"])
def test_matured_outcomes_and_dates(db_ready, task):
    with get_engine().connect() as c:
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        frame = delay_models.outcomes(c, task, day)
        assert set(frame.actual.unique()) <= {0, 1}
        if task == "shipment":
            assert frame.shipment_id.is_unique
            assert (frame.as_of_date < frame.actual_arrival).all()
            assert (frame.actual_arrival < str(day)).all()
        else:
            assert (frame.as_of_date < str(day - timedelta(days=14))).all()


def test_counter_survives_producer_restart(db_ready, monkeypatch):
    from contextlib import nullcontext

    with get_engine().connect() as conn:
        # Exercise both sends against one rolled-back test transaction.
        class Connection:
            def __getattr__(self, key):
                return getattr(conn, key)

            def commit(self):
                pass

        engine = SimpleNamespace(
            url=SimpleNamespace(database="supplypulse_demo_streamtest"),
            connect=lambda: nullcontext(Connection()),
            begin=lambda: nullcontext(Connection()),
        )

        # Session locks would persist in a pooled connection. Stub the advisory lock in this test.
        def query(statement, *args, **kwargs):
            if "pg_try_advisory_lock" in str(statement):
                return True
            return conn.scalar(statement, *args, **kwargs)

        Connection.scalar = staticmethod(query)
        conn.execute(text("UPDATE serving.stream_control SET sent=0,running=true,last_factory_day=NULL"))
        producer = Mock()
        monkeypatch.setattr(worker, "factory_mode", lambda: True)
        monkeypatch.setattr(worker, "next_day", lambda c, s: SimpleNamespace(snapshot=date(2026, 11, 1)))
        monkeypatch.setattr(worker, "publish", Mock())
        monkeypatch.setenv("ERP_SALES", "false")
        monkeypatch.setenv("STREAM_COUNT", "2")
        for _ in range(2):
            monkeypatch.setattr(worker, "stop", Mock())
            worker.stop.is_set.side_effect = [False, True]
            worker.produce(engine, producer)
        assert worker.publish.call_count == 2
        assert conn.execute(text("SELECT sent,running FROM serving.stream_control")).one() == (1, True)


def test_archive_preserves_history_on_retry_and_failure(db_ready, monkeypatch):
    from contextlib import nullcontext
    from datetime import datetime, timezone

    from supplypulse.streaming import public

    class Inline:
        def map(self, fn, names):
            return map(fn, names)

    today = datetime.now(timezone.utc).date()
    rows = [dict(day=str(today-timedelta(days=i)), id="test-archive", value=i) for i in (1, 2)]
    for name in ("weather", "ports", "indicators", "pressure", "commodities", "headlines"):
        monkeypatch.setattr(public, name, lambda *args: rows)
    monkeypatch.setattr(public, "ThreadPoolExecutor", lambda n: nullcontext(Inline()))
    with get_engine().connect() as c:
        engine = SimpleNamespace(connect=lambda: nullcontext(c), begin=lambda: nullcontext(c))
        for _ in range(2):
            updates = public.refresh(engine, force=True)
            assert len(updates) == 7 and all(r[2] == 1 for r in updates)
        assert c.scalar(text("SELECT count(*) FROM serving.public_history WHERE item->>'id'='test-archive'")) == 14
        assert c.scalar(text("SELECT records FROM serving.live_sources WHERE name='Weather'")) == [rows[0]]
        monkeypatch.setattr(public, "weather", Mock(side_effect=TimeoutError))
        public.refresh(engine, force=True)
        assert c.execute(text("SELECT status,records FROM serving.live_sources WHERE name='Weather'")).one() == (
            "error", [rows[0]])
        assert public.refresh(engine) == []
        assert c.scalar(text("SELECT count(*) FROM serving.public_history WHERE item->>'id'='test-archive'")) == 14
