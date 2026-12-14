"""Checks for automatic updates while different roles are working."""
from types import SimpleNamespace

import pytest
from dash import dcc, html, no_update

from supplypulse.dashboard import app, inbox, planning


def test_exports_follow_operating_day(monkeypatch):
    loaded = dict(rows=[{"alert_id": 1}], as_of_date="2026-11-01", filters={})
    trigger = SimpleNamespace(triggered_id="btn-export-alerts")
    monkeypatch.setattr(app, "callback_context", trigger)
    assert app.export_alerts_csv(1, 0, loaded)[0]["filename"] == "supplypulse_alerts_2026-11-01.csv"
    trigger.triggered_id = "btn-export-all-alerts"
    response = dict(alerts=loaded["rows"], total=1, current_as_of="2026-11-02")
    monkeypatch.setattr(app, "api", lambda _: response)
    assert app.export_alerts_csv(0, 1, loaded)[0]["filename"] == "supplypulse_alerts_2026-11-02.csv"
    monkeypatch.setattr(app, "api", lambda _: dict(tables={}, as_of_date="2026-11-03"))
    assert app.export_powerbi_data(1)[0]["filename"] == "supplypulse_powerbi_2026-11-03.json"


def test_cross_day_export_rejected():
    dates = iter(["2026-11-01", "2026-11-02"])
    with pytest.raises(ValueError, match="operating date"):
        inbox.export_snapshot(lambda _: dict(total=1001, alerts=[], current_as_of=next(dates)), {})


def test_directory_update_protects_edits_and_respects_access(monkeypatch):
    monkeypatch.setattr(app, "_refresh_session_user", lambda: None)
    monkeypatch.setattr(app, "api", lambda _: pytest.fail("must check permission before fetching"))
    assert app.refresh_admin_directory(1, {}, {}, None) == (no_update,) * 3
    monkeypatch.setattr(app, "_refresh_session_user", lambda: {"permissions": ["users.manage"]})
    reqs = dict(requests=[dict(request_id=1, full_name="Applicant", status="pending",
                               requested_role="planner", work_email="user@example.test")])
    existing = dict(user_id=2, role="planner", status="active")
    users = dict(users=[existing, {"user_id": 3}])
    monkeypatch.setattr(app, "api", lambda path: users if path.endswith("/users") else reqs)
    # Unrelated new employees must appear without resetting the selected employee's form.
    assert app.refresh_admin_directory(1, {}, dict(users=[existing]), 2)[:2] == (reqs, users)
    assert app.refresh_admin_directory(2, reqs, {}, None)[:2] == (no_update, users)
    assert app.show_admin_requests(reqs, 1)[1] is no_update
    assert app.show_admin_requests(reqs, 2)[1] == 1
    assert app.show_admin_requests({"requests": []}, 1)[1] is None
    monkeypatch.setattr(app, "api", lambda _: {"_error": "offline"})
    assert "Retrying" in app.refresh_admin_directory(3, {}, {}, None)[2]


def test_employee_edit_tracks_conflict_only_on_selected_role_or_status(monkeypatch):
    monkeypatch.setattr(app, "_refresh_session_user", lambda: {"permissions": ["users.manage"]})
    original = dict(user_id=7, full_name="Planner", role="planner", status="active", work_email="p@example.test")
    users = {"users": [dict(original, last_login_at="2026-11-02")]}
    changes = {}
    monkeypatch.setattr(app, "api", lambda path: users if path.endswith("/users") else {"requests": []})
    monkeypatch.setattr(app, "set_props", changes.__setitem__)
    assert app.update_employee_options(users, 7)[1] is no_update
    app.refresh_admin_directory(1, {}, {"users": [original]}, 7)
    assert not changes
    users["users"][0]["role"] = "viewer"
    assert "access changed" in app.refresh_admin_directory(2, {}, {"users": [original]}, 7)[2]
    assert changes["admin-user-role"] == {"value": "viewer"}


def test_live_receipt_refresh_preserves_draft_for_same_location_only(monkeypatch):
    orders = [dict(order_id="A", shipment_id="S1", outstanding_qty=10, warehouse_id="W1"),
              dict(order_id="B", shipment_id="S2", outstanding_qty=20, warehouse_id="W1")]
    def panel(lots, date):
        risk = dict(component_id="C", planned_receipts=lots, as_of_date=date)
        return html.Div([html.P(date), planning.delivery_form(risk, "W1")])
    changes = {}
    monkeypatch.setattr(planning, "set_props", changes.__setitem__)
    initial, scope = planning.stock_update(panel(orders, "2026-11-01"), None, None)
    selected = initial["delivery-lot"].options[1]["value"]
    updated = panel(orders[::-1], "2026-11-02")
    patch, _ = planning.stock_update(updated, scope, None)
    assert changes["delivery-lot"]["options"][0]["value"] == selected
    assert changes["delivery-context"]["data"]["as_of_date"] == "2026-11-02"
    assert "delivery-units" not in changes
    assert [op["location"] for op in patch.to_plotly_json()["operations"]] == [["props", "children", 0]]
    assert planning.stock_update(updated, scope, {"id": 12})[0] is updated
    assert planning.stock_update(updated, ["C", "W2", None], None)[0] is updated
    assert planning.stock_update(panel([], "2026-11-02"), scope, None)[1] is None


def test_alert_refresh_only_changes_updated_sections(monkeypatch):
    monkeypatch.setattr(app, "continuous_ui", lambda: True)
    monkeypatch.setattr(app, "_get_session_user", lambda: {"permissions": ["alerts.acknowledge"]})
    monkeypatch.setattr(app, "alert_detail", lambda aid, count: html.Div([
        dcc.Store(id="decision-case-id", data=aid), html.P(f"Stock {count}"), dcc.Input(id="note"),
        html.Details([html.Div(str(count), id="promise-results")], id="commitment-editor")]))
    updates = {}
    monkeypatch.setattr(app, "set_props", updates.__setitem__)
    _, previous = app.refresh_detail(1, 10, None)
    patch, _ = app.refresh_detail(1, 12, previous)
    assert updates == {"promise-results": {"children": "12"}}
    assert [op["location"] for op in patch.to_plotly_json()["operations"]] == [["props", "children", 1]]
    assert app.refresh_detail(2, 12, previous)[0]["decision-case-id"].data == 2
