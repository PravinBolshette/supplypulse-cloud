"""Continuous simulation gates, reversible promotion and management briefing tests."""

from datetime import date
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
from sqlalchemy.exc import OperationalError

from supplypulse.streaming import champion, transport
from supplypulse.streaming.briefing import render
from supplypulse.streaming.continuous import train_stockout


class Constant:
    def __init__(self, p):
        self.p = p
        self.version = "base"

    def p_stock(self, frame):
        return np.full(len(frame), self.p)


def samples():
    dates = pd.date_range("2026-01-01", periods=80).repeat(15)
    frame = pd.DataFrame(dict(as_of_date=dates, actual=[0, 1] * 600, probability=0.5))
    for key in champion.MONITORED_FEATURES:
        frame[key] = frame.actual
    return frame


def test_promote_real_inference_and_preserve_old_model(monkeypatch):
    frame = samples()
    original = Constant(0.4)
    day = date(2026, 4, 15)
    spec = champion.evaluate(train_stockout(frame), frame, day, original, original)
    assert spec["decision"] == "promote"
    assert spec["effective_from"] == "2026-04-16"
    conn = Mock()
    conn.scalar.return_value = spec
    monkeypatch.setattr(champion, "active", lambda: True)
    new = champion.selected(conn, day, original)
    assert new.p_stock(frame.iloc[:2])[0] < 0.01 and new.p_stock(frame.iloc[:2])[1] > 0.99
    assert new.version != original.version and original.p_stock(frame)[0] == 0.4
    assert np.isfinite(new.p_stock(frame.assign(cover_days=np.nan))).all()
    assert new.provenance["stockpoint"]["model_version"] == new.version
    spec["coefficients"][0] += 1
    with pytest.raises(ValueError, match="fingerprint"):
        champion.selected(conn, day, original)
    monkeypatch.setattr(champion, "active", lambda: False)
    assert champion.selected(conn, day, original) is original


def test_promotion_refused_underpowered_or_degraded_and_rollback():
    frame = samples()
    day = date(2026, 4, 15)
    base = Constant(0.5)
    spec = train_stockout(frame)
    holdout = frame.as_of_date >= spec["test_from"]
    frame.loc[holdout, "actual"] = 0
    assert champion.evaluate(spec, frame, day, base, base)["decision"] == "retain"
    frame.loc[holdout, "actual"] = 1 - frame.loc[holdout, "cover_days"]
    assert champion.evaluate(spec, frame, day, base, base)["decision"] == "retain"
    assert champion.evaluate(spec, frame, day, base, Constant(0.8))["decision"] == "rollback"


def test_invalid_candidate_parameters():
    spec = train_stockout(samples())
    spec["scale"][0] = 0
    with pytest.raises(ValueError, match="parameters"):
        champion.Challenger(Constant(0.5), spec)


def test_briefing_uses_current_coverage_and_priorities():
    facts = dict(
        as_of_date="2026-12-15",
        open_alerts=4,
        actionable_alerts=1,
        high_risk_stockpoints=3,
        stockpoints_total=64,
        stockpoints_with_open_alerts=1,
        high_risk_suppliers=2,
        demand_value_14d_at_high_risk_stockpoints=20000,
        priorities=[dict(component_id="C167", warehouse_id="W02", level="critical", score=77.9, cover_days=2.2)],
    )
    result = render(facts)
    assert "3 of 64" in result and "₹20,000" in result and "77.9" in result and "2.2 days" in result
    facts.update(priorities=[], demand_value_14d_at_high_risk_stockpoints=None)
    assert "unavailable" in render(facts) and "C167" not in render(facts)


def test_database_outage_leaves_message_for_redelivery(monkeypatch):
    consumer, producer, message = Mock(), Mock(), Mock()
    monkeypatch.setattr(transport, "decode", Mock())
    monkeypatch.setattr(transport, "retry", Mock(side_effect=OperationalError("database offline", None, None)))
    with pytest.raises(OperationalError):
        transport.handle(Mock(), consumer, producer, message)
    consumer.commit.assert_not_called()
    producer.produce.assert_not_called()


def test_day_boundary_after_slow_training_and_rollback(db_ready, monkeypatch):
    import json

    from sqlalchemy import text

    from supplypulse.db import get_engine

    base = Constant(0.5)
    frame = samples()
    chosen = champion.evaluate(train_stockout(frame), frame, date(2090, 1, 1), base, base)
    assert chosen["promoted"]
    monkeypatch.setattr(champion, "active", lambda: True)
    with get_engine().connect() as conn:
        # The worker completed the first decision two operating days after training started.
        for start, decision, effective in [("2090-01-01", "promote", "2090-01-04"), ("2090-01-19", "rollback", "2090-01-22")]:
            spec = dict(chosen, decision=decision, effective_from=effective)
            conn.execute(
                text("""INSERT INTO serving.live_training(as_of_date, report, candidate)
                         VALUES (:day,'{}',CAST(:spec AS jsonb))"""),
                dict(day=start, spec=json.dumps(spec)),
            )
        for day in (3, 4, 20, 21, 22):
            model = champion.selected(conn, date(2090, 1, day), base)
            assert (model is base) == (day < 4 or day >= 22)
        conn.rollback()
