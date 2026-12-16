"""Alerts must distinguish the issue date, monitoring, messages and physical receipts."""
from supplypulse.dashboard import app, proposals
from supplypulse.dashboard.action_panel import action_panel


def test_single_day_evidence_uses_calendar_ticks():
    events = [dict(event_time="2026-12-07", signal_type=kind, description="Late", contribution=.2)
              for kind in ("inventory", "late_deliveries")]
    axis = app.fig_evidence({"events": events}).layout.xaxis
    assert axis.tickformat == "%d %b %Y"
    assert [day.isoformat()[:10] for day in axis.tickvals] == ["2026-12-07"]


def test_monitor_only_proposal_keeps_the_original_action():
    option = dict(action_type="accept_risk", title="No costed intervention available",
                  feasibility="baseline", estimated_cost=0, net_savings=0)
    alert = dict(alert_id=1408, prescriptive_action_options=[option, dict(feasibility="unavailable")])
    planner = {"role": "planner", "user": "buyer"}
    assert proposals.panel(alert, {"state": "proposed"}, planner) is None
    alert["assigned_owner"] = "buyer"
    view = proposals.panel(alert, {"state": "proposed"}, planner)
    assert view["proposal-choice"].options == [
        {"label": "Monitor stock and verify receipts · ₹0", "value": "accept_risk"}]
    assert option["title"] == "No costed intervention available"


def test_notifications_and_warehouse_receipts_are_separate():
    panel = action_panel(dict(state="proposed", proposal_version=1),
                         {"deliveries": [dict(channel="email", status="pending", attempts=0, sending_disabled=True)]},
                         True, {"component_id": "CX019", "warehouse_id": "W01"})
    assert "Awaiting manager review" in str(panel)
    assert "Sending is disabled" in str(panel)
    assert "/app/inventory?component_id=CX019&warehouse_id=W01" in str(panel)
