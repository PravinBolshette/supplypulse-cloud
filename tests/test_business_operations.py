from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from supplypulse.streaming import business, public, scheduled


@pytest.mark.parametrize(
    "inputs",
    [
        {"seconds": 1},
        {"reliability": -1},
        {"disruption": 101},
        {"enabled": "true"},
        {"intensity": "unsafe"},
        {"warehouse": "x" * 81},
        {"unknown": True},
    ],
)
def test_settings_require_bounded_commands(inputs):
    with pytest.raises(ValidationError):
        business.Settings(**inputs)


@pytest.mark.parametrize("role", ["manager", "planner", "viewer"])
def test_controls_admin_only(role):
    app = FastAPI()
    engine = MagicMock()
    business.register(app, engine, lambda perm: lambda: SimpleNamespace(role=role))
    with TestClient(app) as client:
        assert client.get("/business").status_code == 403
        assert client.post("/business", json={"enabled": True}).status_code == 403
    engine.begin.assert_not_called()


def test_history_blocks_commands(monkeypatch):
    monkeypatch.setattr(business, "active", lambda: True)
    monkeypatch.setenv("OPERATING_MODE", "history")
    app = FastAPI()
    engine = MagicMock()
    business.register(app, engine, lambda perm: lambda: SimpleNamespace(role="admin"))
    with TestClient(app) as client:
        assert client.post("/business", json={"enabled": True}).status_code == 409
    engine.begin.assert_not_called()


def test_pending_redelivery_and_pause(monkeypatch):
    monkeypatch.setenv("OPERATING_MODE", "simulation")
    c = MagicMock()
    c.execute.return_value.one.return_value = SimpleNamespace(config={"enabled": True}, ready=True)
    c.execute.return_value.first.return_value = SimpleNamespace(id="event", resend=True)
    c.scalar.return_value = False
    assert business.queue(c) is None
    c.scalar.return_value = True
    assert business.queue(c) == "event"


def test_failed_operation_rolls_back_and_records_error(monkeypatch):
    engine = MagicMock()
    c = engine.begin.return_value.__enter__.return_value
    d = date(2026, 10, 31)
    c.execute.return_value.first.return_value = SimpleNamespace(day=d, command={"warehouse_id": "W01"})
    c.scalar.return_value = {"enabled": True}
    monkeypatch.setattr(business, "day", lambda _: d)
    monkeypatch.setenv("OPERATING_MODE", "real")
    monkeypatch.setattr(business, "snapshot", lambda *_: [20, 65.0])
    fail = MagicMock(side_effect=ValueError("bad"))
    monkeypatch.setattr(business, "execute", fail)
    business.consume(engine, "id")
    assert c.begin_nested.return_value.__exit__.call_args.args[0] is ValueError
    assert c.execute.call_args.args[1]["s"] == "failed"
    assert c.execute.call_args.args[1]["changes"] is None
    c.scalar.return_value = {"enabled": True, "warehouse": "W02"}
    business.consume(engine, "id")
    assert c.execute.call_args.args[1]["s"] == "cancelled"
    fail.assert_called_once()


def test_portwatch_restricted_layer(monkeypatch):
    response = MagicMock()
    response.json.return_value = {"error": {"code": 499}}
    monkeypatch.setattr(public, "fetch", lambda *a, **kw: response)
    with pytest.raises(public.PortWatchAccessRequired):
        public.ports(["chokepoint1"], True)


def test_airflow_cannot_advance_simulation(monkeypatch):
    monkeypatch.setattr(scheduled, "active", lambda: True)
    monkeypatch.setattr(
        scheduled, "get_engine", lambda: SimpleNamespace(url=SimpleNamespace(database="supplypulse_demo_streamconnected"))
    )
    monkeypatch.setenv("OPERATING_MODE", "real")
    with pytest.raises(RuntimeError):
        scheduled.run("calendar")
