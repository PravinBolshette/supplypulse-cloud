from datetime import date, timedelta

import pytest
from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.risk.case_updates import follow_new, promise_status, reverse_unconfirmed, setup, watch
from supplypulse.risk.generate import resolve_recovered


@pytest.mark.parametrize(
    "received,on_time,offset,label",
    [
        (0, 0, 0, "Pending"),
        (15, 15, -1, "Partially delivered"),
        (50, 50, 0, "Fulfilled on time"),
        (50, 15, 2, "Fulfilled late"),
        (15, 15, 1, "Overdue"),
        (0, 0, 1, "Commitment missed"),
        (None, 0, 2, "Verify receipt quantity"),
    ],
)
def test_commitment_state(received, on_time, offset, label):
    due = date(2026, 11, 2)
    assert promise_status(50, received, on_time, due, due + timedelta(days=offset)) == label


def test_recovery_reversal_and_repeat_risk(db_ready):
    with get_engine().connect() as c:
        setup(c)
        d = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        p = dict(d=d)
        aid = c.scalar(
            text("""INSERT INTO serving.alerts(entity_type,entity_id,warehouse_id,as_of_date,
          new_level,score,status,recommended_action,assigned_owner)
          VALUES ('component','QA-CHECK','QA',:d-4,'high',77,'snoozed','check','owner-qa') RETURNING alert_id"""),
            p,
        )
        p["aid"] = aid
        c.execute(
            text("""INSERT INTO serving.risk_scores_stockpoint(component_id,warehouse_id,as_of_date,score,level)
          VALUES ('QA-CHECK','QA',:d-1,11,'low'),('QA-CHECK','QA',:d,12,'low')"""),
            p,
        )
        watch(c, d, initialize=True)
        with c.connection.cursor() as cur:
            resolve_recovered(cur)
        watch(c, d)
        watch(c, d)
        q = text("SELECT kind FROM serving.case_updates WHERE alert_id=:aid AND 'owner-qa'=ANY(recipients) ORDER BY id")
        assert c.scalars(q, p).all() == ["resolved"]
        c.execute(
            text("""UPDATE serving.risk_scores_stockpoint SET score=76,level='critical'
               WHERE component_id='QA-CHECK' AND as_of_date=:d"""),
            p,
        )
        reverse_unconfirmed(c, d)
        watch(c, d)
        assert c.scalars(q, p).all() == ["resolved", "reopened"]
        c.execute(text("UPDATE serving.alerts SET status='resolved',resolved_at=:d WHERE alert_id=:aid"), p)
        c.execute(text("INSERT INTO serving.audit_log(user_name,action,alert_id) VALUES('owner-qa','resolve',:aid)"), p)
        reverse_unconfirmed(c, d)
        assert c.scalar(text("SELECT status FROM serving.alerts WHERE alert_id=:aid"), p) == "resolved"
        new = c.scalar(
            text("""INSERT INTO serving.alerts(entity_type,entity_id,warehouse_id,as_of_date,
          new_level,score,status,recommended_action)
          VALUES ('component','QA-CHECK','QA',:d,'critical',78,'open','check') RETURNING alert_id"""),
            p,
        )
        follow_new(c, d)
        follow_new(c, d)
        assert c.scalars(q, dict(aid=new)).all() == ["recurrence"]
        assert c.scalar(text("SELECT assigned_owner FROM serving.alerts WHERE alert_id=:a"), dict(a=new)) == "owner-qa"
