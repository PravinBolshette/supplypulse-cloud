"""Optional continuous integration process for a restored factory database."""

import json
import logging
import os
import select
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pandas as pd
from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.models.common import save_validation
from supplypulse.models.monitoring import MONITORED_FEATURES, calculate_psi, run_model_monitoring
from supplypulse.streaming.briefing import refresh_briefing
from supplypulse.streaming.control import sales_pending
from supplypulse.streaming.erp import active, files
from supplypulse.streaming.public import apply_ready, refresh

log = logging.getLogger("continuous")


def train_stockout(frame, min_rows=500):
    """Train an interpretable challenger. Keep a 14-day embargo before the 14-day holdout."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss
    from sklearn.preprocessing import StandardScaler

    frame = frame.dropna(subset=MONITORED_FEATURES + ["actual", "probability"])
    if frame.empty:
        return None
    end = frame.as_of_date.max()
    holdout = frame[frame.as_of_date > end - pd.Timedelta(days=14)]
    train = frame[frame.as_of_date <= end - pd.Timedelta(days=28)]
    if len(train) < min_rows or len(holdout) < 50 or train.actual.nunique() < 2 or holdout.as_of_date.nunique() < 14:
        return None
    scaler = StandardScaler().fit(train[MONITORED_FEATURES])
    clf = LogisticRegression(max_iter=400).fit(scaler.transform(train[MONITORED_FEATURES]), train.actual)
    pred = clf.predict_proba(scaler.transform(holdout[MONITORED_FEATURES]))[:, 1]
    return dict(
        method="logistic regression",
        features=MONITORED_FEATURES,
        mean=scaler.mean_.tolist(),
        scale=scaler.scale_.tolist(),
        coefficients=clf.coef_[0].tolist(),
        intercept=float(clf.intercept_[0]),
        trained_through=str(train.as_of_date.max().date()),
        test_from=str(holdout.as_of_date.min().date()),
        test_through=str(end.date()),
        train_rows=len(train),
        test_rows=len(holdout),
        candidate_brier=float(brier_score_loss(holdout.actual, pred)),
        current_brier=float(brier_score_loss(holdout.actual, holdout.probability)),
        promoted=False,
    )


def monitor(engine, *, train=True, force=False):
    from supplypulse.models.monitoring import calibration_metrics

    with engine.connect() as c:
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        if not day or (not force and c.scalar(
            text("""SELECT 1 FROM serving.live_training
                WHERE as_of_date=:d AND NOT EXISTS(
                SELECT 1 FROM serving.scoring_runs WHERE scored_at>live_training.created_at)"""),
            dict(d=day),
        )):
            return
        previous = c.scalar(text("SELECT max(as_of_date) FROM serving.live_training WHERE candidate IS NOT NULL"))
        days = c.scalar(
            text("""SELECT count(*) FROM serving.processed_events WHERE event_type='factory.day'
            AND processing_status='processed' AND (details->>'snapshot')::date<=:day"""),
            dict(day=day),
        )
        if not days or sales_pending(c, day):
            return
        # Reconstruct labels from complete subsequent periods only, never today's partial outcome.
        frame = pd.read_sql(
            text("""WITH outcomes AS (
            SELECT component_id, warehouse_id,date AS as_of_date,
                max((on_hand=0)::int) OVER w AS actual,count(*) OVER w AS n
            FROM dwh.fact_inventory_daily WHERE date<=:day
            WINDOW w AS (PARTITION BY component_id,warehouse_id ORDER BY date
                RANGE BETWEEN interval '1 day' FOLLOWING AND interval '14 days' FOLLOWING))
            SELECT f.*, o.actual,r.p_stockout_14d AS probability
            FROM outcomes o JOIN features.stockpoint_daily f USING(component_id,warehouse_id,as_of_date)
            JOIN serving.risk_scores_stockpoint r USING(component_id,warehouse_id,as_of_date)
            WHERE o.n=14 AND o.as_of_date<:day-14 ORDER BY f.as_of_date, f.component_id,f.warehouse_id"""),
            c,
            params=dict(day=day),
            parse_dates=["as_of_date"],
        )
    if days >= 21:
        from supplypulse.streaming.delay_models import evaluate_delays

        evaluate_delays(engine, day)
    report = run_model_monitoring(engine, persist=False)
    if report.get("status") == "error":
        raise RuntimeError("Monitoring failed")
    matured = calibration_metrics(frame[["actual", "probability"]].rename(columns={"actual": "y_stockout_14d"}))
    report["calibration"] = dict(matured, method="simulated_daily_scores_with_complete_followup")
    report["status"] = "measured" if matured["status"] == "measured" else "awaiting_outcomes"
    if report.get("drift_status") == "unavailable":
        sample = pd.read_sql(
            text("""SELECT as_of_date,inv_vs_safety,cover_days,sm_delay_mean_14d,
            sm_late_pct_30d,sm_wx_severe_7d FROM features.stockpoint_daily
            WHERE as_of_date BETWEEN :d-59 AND :d"""),
            engine,
            params=dict(d=day),
            parse_dates=["as_of_date"],
        )
        current = sample.as_of_date > pd.Timestamp(day) - pd.Timedelta(days=30)
        report["trigger_reasons"] = ["Simulation PSI compares the latest 30 days with the previous 30 days."]
        for feature in MONITORED_FEATURES:
            value = calculate_psi(sample.loc[~current, feature].to_numpy(float), sample.loc[current, feature].to_numpy(float))
            flag = (
                "UNKNOWN"
                if value is None
                else ("SIGNIFICANT_DRIFT" if value >= 0.25 else "MODERATE_DRIFT" if value >= 0.1 else "STABLE")
            )
            report["feature_drifts"][feature] = dict(psi=value, status=flag)
            if flag == "SIGNIFICANT_DRIFT":
                report["retrain_recommended"] = True
                report["trigger_reasons"].append(f"Distribution change in {feature}")
        report["drift_status"] = "simulation_windows"
    eligible = train and days >= 21 and (previous is None or (day - previous).days >= (7 if force else 14))
    candidate = train_stockout(frame) if eligible else None
    if candidate:
        from supplypulse.models.score import StockpointModel
        from supplypulse.streaming.champion import evaluate, selected

        base = StockpointModel()
        with engine.connect() as c:
            incumbent = selected(c, day, base)
        evaluate(candidate, frame, day, base, incumbent)
    info = dict(
        days=days,
        eligible=eligible,
        matured_rows=matured["n"],
        brier=matured["brier"],
        drift=report.get("drift_status"),
        drift_flags=report.get("trigger_reasons", []),
    )
    with engine.begin() as c:
        c.execute(text("SELECT pg_advisory_xact_lock(7823462)"))
        # Training can span a day transition. Never change the model for an already scored day.
        newest = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        if candidate:
            candidate["effective_from"] = str(newest + timedelta(days=1))
        report["as_of_date"] = str(day)
        report["model_version"] = c.scalar(
            text("""SELECT model_version FROM serving.risk_scores_stockpoint
            WHERE as_of_date=:day LIMIT 1"""),
            {"day": day},
        )
        c.execute(
            text("""INSERT INTO serving.live_training(as_of_date,report,candidate)
            VALUES (:day,cast(:report AS jsonb),cast(:candidate AS jsonb))
            ON CONFLICT(as_of_date) DO UPDATE SET report=excluded.report,
            candidate=coalesce(live_training.candidate,excluded.candidate), created_at=now()"""),
            dict(day=day, report=json.dumps(info), candidate=json.dumps(candidate) if candidate else None),
        )
    save_validation("model_monitoring", report)


def main():
    if not active():
        raise SystemExit("Requires the isolated continuous factory workspace")
    engine = get_engine()
    with engine.connect() as lock, ThreadPoolExecutor(5) as pool:
        if not lock.scalar(text("SELECT pg_try_advisory_lock(7823464)")) or not lock.scalar(
            text("""
                SELECT EXISTS(SELECT 1 FROM dwh.erp_ingestion_registry WHERE source_system='synthetic_demo_restore'
                    AND entity_type='demo_snapshot' AND status='SUCCESS')""")
        ):
            raise SystemExit("Restore a dedicated simulation and start only one integration process")
        lock.execute(text("LISTEN supplypulse_changed"))
        lock.commit()
        listener = lock.connection.driver_connection
        pending = {}
        next_scan = 0
        while True:
            lock.execute(text("SELECT 1"))
            lock.commit()
            scheduled = os.getenv("AIRFLOW_MANAGED") == "true" and os.getenv("OPERATING_MODE") == "real"
            jobs = [apply_ready, refresh_briefing] if scheduled else [apply_ready, monitor, refresh_briefing]
            if time.monotonic() >= next_scan:
                next_scan = time.monotonic() + 10
                if os.getenv("OPERATING_MODE", "real") == "real":
                    jobs.append(files)
                if not scheduled and os.getenv("PUBLIC_SYNC") == "true":
                    jobs.append(refresh)
            for job in jobs:
                task = pending.get(job)
                if task is not None:
                    if not task.done():
                        continue
                    try:
                        task.result()
                    except Exception:
                        log.exception("Retrying %s", job.__name__)
                pending[job] = pool.submit(job, engine)
            # A feed can finish while another download is still in progress.
            # Wake on commit, with a short recovery scan after a missed signal.
            if listener.notifies or select.select([listener], [], [], 2)[0]:
                listener.poll()
                listener.notifies.clear()


if __name__ == "__main__":
    main()
