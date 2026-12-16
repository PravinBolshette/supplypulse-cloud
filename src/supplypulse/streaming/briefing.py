"""Reconcile the local portfolio briefing with one committed snapshot."""

import json
from contextlib import nullcontext

import pandas as pd
from sqlalchemy import text

from supplypulse.api.overview import overview_metrics
from supplypulse.streaming.control import sales_pending


def render(f):
    value = f["demand_value_14d_at_high_risk_stockpoints"]
    lines = [
        f"All warehouses on {f['as_of_date']} · Open alerts {f['open_alerts']} · "
        f"Currently high or critical {f['actionable_alerts']}",
        f"{f['high_risk_stockpoints']} of {f['stockpoints_total']} stockpoints are high or critical. "
        f"{f['stockpoints_with_open_alerts']} of these have open alerts.",
        f"Estimated exposure over 14 days is ₹{value:,.0f}." if value is not None else "Exposure is unavailable.",
        f"Linked suppliers needing review · {f['high_risk_suppliers']}",
    ]
    for item in f["priorities"]:
        cover = item["cover_days"]
        stock = f"{cover:.1f} days of cover" if cover is not None else "cover unavailable"
        lines.append(
            f"- {item['component_id']} at {item['warehouse_id']} has a {item['level']} risk score "
            f"of {item['score']:.1f} with {stock}."
        )
    return "\n\n".join(lines)


def refresh_briefing(engine, *, save=True, transaction=None):
    """Use the writer's snapshot when publishing scores, or reconcile independently."""
    own = transaction is None
    context = engine.connect().execution_options(isolation_level="REPEATABLE READ") if own else nullcontext(transaction)
    with context as c, (c.begin() if own else nullcontext()):
        if own and not c.scalar(text("SELECT pg_try_advisory_xact_lock(7823465)")):
            return None
        if not own:
            c.execute(text("SELECT pg_advisory_xact_lock(7823465)"))
        day = c.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))
        if not day or sales_pending(c, day):
            return None

        def query(sql, **params):
            return pd.read_sql(text(sql), c, params=params)

        overview = overview_metrics(query, lambda df: df.to_dict("records"), day, None)
        if (
            overview["stockpoints_total"] != overview["stockpoints_scored"]
            or overview["high_risk_stockpoints"] is None
            or overview["high_risk_suppliers"] is None
        ):
            return None
        facts = {
            key: overview[key]
            for key in (
                "as_of_date",
                "open_alerts",
                "actionable_alerts",
                "high_risk_stockpoints",
                "stockpoints_total",
                "stockpoints_with_open_alerts",
                "high_risk_suppliers",
                "demand_value_14d_at_high_risk_stockpoints",
            )
        }
        facts["priorities"] = [
            dict(row)
            for row in c.execute(
                text("""
            SELECT component_id,warehouse_id,level,score,cover_days
            FROM serving.risk_scores_stockpoint WHERE as_of_date=:d AND level IN ('critical','high')
            ORDER BY score DESC,component_id,warehouse_id LIMIT 5"""),
                {"d": day},
            ).mappings()
        ]
        result = dict(engine="Automatic portfolio briefing", as_of_date=str(day), summary=render(facts), facts=facts)
        if save:
            c.execute(
                text("""INSERT INTO serving.llm_summaries(as_of_date,engine,summary_text,facts)
                SELECT :day,:engine,:body,cast(:facts AS jsonb)
                WHERE (SELECT facts FROM serving.llm_summaries ORDER BY summary_id DESC LIMIT 1)
                IS DISTINCT FROM cast(:facts AS jsonb)"""),
                dict(day=day, engine=result["engine"], body=result["summary"], facts=json.dumps(facts, allow_nan=False)),
            )
        return result
