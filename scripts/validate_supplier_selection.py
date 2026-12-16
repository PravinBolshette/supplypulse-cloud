"""Exercise the real supplier selector with seeded synthetic receipts in a rollback-only transaction."""

import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.features.build_features import delivery_metrics
from supplypulse.streaming.delay_models import compare, selected_delays
from supplypulse.streaming.erp import active
from supplypulse.streaming.processing import models


def history(seed=37):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2025-01-01", periods=260)
    ids = [f"Stress{i}" for i in range(61)]
    arrivals = []
    for sid in ids:
        stressed = False
        for d in dates:
            if rng.random() < (0.035 if stressed else 0.015):
                stressed = not stressed
            if rng.random() < 0.65:
                continue
            late = rng.random() < (0.69 if stressed else 0.04)
            delay = int(rng.integers(10, 18) if late else rng.integers(0, 5))
            due = d - timedelta(days=delay)
            arrivals.append(dict(supplier_id=sid, actual_arrival=d, delay_days=delay, promised_date=due,
                                 po_date=due - timedelta(days=14), qty_received=100, qty_ordered=100,
                                 order_id=len(arrivals)))
    metrics = delivery_metrics(pd.DataFrame(arrivals), ids, dates, pd.DataFrame())
    rows = pd.DataFrame({k: v.to_numpy().ravel() for k, v in metrics.items()})
    rows["as_of_date"] = dates.repeat(len(ids))
    rows = rows.rename(columns={"y_sup_delay_14d": "actual"}).dropna(subset=["actual"])
    # Hold non-delivery factors constant so the challenge measures delivery patterns alone.
    return rows.assign(financial_health=75, tier=1, single_source_share=0, wx_severe_7d=0, wx_wind_max_7d=10,
                       wx_precip_7d=0, origin_port_pct=0, route_choke_min_pct=0, event_sev_14d=0,
                       event_cnt_14d=0, country_lpi=3)


def validate(c):
    base = models()
    frame = history()
    day = date(2025, 7, 15)
    stamp = pd.Timestamp(day)
    decision = compare(frame[frame.as_of_date < stamp - pd.Timedelta(days=14)], "supplier", day, base, base)
    if decision["decision"] != "promote":
        raise RuntimeError(decision["reason"])
    # Use unused future effective dates in the isolated test DB. Never commit these records.
    start = c.scalar(text("SELECT greatest(max(effective_from),current_date)+1 FROM serving.delay_evaluations"))
    insert = text("""INSERT INTO serving.delay_evaluations(task,as_of_date,effective_from,result)
                   VALUES ('supplier',:day,:effective,cast(:result as jsonb))""")

    def record(offset, result):
        d = start + timedelta(days=offset)
        c.execute(insert, dict(day=d, effective=d+timedelta(days=1), result=json.dumps(result, allow_nan=False)))

    before = selected_delays(c, start, base).provenance["supplier"]
    record(0, decision)
    if selected_delays(c, start, base).provenance["supplier"] != before:
        raise RuntimeError("Early activation")
    holdout = frame[frame.as_of_date > stamp]
    candidate = selected_delays(c, start + timedelta(days=1), base)
    if candidate.provenance["supplier"]["model_version"] != decision["version"]:
        raise RuntimeError("Activation failed")
    record(1, {"decision": "rollback"})
    restored = selected_delays(c, start + timedelta(days=2), base)
    np.testing.assert_allclose(restored.p_sup(holdout), base.p_sup(holdout))
    return {**{k: v for k, v in decision.items() if k != "artifact"},
            "holdout_rows": len(holdout), "holdout_positives": int(holdout.actual.sum()),
            "holdout_packaged": float(np.mean((base.p_sup(holdout) - holdout.actual.to_numpy()) ** 2)),
            "holdout_selected": float(np.mean((candidate.p_sup(holdout) - holdout.actual.to_numpy()) ** 2)),
            "rollback_verified": True}


if __name__ == "__main__":
    if not active():
        raise SystemExit("Requires the continuous synthetic factory workspace")
    with get_engine().connect() as conn:
        with conn.begin() as tx:
            result = validate(conn)
            tx.rollback()
    print(json.dumps(result, indent=2))
