"""Choose delay predictors using only completed outcomes from the synthetic factory."""

import hashlib
import json
from copy import copy
from datetime import timedelta

import numpy as np
import pandas as pd
try:
    from scipy.special import expit
except ImportError:
    def expit(x):
        arr = np.asarray(x, dtype=float)
        return 1.0 / (1.0 + np.exp(-np.clip(arr, -500.0, 500.0)))
from sqlalchemy import text

from supplypulse.features.build_features import SEVERE_DELAY_DAYS
from supplypulse.models.train import add_shipment_snapshot_features, shipment_frame
from supplypulse.streaming.erp import active

TASKS = {"supplier": ("sup_feats", "p_sup"), "shipment": ("ship_feats", "p_ship")}


def outcomes(conn, task, day):
    if task == "supplier":
        # The same definition as delivery_metrics. Missing follow-up and sparse arrivals are unknown.
        return pd.read_sql(
            text("""
            WITH arrivals AS (
              SELECT o.supplier_id,s.actual_arrival AS received,
                coalesce(s.delay_days,s.actual_arrival-s.promised_arrival)>=:late AS severe
              FROM dwh.fact_shipments s JOIN dwh.fact_orders o USING(order_id)
              WHERE s.actual_arrival<:day AND coalesce((s.source_updated_at AT TIME ZONE 'UTC')::date,
                s.actual_arrival)<=s.actual_arrival
            ), labels AS (
              SELECT f.supplier_id,f.as_of_date,(avg(a.severe::int)>=0.4)::int actual
              FROM features.supplier_daily f JOIN arrivals a ON a.supplier_id=f.supplier_id
                AND a.received BETWEEN f.as_of_date+1 AND f.as_of_date+14
              WHERE f.as_of_date<:day-14 GROUP BY 1,2 HAVING count(a.severe)>=2
            )
            SELECT f.*,l.actual FROM labels l JOIN features.supplier_daily f USING(supplier_id,as_of_date)
            ORDER BY as_of_date,supplier_id"""),
            conn,
            params=dict(day=day, late=SEVERE_DELAY_DAYS),
            parse_dates=["as_of_date"],
        )
    if task != "shipment":
        raise ValueError("Unknown task")
    # One example per shipment prevents long journeys dominating evaluation or crossing splits.
    rows = pd.read_sql(
        text("""
        WITH first_score AS (
          SELECT shipment_id,min(as_of_date) as_of_date FROM serving.risk_scores_shipment GROUP BY 1
        )
        SELECT r.shipment_id, f.* FROM first_score r JOIN dwh.fact_shipments s USING(shipment_id)
          JOIN dwh.fact_orders o USING(order_id) JOIN features.supplier_daily f
            ON f.supplier_id=o.supplier_id AND f.as_of_date=r.as_of_date
        WHERE s.ship_date<=r.as_of_date AND s.actual_arrival>r.as_of_date AND s.actual_arrival<:day
          AND coalesce((s.source_updated_at AT TIME ZONE 'UTC')::date,s.actual_arrival)<=s.actual_arrival
          AND s.delay_days IS NOT NULL
          AND NOT EXISTS(SELECT 1 FROM dwh.shipment_plan_revision v WHERE v.shipment_id=s.shipment_id
            AND (v.promised_arrival IS DISTINCT FROM s.promised_arrival OR v.ship_date IS DISTINCT FROM s.ship_date))
        ORDER BY r.as_of_date,r.shipment_id"""),
        conn,
        params=dict(day=day),
        parse_dates=["as_of_date"],
    )
    ships = shipment_frame(conn, rows)
    frame = rows.merge(ships, on=["shipment_id", "supplier_id"], validate="one_to_one")
    frame["actual"] = (frame.delay_days >= 3).astype(int)
    return add_shipment_snapshot_features(frame)


def fingerprint(task, artifact):
    return task + "-lr-" + hashlib.sha256(json.dumps(artifact, sort_keys=True, allow_nan=False).encode()).hexdigest()[:20]


def predictor(task, result, features):
    a = result["artifact"]
    if a["features"] != list(features) or fingerprint(task, a) != result["version"]:
        raise ValueError("Delay model fingerprint or feature mismatch")
    mean, scale, coef = [np.asarray(a[k], float) for k in ("mean", "scale", "coefficients")]
    if (
        any(x.shape != (len(features),) or not np.isfinite(x).all() for x in (mean, scale, coef))
        or (scale <= 0).any()
        or not np.isfinite(a["intercept"])
    ):
        raise ValueError("Invalid delay model parameters")

    def probability(rows):
        x = rows[features].to_numpy(float)
        return expit(a["intercept"] + ((np.where(np.isfinite(x), x, mean) - mean) / scale) @ coef)

    return probability


def selected_delays(conn, day, base):
    if not active() or not hasattr(base, "sup_feats"):
        return base
    specs = conn.execute(
        text("""SELECT DISTINCT ON (task) task,result FROM serving.delay_evaluations
        WHERE effective_from<=:day AND result->>'decision' IN ('promote','rollback')
        ORDER BY task,as_of_date DESC"""),
        dict(day=day),
    )
    model = copy(base)
    model.provenance = dict(base.provenance)
    for task, result in specs:
        if result["decision"] == "promote":
            attr, method = TASKS[task]
            setattr(model, method, predictor(task, result, getattr(base, attr)))
            model.provenance[task] = dict(
                model_version=result["version"], model_identity="continuous_logistic_regression", parameters=result["artifact"]
            )
    return model


def compare(frame, task, day, base, current):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler

    attr, method = TASKS[task]
    features = list(getattr(base, attr))
    cutoff = pd.Timestamp(day) - pd.Timedelta(days=15 if task == "supplier" else 31)
    # Split shipment outcomes by completion and purge journeys started before the test boundary.
    first = cutoff - pd.Timedelta(days=13 if task == "supplier" else 27)
    if task == "shipment":
        train = frame[frame.actual_arrival < first]
        test = frame[frame.as_of_date.between(first, cutoff)]
    else:
        train = frame[frame.as_of_date < first - pd.Timedelta(days=14)]
        test = frame[frame.as_of_date.between(first, cutoff)]
    result = dict(
        decision="retain",
        reason="Insufficient completed examples of each outcome",
        train_rows=len(train),
        test_rows=len(test),
        test_from=str(first.date()),
        test_through=str(cutoff.date()),
        positives=int(test.actual.sum()),
        incumbent=current.provenance[task]["model_version"],
    )
    if (
        len(train) < 500
        or len(test) < 50
        or any(min(int(t.actual.sum()), len(t) - int(t.actual.sum())) < 10 for t in (train, test))
    ):
        return result
    x = train[features].to_numpy(float)
    x = np.where(np.isfinite(x), x, np.nan)
    x = pd.DataFrame(x)
    x = x.fillna(x.mean()).fillna(0).to_numpy()
    scaler = StandardScaler().fit(x)
    clf = LogisticRegression(max_iter=600).fit(scaler.transform(x), train.actual)
    a = dict(
        features=features,
        mean=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        coefficients=clf.coef_[0].tolist(),
        intercept=float(clf.intercept_[0]),
        trained_through=str(train.as_of_date.max().date()),
    )
    result.update(artifact=a, version=fingerprint(task, a))

    def error(fn):
        p = np.asarray(fn(test))
        if task == "shipment":
            d = test.overdue_days_asof.to_numpy()
            p = np.where(d >= 3, np.maximum(p, 0.75 + 0.25 * np.minimum(1, d / 10)), p)
        if not np.isfinite(p).all() or (p < 0).any() or (p > 1).any():
            raise ValueError("Invalid delay probability")
        return float(np.mean((p - test.actual.to_numpy()) ** 2))

    original, incumbent, new = map(error, [getattr(base, method), getattr(current, method), predictor(task, result, features)])
    result.update(original_brier=original, current_brier=incumbent, candidate_brier=new, reason="No qualifying improvement")
    if new <= min(original, incumbent) - 0.001:
        result.update(decision="promote", reason="Lower probability error than both alternatives")
    elif original <= incumbent - 0.001:
        result.update(decision="rollback", reason="Packaged model beat the active model")
    return result


def evaluate_delays(engine, day):
    from supplypulse.streaming.processing import models

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as c:
        recent = set(c.scalars(text("SELECT task FROM serving.delay_evaluations WHERE as_of_date>:day-14"), dict(day=day)))
        if recent == set(TASKS):
            return
        base = models()
        current = selected_delays(c, day, base)
        results = {task: compare(outcomes(c, task, day), task, day, base, current) for task in TASKS if task not in recent}
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
        start = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily")) + timedelta(days=1)
        for task, result in results.items():
            c.execute(
                text("""INSERT INTO serving.delay_evaluations(task,as_of_date,effective_from,result)
                VALUES (:task,:day,:start,CAST(:result AS jsonb)) ON CONFLICT DO NOTHING"""),
                dict(task=task, day=day, start=start, result=json.dumps(result, allow_nan=False)),
            )
            if result["decision"] == "promote":
                c.execute(
                    text("""INSERT INTO serving.model_score_provenance(model_version,metadata)
                    VALUES (:v,cast(:m AS jsonb)) ON CONFLICT DO NOTHING"""),
                    dict(
                        v=result["version"],
                        m=json.dumps(
                            dict(
                                model_version=result["version"],
                                model_identity="continuous_logistic_regression",
                                parameters=result["artifact"],
                            )
                        ),
                    ),
                )
