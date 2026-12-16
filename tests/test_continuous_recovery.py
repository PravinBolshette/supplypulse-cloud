"""Delay selection, history, and UI checks for continuous mode."""

from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest

from supplypulse.dashboard.live import health
from supplypulse.streaming import delay_models as dm
from supplypulse.streaming import public


def fixture(task, p=0.5):
    days = pd.date_range("2025-01-01", periods=150).repeat(10)
    rows = pd.DataFrame(dict(as_of_date=days, actual=[0, 1] * 750, overdue_days_asof=0))
    rows["actual_arrival"] = days + pd.Timedelta(days=1)
    rows["available"] = rows.actual
    model = SimpleNamespace(
        provenance={task: {"model_version": "original"}},
        sup_feats=["available"],
        ship_feats=["available"],
        p_sup=lambda frame: np.full(len(frame), p),
        p_ship=lambda frame: np.full(len(frame), p),
    )
    return rows, model


@pytest.mark.parametrize("task", dm.TASKS)
def test_compare_and_serve_delays(task, monkeypatch):
    frame, model = fixture(task)
    day = date(2025, 6, 1)
    spec = dm.compare(frame, task, day, model, model)
    assert spec["decision"] == "promote"
    assert spec["candidate_brier"] < spec["original_brier"]
    assert spec["artifact"]["trained_through"] < spec["test_from"]
    assert spec["test_rows"] == (140 if task == "supplier" else 280)
    conn = Mock()
    conn.execute.return_value = [(task, spec)]
    monkeypatch.setattr(dm, "active", lambda: False)
    assert dm.selected_delays(conn, day, model) is model
    monkeypatch.setattr(dm, "active", lambda: True)
    served = dm.selected_delays(conn, day, model)
    fn = dm.TASKS[task][1]
    assert getattr(served, fn)(frame)[0] < 0.05 and getattr(served, fn)(frame)[1] > 0.95
    assert served.provenance[task]["model_version"] == spec["version"]
    assert getattr(model, fn)(frame)[0] == 0.5
    assert np.isfinite(getattr(served, fn)(frame.assign(available=np.nan))).all()
    conn.execute.return_value = [(task, {"decision": "rollback"})]
    assert getattr(dm.selected_delays(conn, day, model), fn)(frame)[0] == 0.5
    spec["artifact"]["coefficients"][0] += 1
    with pytest.raises(ValueError, match="fingerprint"):
        dm.predictor(task, spec, model.sup_feats)


@pytest.mark.parametrize("task", dm.TASKS)
def test_compare_sparse_and_rollback(task):
    frame, base = fixture(task)
    _, worse = fixture(task, 0.98)
    day = date(2025, 6, 1)
    assert dm.compare(frame.assign(actual=0), task, day, base, worse)["decision"] == "retain"
    frame["available"] = 0
    assert dm.compare(frame, task, day, base, worse)["decision"] == "rollback"
    assert dm.compare(frame, task, day, base, base)["decision"] == "retain"
    _, invalid = fixture(task, np.nan)
    with pytest.raises(ValueError, match="probability"):
        dm.compare(frame, task, day, base, invalid)


def test_public_weather_keeps_observation_dates_and_missing_days(monkeypatch):
    response = Mock()
    response.json.return_value = dict(
        daily=dict(
            time=["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04"],
            precipitation_sum=[0, None, 5, 7],
            wind_speed_10m_max=[1, 2, 3, 4],
            temperature_2m_mean=[10, 20, 30, 40],
        )
    )
    monkeypatch.setattr(public, "fetch", lambda *a, **k: response)
    rows = public.weather([SimpleNamespace(id="S1", kind="supplier", lat=1, lon=2)], date(2026, 10, 4))
    assert [r["day"] for r in rows] == ["2026-10-01", "2026-10-03"]
    other = dict(rows[0], kind="warehouse")
    assert public.latest([rows[1], rows[0], other]) == [rows[1], other]


def test_dashboard_displays_decisions_and_history():
    rows, base = fixture("supplier")
    result = dm.compare(rows, "supplier", date(2025, 6, 1), base, base)
    data = dict(
        training=[dict(as_of_date="2025-06-01", report=dict(days=60, matured_rows=70, brier=0.2))],
        candidate=[],
        active_delays=[dict(task="supplier", model_version="original")],
        delays=[dict(task="supplier", as_of_date="2025-06-01", effective_from="2025-06-02", result=result)],
        sources=[],
        missing=[],
        imports=[],
        history=[dict(name="Weather", first_day="2025-04-01", last_day="2025-05-01", observations=80)],
    )
    assert "Promote from 2025-06-02" in str(health(lambda _: data, training=True))
    assert "2025-04-01" in str(health(lambda _: data))
