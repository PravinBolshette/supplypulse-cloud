from datetime import date, datetime, timedelta, timezone
from random import Random
from types import SimpleNamespace
from unittest.mock import MagicMock

from supplypulse.streaming import business as b

DAY = date(2026, 12, 15)


def test_demand_is_paced_across_day_and_stable_on_restart():
    points = [(f"C{i}", f"W{i % 9}", i % 7 + 1) for i in range(59)]
    total = sum(k for _, _, k in points)
    timeline = [sum(b.released(DAY, c, w, k, m) for c, w, k in points) for m in range(1440)]
    assert timeline == sorted(timeline)
    assert timeline[0] < total * 0.05
    assert 0.38 * total < timeline[720] < 0.62 * total
    assert timeline[1200] < timeline[1439] == total
    assert timeline[720] == sum(b.released(DAY, c, w, k, 720) for c, w, k in points)
    assert b.released(DAY, "part", "site", 0, 0) == 0
    assert b.released(DAY, "part", "site", 5000, 1440) == 5000


def test_used_allowance_is_never_reset():
    c = MagicMock()
    c.execute.return_value.all.return_value = [
        SimpleNamespace(component_id="A", warehouse_id="W", cap=4, sold=4),
        SimpleNamespace(component_id="B", warehouse_id="W", cap=3, sold=1),
    ]
    assert b.sales_room(c, DAY, "W", 1440) == ([("B", "W", 2)], 2)
    assert b.sales_room(c, DAY, "W", 0) == ([], 2)


def test_shipment_changes_wait_and_preserve_newer_plans():
    c = MagicMock()
    eta = DAY + timedelta(days=4)
    row = dict(
        shipment_id="S",
        supplier_id="V",
        order_id="PO",
        component_id="C",
        warehouse_id="W",
        promised_arrival=eta,
        promised_date=DAY,
        status="delayed",
        source_updated_at="rev",
        last_event=dict(kind="delay", eta=str(eta)),
        touched=datetime.now(timezone.utc),
    )
    c.execute.return_value.mappings.return_value.all.return_value = [row]

    def choose():
        return b.shipment_choice(c, DAY, b.Settings(reliability=100), Random(1), 1439)

    assert choose() is None
    row["touched"] -= timedelta(minutes=31)
    assert choose()["eta"] == str(eta - timedelta(days=1))
    row["promised_arrival"] = DAY + timedelta(days=2)
    assert choose() is None
    row.update(promised_arrival=DAY, last_event=dict(kind="receipt", partial=True))
    assert choose()["partial"] is False
    row["last_event"] = dict(kind="receipt", partial=False)
    assert choose() is None


def test_polls_do_not_force_late_delivery():
    c = MagicMock()
    row = dict(
        shipment_id="S",
        supplier_id="V",
        order_id="PO",
        component_id="C",
        warehouse_id="W",
        promised_arrival=DAY + timedelta(days=1),
        promised_date=DAY,
        last_event=None,
    )
    c.execute.return_value.mappings.return_value.all.return_value = [row]
    cfg = b.Settings(reliability=100, disruption=0)
    assert all(b.shipment_choice(c, DAY, cfg, Random(i), 1439) is None for i in range(20))
    assert b.shipment_choice(c, DAY, b.Settings(disruption=100), Random(1), 1439)["kind"] == "delay"
    row["promised_arrival"] = DAY
    assert b.shipment_choice(c, DAY, cfg, Random(2), 1439)["kind"] == "receipt"


def test_batched_events_respect_scope_limits_and_do_not_repeat(monkeypatch):
    monkeypatch.setattr(b, "shipment_choice", lambda *args: None)
    monkeypatch.setattr(b, "sales_room", lambda c, d, w, m: ([(str(i), w, 3) for i in range(6)], 18))
    for intensity, n in (("light", 1), ("normal", 3), ("busy", 5)):
        commands = list(b.batch(MagicMock(), DAY, b.Settings(warehouse="W03", intensity=intensity), Random(2)))
        assert len(commands) == len({p["component_id"] for p in commands}) == n
        assert all(p["warehouse_id"] == "W03" and 0 < p["units"] <= 3 for p in commands)
        assert all(p["rush"] == (intensity != "light") for p in commands)


def test_urgent_cover_only_shortens_current_component_streak():
    import pandas as pd

    from supplypulse.risk.alerts import AlertParams, detect_alerts

    p = AlertParams(65, 50, 2, 5, 2)
    base = dict(component_id="CX", warehouse_id="W01", as_of_date=pd.Timestamp(DAY), score=78, level="critical",
                n_signals=2, signals="inventory,ml", criticality="A", on_hand=1, avg_daily_usage=5, cover_days=.2)
    df = pd.DataFrame([base, dict(base, warehouse_id="W02", n_signals=1),
                       dict(base, warehouse_id="W03", cover_days=2, on_hand=10),
                       dict(base, warehouse_id="W04", level="high", score=71)])
    assert detect_alerts(df, p).empty
    assert detect_alerts(df, p, emergency_day=DAY + timedelta(days=1)).empty
    urgent = detect_alerts(df, p, emergency_day=DAY)
    assert urgent.warehouse_id.tolist() == ["W01"]
    assert urgent.signals.iloc[0].endswith("emergency_cover")
    tomorrow = df.assign(as_of_date=pd.Timestamp(DAY + timedelta(days=1)))
    replay = detect_alerts(pd.concat([df, tomorrow]), p, emergency_day=DAY)
    assert sorted(replay.warehouse_id) == ["W01", "W03", "W04"]


def test_activity_shows_before_and_after_and_links_to_inventory():
    from supplypulse.dashboard.overview import activity_feed

    item = dict(touched="2026-12-16T04:00:00+00:00", kind="receipt", component_id="CX", warehouse_id="W05",
                changes={"before": [93, 67.17], "after": [174, 30.49]})
    view = str(activity_feed({"events": [item]}))
    assert "93 → 174" in view and "67.2 → 30.5" in view
    assert "warehouse_id=W05" in view and "component_id=CX" in view
    assert "unavailable" in str(activity_feed({"_error": "offline"}))
