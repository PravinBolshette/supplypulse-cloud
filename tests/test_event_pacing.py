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
