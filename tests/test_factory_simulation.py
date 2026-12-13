"""Factory mode is opt-in, reproducible and separate from snapshot messages."""

from datetime import date
from unittest.mock import MagicMock

import pytest

from supplypulse.dashboard.stream import factory_activity
from supplypulse.streaming import control, events, processing
from supplypulse.streaming.factory import movement


def day_event():
    conn = MagicMock()
    conn.execute.return_value.one.return_value = ("supplypulse_demo_stream_x", date(2026, 10, 31))
    return events.next_day(conn, 7)


def test_conservation_and_no_duplicate_reorder():
    first = movement(4, 2, 9, 0, 8, 6, 2, 3)
    assert first == dict(opening=4, received=2, demand=9, consumed=6, shortage=3, closing=0, ordered=26, on_order=26)
    second = movement(first["closing"], 0, 4, first["on_order"], 8, 6, 2, 3)
    assert second["ordered"] == 0
    third = movement(0, 26, 4, 0, 8, 6, 2, 3)
    assert third["closing"] == 22 and third["shortage"] == third["on_order"] == 0


def test_factory_day_routing_retries_and_wrong_workspace():
    event = day_event()
    assert event.event_id == day_event().event_id
    raw, key = event.model_dump_json().encode(), event.entity_id.encode()
    assert events.decode(raw, events.route(event), key) == event
    for topic in ["inventory-events", events.factory_topic("another")]:
        with pytest.raises(ValueError):
            events.decode(raw, topic, key)
    with pytest.raises(ValueError):
        events.decode(raw, events.route(event), b"another")


def test_factory_requires_demo_database(monkeypatch):
    cfg = MagicMock(environment="demo", postgres_db="supplypulse_demo_stream_x")
    monkeypatch.setattr(control, "get_settings", lambda: cfg)
    monkeypatch.setenv("STREAMING_ENABLED", "true")
    monkeypatch.setenv("STREAM_MODE", "snapshot")
    assert not control.factory_mode()
    monkeypatch.setenv("STREAM_MODE", "factory")
    assert control.factory_mode()
    cfg.environment = "production"
    assert not control.factory_mode()
    cfg.environment = "demo"
    cfg.postgres_db = "supplypulse"
    assert not control.factory_mode()


def test_duplicate_and_misrouted_day_cannot_mutate(monkeypatch):
    engine = MagicMock()
    event = day_event()
    conn = engine.begin.return_value.__enter__.return_value
    monkeypatch.setattr(processing, "factory_mode", lambda: True)
    conn.execute.return_value.rowcount = 0
    assert processing.process(engine, event, {}) == "duplicate"
    conn.execute.return_value.rowcount = 1
    conn.scalar.return_value = "another"
    with pytest.raises(ValueError, match="database"):
        processing.process(engine, event, {})


def test_monitor_shows_stock_ledger_and_link():
    day = "2026-11-01"
    totals = movement(5, 8, 2, 17, 2, 2, 2, 3)
    detail = dict(
        snapshot=day,
        totals=totals,
        rows=[dict(component_id="C1", warehouse_id="W2", **totals)],
        orders=0,
        dispatched=[],
        alerts=[],
        scores=dict(stockpoints=1, suppliers=1, shipments=1, forecasts=30),
    )
    view = str(factory_activity(dict(business_date=day, recent=[dict(details=detail)])))
    assert "Closing" in view and "11" in view and "component_id=C1&warehouse_id=W2" in view
    assert "Simulated factory" in view and day in view
