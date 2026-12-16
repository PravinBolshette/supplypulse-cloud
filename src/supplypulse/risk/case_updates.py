"""Event-driven case follow-up. All writes share the scoring transaction."""

import json

from sqlalchemy import text

from supplypulse.risk.alerts import AlertParams
from supplypulse.risk.generate import supplier_alert_params


def setup(c):
    if c.scalar(text("SELECT to_regclass('serving.case_updates')")):
        return
    c.execute(text("SELECT pg_advisory_xact_lock(7823512)"))
    c.execute(
        text("""CREATE TABLE IF NOT EXISTS serving.case_updates(
       id bigserial PRIMARY KEY, alert_id bigint NOT NULL REFERENCES serving.alerts ON DELETE CASCADE,
       created timestamptz NOT NULL DEFAULT clock_timestamp(), day date NOT NULL,
       kind text NOT NULL, message text NOT NULL, recipients text[] NOT NULL, seen text[] NOT NULL DEFAULT '{}');
       CREATE TABLE IF NOT EXISTS serving.case_watch(
       alert_id bigint NOT NULL REFERENCES serving.alerts ON DELETE CASCADE, item text NOT NULL,
       snapshot jsonb NOT NULL, PRIMARY KEY(alert_id,item))""")
    )


def notify(c, aid, day, kind, message, extra=None):
    c.execute(
        text("""INSERT INTO serving.case_updates(alert_id,day,kind,message,recipients)
        SELECT alert_id,:day,:kind,:message,array_remove(ARRAY[assigned_owner,:extra]::text[] ||
          ARRAY(SELECT submitted_by FROM serving.mitigation_proposals WHERE alert_id=:aid)
          || ARRAY(SELECT recorded_by FROM serving.delivery_promises WHERE alert_id=:aid),NULL)
        FROM serving.alerts WHERE alert_id=:aid"""),
        dict(aid=aid, day=day, kind=kind, message=message, extra=extra),
    )


def previous(c, aid, item, snapshot):
    params = dict(a=aid, k=item, s=json.dumps(snapshot))
    old = c.scalar(text("SELECT snapshot FROM serving.case_watch WHERE alert_id=:a AND item=:k"), params)
    if old != snapshot:
        c.execute(
            text("""INSERT INTO serving.case_watch VALUES(:a,:k,cast(:s AS jsonb))
              ON CONFLICT(alert_id,item) DO UPDATE SET snapshot=excluded.snapshot"""),
            params,
        )
    return old


def promise_status(promised, received, on_time, due, day):
    if received is None or on_time is None:
        return "Verify receipt quantity"
    if on_time >= promised:
        return "Fulfilled on time"
    if received >= promised:
        return "Fulfilled late"
    if day > due:
        return "Overdue" if received else "Commitment missed"
    return "Partially delivered" if received else "Pending"


def commitments(c, day, aid=None):
    query = text("""SELECT p.alert_id,p.order_id,o.supplier_id,p.due_date,p.promised_units,
      CASE WHEN NOT bool_or(s.actual_arrival IS NOT NULL AND s.qty_received IS NULL)
        THEN coalesce(sum(s.qty_received),0) END received,
      CASE WHEN count(*) FILTER(WHERE s.actual_arrival<=p.due_date AND s.qty_received IS NULL)=0
        THEN coalesce(sum(s.qty_received) FILTER(WHERE s.actual_arrival<=p.due_date),0) END received_by_due
      FROM serving.delivery_promises p JOIN dwh.fact_orders o USING(order_id)
      LEFT JOIN dwh.fact_shipments s ON s.order_id=p.order_id AND s.actual_arrival<=:day
        AND lower(coalesce(s.status,'')) NOT IN ('canceled','cancelled')
      WHERE cast(:aid as bigint) IS NULL OR p.alert_id=:aid
      GROUP BY p.alert_id,p.order_id,o.supplier_id,p.due_date,p.promised_units ORDER BY p.due_date,p.order_id""")
    for r in c.execute(query, dict(day=day, aid=aid)).mappings():
        status = promise_status(r.promised_units, r.received, r.received_by_due, r.due_date, day)
        yield dict(r, status=status, remaining=max(0, r.promised_units - r.received) if r.received is not None else None)


def track_promises(c, day, aid=None):
    for r in commitments(c, day, aid):
        state = [
            r["status"],
            min(int(r["received"]), int(r["promised_units"])) if r["received"] is not None else None,
            int(r["promised_units"]),
            str(r["due_date"]),
        ]
        old = previous(c, r["alert_id"], "order:" + r["order_id"], state)
        if old != state:
            qty = f"{state[1]} of {state[2]} received" if state[1] is not None else "Quantity unconfirmed"
            notify(c, r["alert_id"], day, "commitment", f"{r['order_id']} · {state[0]} · {qty} · due {state[3]}")


def watch(c, day, *, initialize=False):
    setup(c)
    policies = {"component": AlertParams.from_settings(), "supplier": supplier_alert_params()}
    rows = (
        c.execute(
            text("""SELECT a.alert_id,a.entity_type,a.status,a.score original,
        coalesce(r.score,s.score) score,coalesce(r.level,s.level) level,p.revision,p.option_snapshot,
        (SELECT string_agg(sh.order_id||' ('||sh.qty_received||' units)',', ' ORDER BY sh.shipment_id)
         FROM dwh.fact_shipments sh JOIN dwh.fact_orders o USING(order_id)
         WHERE sh.actual_arrival=:d AND sh.qty_received>0 AND sh.status NOT IN ('cancelled','canceled')
          AND ((a.entity_type='component' AND o.component_id=a.entity_id AND o.warehouse_id=a.warehouse_id)
             OR (a.entity_type='supplier' AND o.supplier_id=a.entity_id))) receipts
        FROM serving.alerts a
        LEFT JOIN serving.risk_scores_stockpoint r ON a.entity_type='component' AND r.component_id=a.entity_id
          AND r.warehouse_id=a.warehouse_id AND r.as_of_date=:d
        LEFT JOIN serving.risk_scores_supplier s ON a.entity_type='supplier' AND s.supplier_id=a.entity_id AND s.as_of_date=:d
        LEFT JOIN serving.mitigation_proposals p ON p.alert_id=a.alert_id AND p.decision IS NULL
        WHERE NOT a.is_shadow AND a.entity_type IN ('component','supplier')
        AND (a.status<>'resolved' OR p.revision IS NOT NULL OR EXISTS
        (SELECT 1 FROM serving.case_watch w WHERE w.alert_id=a.alert_id AND w.item='score'
        AND w.snapshot->>'status'<>'resolved'))"""),
            dict(d=day),
        )
        .mappings()
        .all()
    )
    for r in rows:
        if r.score is None:
            continue
        aid = r.alert_id
        score = round(float(r.score), 1)
        policy = policies[r.entity_type]
        low = r.score < policy.clear_score
        current = dict(score=score, level=r.level, status=r.status, low=low, receipts=r.receipts)
        old = previous(c, aid, "score", current)
        if initialize:
            continue
        if not old:
            old = dict(score=round(float(r.original or 0), 1), level=r.level, status="open", low=False)
        receipt = f" · Receipts on {day}: {r.receipts}" if r.receipts else ""
        change = f"Risk {old['score']} → {score} ({r.level})"
        if r.status == "resolved":
            if old["status"] != "resolved":
                auto = c.scalar(
                    text("""SELECT action='auto_resolve' FROM serving.audit_log
                   WHERE alert_id=:a AND action IN ('resolve','auto_resolve') ORDER BY audit_id DESC LIMIT 1"""),
                    dict(a=aid),
                )
                if auto:
                    reason = f"Recovered after {policy.clear_days} days below {policy.clear_score}"
                    earlier = c.scalar(
                        text("""SELECT string_agg(sh.order_id || ' (' || sh.qty_received ||
                        ' units on ' || sh.actual_arrival || ')', ', ' ORDER BY sh.actual_arrival,sh.shipment_id)
                        FROM dwh.fact_shipments sh JOIN dwh.fact_orders o USING(order_id)
                        JOIN serving.alerts a ON a.alert_id=:aid
                        WHERE sh.actual_arrival BETWEEN greatest(a.as_of_date,:day-:days) AND :day
                        AND sh.qty_received>0 AND lower(coalesce(sh.status,'')) NOT IN ('cancelled','canceled')
                        AND ((a.entity_type='component' AND o.component_id=a.entity_id AND o.warehouse_id=a.warehouse_id)
                        OR (a.entity_type='supplier' AND o.supplier_id=a.entity_id))"""),
                        dict(aid=aid, day=day, days=policy.clear_days),
                    )
                    evidence = f" · Recent receipts: {earlier}" if earlier else ""
                    notify(c, aid, day, "resolved", f"{reason} · Current score {score} ({r.level})" + evidence)
        elif old["status"] == "resolved":
            notify(c, aid, day, "reopened", "Reopened because the latest score no longer confirms recovery · " + change + receipt)
        elif old["score"] != score or old.get("low") != low:
            direction = "Improved" if score < old["score"] or (score == old["score"] and low) else "Worsened"
            note = " · Below recovery threshold, awaiting confirmation" if low else ""
            notify(c, aid, day, "risk", direction + " · " + change + note + receipt)
        if r.revision:
            from supplypulse.risk.repricing import current_options

            options = current_options(c, aid)
            offer = next((o for o in options if o["action_type"] == r.option_snapshot["action_type"]), None)
            stale = r.status == "resolved" or offer != r.option_snapshot
            before = previous(c, aid, f"proposal:{r.revision}", stale)
            if stale and not before:
                notify(
                    c,
                    aid,
                    day,
                    "proposal",
                    f"Revision {r.revision} needs review. Approval blocked because the case closed or estimates changed."
                    + receipt,
                )
    if not initialize:
        track_promises(c, day)


def reverse_unconfirmed(c, day):
    """A later same-day score can invalidate an automatic close. Never undo a human close."""
    for kind, table, column in (("component", "stockpoint", "component_id"), ("supplier", "supplier", "supplier_id")):
        wh = "AND a.warehouse_id=r.warehouse_id" if kind == "component" else ""
        c.execute(
            text(f"""WITH reopened AS (
           UPDATE serving.alerts a SET status='open', resolved_at=NULL
           FROM serving.risk_scores_{table} r,serving.audit_log l
           WHERE a.alert_id=l.alert_id AND l.action='auto_resolve' AND a.status='resolved'
             AND a.resolved_at::date=:day AND (l.details->>'as_of')::date=:day
             AND a.entity_type=:kind AND NOT a.is_shadow AND a.entity_id=r.{column} {wh}
             AND r.as_of_date=:day AND r.score>=(l.details->>'clear_score')::float
             AND NOT EXISTS (SELECT 1 FROM serving.audit_log x WHERE x.alert_id=a.alert_id
                    AND x.audit_id>l.audit_id AND x.action IN ('resolve','auto_resolve','auto_reopen'))
             AND NOT EXISTS (SELECT 1 FROM serving.alerts b WHERE b.entity_type=a.entity_type
                    AND b.entity_id=a.entity_id AND b.warehouse_id IS NOT DISTINCT FROM a.warehouse_id
                    AND b.as_of_date>a.as_of_date AND NOT b.is_shadow)
           RETURNING a.alert_id)
           INSERT INTO serving.audit_log(user_name,action,alert_id,details)
           SELECT 'system','auto_reopen',alert_id,jsonb_build_object('as_of',cast(:day as date),
           'note','Later same-day evidence invalidated recovery') FROM reopened"""),
            dict(day=day, kind=kind),
        )


def follow_new(c, day):
    # Keep the closed episode and its approvals immutable. Route a fresh episode to its former owner.
    rows = c.execute(
        text("""SELECT n.alert_id,old.alert_id prior,old.assigned_owner
       FROM serving.alerts n JOIN LATERAL (
         SELECT a.alert_id,a.assigned_owner,a.status FROM serving.alerts a
         WHERE a.entity_type=n.entity_type AND a.entity_id=n.entity_id
           AND a.warehouse_id IS NOT DISTINCT FROM n.warehouse_id AND a.as_of_date<n.as_of_date
           AND NOT a.is_shadow ORDER BY a.as_of_date DESC,a.alert_id DESC LIMIT 1
       ) old ON old.status='resolved'
       WHERE n.as_of_date=:d AND NOT n.is_shadow AND n.status='open'
       AND NOT EXISTS(SELECT 1 FROM serving.case_updates WHERE alert_id=n.alert_id AND kind='recurrence')"""),
        dict(d=day),
    )
    for aid, prior, owner in rows:
        if owner and owner != "planner_unassigned":
            c.execute(
                text("""UPDATE serving.alerts SET assigned_owner=:u WHERE alert_id=:a
              AND coalesce(assigned_owner,'') IN ('','planner_unassigned')"""),
                dict(u=owner, a=aid),
            )
        notify(c, aid, day, "recurrence", f"Risk returned after case #{prior}. Review this new alert.", owner)
