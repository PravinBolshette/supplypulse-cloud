"""A supplier selection and a validation result must reflect the available evidence."""

from types import SimpleNamespace

import pandas as pd
import pytest

from supplypulse import validate
from supplypulse.api import main
from supplypulse.dashboard import app


def test_health_refresh_preserves_commands_and_downloads(monkeypatch):
    updates = {}
    monkeypatch.setattr(app, "set_props", updates.__setitem__)
    monkeypatch.setattr(app, "api", lambda path: {"demo_scope": {"factory": True}})
    monkeypatch.setattr(app.live, "health", lambda api: "New observation")
    monkeypatch.setattr(app, "continuous_ui", lambda: True)
    monkeypatch.setenv("STREAMING_ENABLED", "true")
    admin = {"permissions": ["pipeline.manage", "powerbi.export"]}
    page = app.page_health(admin)
    for control in ("stream-command", "pipeline-trigger-msg", "download-powerbi-json"):
        assert control in str(page)
    assert app.page_health(admin, refresh_sections=True) is app.no_update
    assert set(updates) == {"health-reports", "health-summary"}
    assert "New observation" in str(updates)
    assert all(control not in str(updates) for control in ("stream-command", "pipeline-trigger-msg", "download-powerbi-json"))


def test_default_simulation_uses_a_scheduled_receipt(monkeypatch):
    orders = pd.DataFrame([
        ("S037", "C1", "W1", None, 2),
        ("S002", "C1", "W2", "2026-11-01", 2),
        ("S003", "C1", "W1", "2026-11-01", 0),
        ("S004", "C1", "W1", "2026-11-01", 3),
    ], columns=["supplier_id", "component_id", "warehouse_id", "promised_date", "outstanding_qty"])
    sd = SimpleNamespace(asof=pd.Timestamp("2026-10-31"), orders=orders,
                         inv=pd.DataFrame(index=pd.MultiIndex.from_tuples([("C1", "W1")])))
    monkeypatch.setattr(main, "scenario_data", lambda: sd)
    monkeypatch.setattr(app, "api", lambda path: main.scenario_suppliers() if path.endswith("scenarios/suppliers") else {})
    monkeypatch.setattr(app, "portfolio_rows", lambda kind: {
        "suppliers": [{"supplier_id": s} for s in orders.supplier_id],
        "components": [{"component_id": "C1"}],
    })

    def widgets(**selection):
        page = app.page_scenario({"permissions": ["scenarios.run"], "selection": selection})
        return {w.id: w for w in page._traverse() if isinstance(getattr(w, "id", None), str)}

    assert main.scenario_suppliers()["supplier_ids"] == ["S004"]
    assert widgets()["sc-sup"].value == "S004"
    assert widgets(supplier_id="S037")["sc-sup"].value == "S037"
    options = widgets()["sc-sup"].options
    assert app.refresh_scenario_suppliers({"version": 1}, options) is app.no_update
    sd.orders = orders.iloc[:0]
    changed = app.refresh_scenario_suppliers({"version": 2}, options)
    assert all("No dated open receipts" in opt["label"] for opt in changed)
    sd.orders = orders
    assert app.refresh_scenario_suppliers({"version": 3}, changed) == options
    sd.orders = orders.iloc[:0]
    fallback = widgets()
    assert fallback["sc-scope"].value == "component"
    assert fallback["sc-comp"].value == "C1"


@pytest.mark.parametrize("count,late,expected", [
    (3, 100, "SAMPLED_FEATURES_MATCH"),
    (4, 100, "INSUFFICIENT_HISTORY"),
    (3, 0, "FEATURE_MISMATCH"),
    (0, 0, "INSUFFICIENT_HISTORY"),
])
def test_evidence_required_for_temporal_audit(monkeypatch, count, late, expected):
    day = pd.Timestamp("2026-10-31")
    features = pd.DataFrame([dict(supplier_id="S1", category="A", region="R", as_of_date=day,
                                  delay_mean_14d=2, late_pct_30d=late, n_arrivals_30d=count)])
    shipments = pd.DataFrame(dict(supplier_id=["S1"] * 4, delay_days=[2, 2, 2, 0],
                                   actual_arrival=pd.date_range(day - pd.Timedelta(days=2), periods=4)))
    rows = iter([features if count else features.iloc[:0], shipments])
    monkeypatch.setattr(validate, "_rs", lambda *args, **kwargs: next(rows))
    audit = validate.leakage_check(None)
    assert audit["temporal_leakage_status"] == expected
    assert audit["passed"] == (expected == "SAMPLED_FEATURES_MATCH")
