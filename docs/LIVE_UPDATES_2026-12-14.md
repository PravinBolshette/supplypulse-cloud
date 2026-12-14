# Same-day and daily update checks

Verified on 14 December 2026 in a disposable continuous factory workspace with PostgreSQL, Kafka, FastAPI, the integration worker and Dash. The test used the expanded synthetic portfolio. See [continuous setup](../CONTINUOUS.md) for the migration and startup sequence.

## What changed for a planner

A delivery now updates the order balance and inventory, recalculates the current portfolio and evaluates alert rules in the same database transaction. Sales and ERP imports use the same scoring path. A failed calculation rolls back the change. The next factory event still calculates a new day. The models make predictions each time. Retraining is separate.

After a commit, signed-in browsers receive a signal and fetch permitted data. Several changes can share one refresh. The original alert evidence remains available for comparison. A saved decision changes the workflow. Only a change to the underlying inputs can change the physical balance.

## Browser observations

Four Chrome sessions ran together with the 6, 10 and 15 second backup timers disabled for the following checks. Times are local measurements from the action to a visible result. They include computation and rendering.

| Change | Observed result | Elapsed across sessions |
| --- | --- | --- |
| Planner received 85 units of C-VALVE at W-CASE | Stock rose from 16 to 101. Risk reached 18.6/100. | 7.1–8.0 s before the evidence lookup improvement |
| Planner received 15 more units | Stock reached 116, cover reached 11.6 days, 400 remained overdue and risk reached 18.3/100. The viewer had no receipt button. | 5.6–6.5 s |
| Kafka advanced 1 November to 2 November | Manager Scenario Lab, viewer Shipments, admin Overview filtered to W01 and planner Inventory at W-CASE showed the new day. | 6.1–7.4 s |
| Planner resolved test alert 1422 through the API | All four Overview pages removed the case. Stockpoints with open alerts fell from 1 to 0. The 3 at-risk stockpoints and ₹12.4 lakh exposure remained unchanged. | 2.0–2.1 s |

The [role browser script](../scripts/check_continuous_roles.cjs) covered 13 administrator, 11 manager, 11 planner and 9 viewer pages. It checks live connection on login, navigation, selected workflows, exports where permitted and sign-out. These checks sample interactions and do not exhaust every control or permission combination.

## Backend observations

* On each of 31 October, 1 November and 2 November 2026, all 64 component and warehouse pairs across 9 warehouses matched the stored inventory and stock cover. Each date had one shared scoring run across 59 components, 61 suppliers, 64 stockpoints and respectively 58, 61 and 71 eligible shipments. Each date retained 1,770 forecast rows and a briefing.
* One batch of sales and one inventory import each covered all nine warehouses. Replaying a sale left inventory unchanged. A viewer write was refused. A separate rollback test with a missing reorder point preserved the missing value and left the original scores intact.
* Controlled observations for ten ports reached all 30 linked suppliers. A same-day correction applied once. A future reading waited for 1 November. The test also covered a news item missing its link.
* A combined port and weather change moved S-VALVE from 51.2 to 41.4 despite lower port traffic. A score blends several inputs and a model prediction. This experiment tested propagation. It cannot establish the effect of either input alone or the model's predictive accuracy.
* The expanded database-backed suite passed 444 tests with 249 warnings. A subsequent focused run, including an additional quota display check, passed 51 tests with 20 warnings. The two runs overlap. Ruff, the offline source scan and Git whitespace checks passed. See [feed and scoring tests](../tests/test_same_day_updates.py) and [editing tests](../tests/test_live_page_updates.py).

## Live editing and external download follow-up

The follow-up used a second disposable database. A one-unit sale reduced the valve balance from 16 to 15. The alert changed from 74.8 High to 75.0 Critical. The planner's quantity and manager's review note kept focus. The commitment fields and two table filters also retained their values. In a second run the planner submitted a nine-unit draft after a sale. Stock rose from 14 to 23, the open balance fell to 491 and the delivery input cleared. The manager's note and commitment draft remained available.

An administrator kept a review note while a second application appeared. A viewer retained a partially typed supplier filter and the planner retained a proposal, confirmation and review note. All 44 role and page checks passed after the first factory event populated daily monitoring.

The live connectors made HTTPS requests on 14 December 2026. Counts below refer to the latest reading per entity from each successful response.

| Feed | Latest observation | Result |
| --- | --- | --- |
| Open-Meteo | 13 December 2026 | 61 suppliers and 9 warehouses |
| World Bank logistics performance | 31 December 2022 | 11 countries after a timeout on the first attempt |
| New York Fed GSCPI | 30 November 2026 | 1 monthly reading |
| World Bank commodity prices | 30 November 2026 | Copper, aluminium and Brent oil |
| News | 14 December 2026 | 8 headlines for investigation |
| IMF PortWatch ports | Unavailable | Provider quota error 429 after retries |
| IMF PortWatch chokepoints | Unavailable | Provider quota error 429 after retries |

The test verified that the October snapshot could not use December downloads. A transaction using the actual eligibility date of 14 December inserted 85 observations. A second application inserted zero. The transaction was rolled back. News remained contextual. The earlier controlled port test covers downstream scoring only. Fresh PortWatch coverage remains unverified.

## Limits

The first run staged public observations. The follow-up invoked the connectors directly and used API sales. Scheduled sales and public polling were disabled during these tests. Download and file scan schedules still govern when data first enters the system. The measured times apply to this local portfolio and four sessions. Drafts are temporary. Switching records or an external change to the same approval or access rights can reset affected controls. Frozen snapshot mode retains its existing receipt and background refresh path.
