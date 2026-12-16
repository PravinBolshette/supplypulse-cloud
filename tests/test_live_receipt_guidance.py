from datetime import date, timedelta

from supplypulse.dashboard.decision_view import compare_actions
from supplypulse.risk.interventions import Receipt, StockPlan
from supplypulse.risk.prescriptive import calculate_expected_loss, delay_test


def test_delay_test_ignores_overdue_and_undated_supply_and_preserves_plan():
    day = date(2026, 12, 15)
    receipts = (Receipt("A", None, 140, day + timedelta(days=2)),
                Receipt("B", None, 200, day), Receipt("C", None, 300, None))
    plan = StockPlan(day, 30, 10, receipts)
    loss = calculate_expected_loss(.5, 10, 30, 500, "A", plan=StockPlan(day, 30, 10, (Receipt("A", None, 140, day + timedelta(days=9)),)))
    assert delay_test(plan, .5, 500, "A") == dict(next_eta="2026-12-17", units=50, first_day="2026-12-19",
                                                  expected_loss=loss["expected_loss_inr"])
    assert loss["expected_loss_inr"] > 0
    assert plan.shortage().units == 0
    assert delay_test(StockPlan(day, 30, 10, receipts[1:]), .5, 500, "A") is None


def test_historical_rows_ignore_any_cached_delay():
    from supplypulse.dashboard.inbox import delay_for, figures

    row = dict(entity_type="component", status="open", expected_loss=120,
               current=dict(expected_loss=0, delay_test=dict(units=12, expected_loss=450)))
    assert figures(row) == ({}, 0, True)
    assert delay_for(row)["expected_loss"] == 450
    for state in (dict(status="resolved"), dict(is_shadow=True)):
        old = dict(row, **state)
        assert figures(old) == ({}, 120, False)
        assert delay_for(old) == {}
    assert delay_for(dict(row, entity_type="supplier")) == {}


def test_unpriced_options_explained_and_never_selectable():
    alert = dict(alert_id=2, estimate_id="abc", current=dict(
        planning_context=dict(units_at_risk=0),
        delay_test=dict(next_eta="2026-12-17", units=50, first_day="2026-12-19")),
        prescriptive_action_options=[
            dict(title="Air", action_type="air_expedite", feasibility="unavailable", description="No valid quote"),
            dict(title="Monitor", action_type="accept_risk", feasibility="baseline", is_recommended=True,
                 estimated_cost=0, net_savings=0, estimated_saving=0)])
    view = compare_actions(alert, True)
    assert "50 units starting 2026-12-19" in str(view)
    assert "No valid quote" in str(view) and "Arrival unconfirmed" not in str(view)
    assert [o["value"] for o in view.children[-1].options] == ["accept_risk|abc"]
