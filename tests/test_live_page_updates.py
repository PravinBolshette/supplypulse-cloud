"""Checks for automatic updates while different roles are working."""
from types import SimpleNamespace

import pytest
from dash import no_update

from supplypulse.dashboard import app, inbox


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
    users = dict(users=[{"user_id": 2}])
    monkeypatch.setattr(app, "api", lambda path: users if path.endswith("/users") else reqs)
    assert app.refresh_admin_directory(1, {}, {}, 2)[:2] == (reqs, no_update)
    assert app.refresh_admin_directory(2, reqs, {}, None)[:2] == (no_update, users)
    assert app.show_admin_requests(reqs, 1)[1] is no_update
    assert app.show_admin_requests(reqs, 2)[1] == 1
    assert app.show_admin_requests({"requests": []}, 1)[1] is None
    monkeypatch.setattr(app, "api", lambda _: {"_error": "offline"})
    assert "Retrying" in app.refresh_admin_directory(3, {}, {}, None)[2]
