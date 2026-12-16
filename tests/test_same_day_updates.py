"""Regression tests for same-day scoring and browser invalidation."""
import json
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pandas as pd
import pytest
import requests
from flask import Flask
from sqlalchemy import text

from supplypulse.api.continuous import Sales
from supplypulse.dashboard import live, notifications
from supplypulse.db import get_engine
from supplypulse.features.build_features import origin_port_ids
from supplypulse.streaming import erp, public


def test_world_bank_timeout_retries_once_and_portwatch_http_quota(monkeypatch):
    payload = Mock(content=b"[]")
    get = Mock(side_effect=[requests.ReadTimeout(), payload])
    monkeypatch.setattr(public.requests, "get", get)
    assert public.fetch("https://api.worldbank.org/v2/country/IND", format="json") is payload
    assert get.call_count == 2 and get.call_args.kwargs["timeout"] == (5, 60)
    response = requests.Response()
    response.status_code = 429
    response.headers["Retry-After"] = "90"
    get.side_effect = [response]
    with pytest.raises(public.PortWatchRateLimit) as exc:
        public.ports(["port1"], False)
    assert exc.value.wait == 90


def test_event_stream_permissions_and_payload(monkeypatch):
    app = Flask(__name__)
    current = Mock(return_value=None)
    notifications.register(app, current)
    client = app.test_client()
    assert client.get("/live/events").status_code == 401
    current.return_value = {"permissions": []}
    assert client.get("/live/events").status_code == 403
    current.return_value = {"permissions": ["dashboard.read"]}
    feed = notifications.CommitFeed()
    feed.listener = Mock()
    monkeypatch.setattr(notifications.CommitFeed, "events", feed.events)
    with client.get("/live/events", buffered=False) as result:
        assert result.mimetype == "text/event-stream"
        assert "no-store" in result.headers["Cache-Control"]
        chunks = iter(result.response)
        assert b"data: sync" in next(chunks)
        feed.publish()
        feed.publish()
        assert next(chunks) == b"data: changed\n\n"


def test_incomplete_headline_cannot_break_data_health():
    row = dict(name="News", status="ready", observed=None, eligible=None, records=2, succeeded_at=None,
               attempted_at="2026-10-31", headlines=[{}, dict(day="today", title="Headline", url="https://news.google.com/a")])
    output = str(live.health(lambda _: dict(sources=[row], imports=[], missing=[])))
    assert "Headline" in output and "Public observation history" in output


def test_quota_is_visible_alongside_last_successful_reading():
    row = dict(name="PortWatch ports", status="error", reason="PortWatchRateLimit", observed="2026-12-09",
               eligible="2026-12-12", records=10, succeeded_at="2026-12-12", attempted_at="2026-12-14")
    output = str(live.health(lambda _: dict(sources=[row], imports=[], missing=[])))
    assert "PortWatch request limit reached" in output and "2026-12-09" in output


def test_compact_port_names_and_explicit_overrides():
    data = pd.DataFrame([("port1", "Shanghai", "port", None), ("port2", "Los Angeles-Long Beach", "port", None),
                         ("port3", "Mumbai", "port", None), ("port4", "Other", "port", "Nhava Sheva")],
                        columns=["pid", "name", "kind", "synthetic_port_name"])
    mapping = origin_port_ids(data)
    assert mapping["Shanghai"] == "port1"
    assert mapping["Los Angeles"] == "port2"
    assert mapping["Nhava Sheva"] == "port4"


def test_public_revision_future_and_expired_readings(db_ready):
    with get_engine().connect() as c:
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        port = c.scalar(text("SELECT port_or_chokepoint_id FROM dwh.dim_port_chokepoint LIMIT 1"))
        if not port:
            port = "port-test"
            c.execute(text("""INSERT INTO dwh.dim_port_chokepoint (port_or_chokepoint_id,name,kind)
                VALUES (:id,'Test port','port')"""), {"id": port})
        c.execute(text("DELETE FROM serving.live_sources"))
        c.execute(text("DELETE FROM dwh.fact_port_activity WHERE port_or_chokepoint_id=:id"), {"id": port})
        def stage(pct, eligible=day, observed=day):
            c.execute(text("""INSERT INTO serving.live_sources(name,eligible,status,records)
                VALUES ('PortWatch ports',:eligible,'ready',cast(:rows AS jsonb))
                ON CONFLICT(name) DO UPDATE SET records=excluded.records,eligible=excluded.eligible,applied=NULL"""),
                dict(eligible=eligible, rows=json.dumps([dict(id=port, calls=12, pct=pct, day=str(observed))])))
            return public.apply_available(c, day)
        assert stage(-35, eligible=day + timedelta(days=1)) == 0
        assert stage(-35, observed=day - timedelta(days=90)) == 0
        assert stage(-35, observed=day + timedelta(days=1)) == 0
        assert stage(-35) == 1
        assert stage(-35) == 0
        assert stage(-45) == 1
        assert public.apply_available(c, day) == 0
        assert c.scalar(text("SELECT pct_vs_baseline FROM dwh.fact_port_activity WHERE port_or_chokepoint_id=:id"),
                        dict(id=port)) == -45


def test_one_sale_across_warehouses_replaces_only_current_scores(db_ready):
    with get_engine().connect() as c:
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        prior = text("SELECT count(*) FROM serving.risk_scores_stockpoint WHERE as_of_date < :day")
        prior_count = c.scalar(prior, dict(day=day))
        rows = c.execute(text("""SELECT DISTINCT ON (warehouse_id) warehouse_id,component_id,on_hand
            FROM dwh.fact_inventory_daily WHERE date=:day ORDER BY warehouse_id,on_hand DESC"""), dict(day=day)).all()
        sale = Sales(reference=uuid4().hex, date=day, items=[
            dict(component_id=r.component_id, warehouse_id=r.warehouse_id, units=1) for r in rows])
        saved = erp.sale(c, sale, "test")
        assert saved["scores"]["forecasts"] > 0
        assert erp.sale(c, sale, "test") == {"status": "duplicate"}
        assert c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily")) == day
        assert c.scalar(prior, dict(day=day)) == prior_count
        assert c.scalar(text("SELECT count(*) FROM serving.live_changes WHERE transaction_id=txid_current()")) == 1
        runs = c.execute(text("""SELECT DISTINCT scoring_run_id FROM (
            SELECT as_of_date,scoring_run_id FROM serving.risk_scores_stockpoint
            UNION ALL SELECT as_of_date,scoring_run_id FROM serving.risk_scores_supplier
            UNION ALL SELECT as_of_date,scoring_run_id FROM serving.risk_scores_component
            UNION ALL SELECT as_of_date,scoring_run_id FROM serving.risk_scores_shipment
            ) s WHERE as_of_date=:d"""), dict(d=day)).scalars().all()
        assert len(runs) == 1 and runs[0]
        for r in rows:
            balance = c.scalar(text("""SELECT on_hand FROM features.stockpoint_daily
                WHERE as_of_date=:d AND warehouse_id=:w AND component_id=:cid"""),
                dict(d=day, w=r.warehouse_id, cid=r.component_id))
            assert balance == max(0, r.on_hand - 1)
