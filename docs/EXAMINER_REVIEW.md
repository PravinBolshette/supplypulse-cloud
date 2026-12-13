# SupplyPulse examiner review

13 December 2026 · Original revision `b4bd0c8` and follow-up changes · Synthetic operating date 31 October 2026

## Follow-up verification

Both issues below were addressed in the local application. Browser tests used separate accounts and disposable database copies. Timing samples are local observations and will vary by machine and load.

| Repeat test | Result |
| --- | --- |
| Leave Overview open as a viewer, planner, manager and admin. Acknowledge #1352 at W08 from another session. Repeat with #1354 at W06 and #1351 at W02. | Every role saw the counts and expanded table update without a page reload in roughly 2–12 seconds. Checks run on a 10-second timer and avoid overlapping requests. The filter stayed selected, including a warehouse choice awaiting Apply. |
| Stop the test API, then restart it while W06 is open. | Overview kept the last figures, showed the retry warning and recovered automatically with W06 still selected. |
| Resolve the acknowledged W06 alert without changing the number of open cases. | The expanded row changed to resolved while all four totals stayed unchanged. |
| Receive 85 units at W-CASE while a viewer uses a different API server. | The viewer saw 10.1 days of cover, a lower score and ₹0 exposure automatically. W01 stayed unchanged. |
| Switch through all nine warehouses on the rebuilt image. | The three counts and the number of rows in the expanded table matched the API for each location. |
| Open Model Validation after starting a fresh API worker. | A dated preview appeared in 1.0–2.6 seconds. The full PortWatch and Olist results replaced it after roughly 16–19 seconds. All four roles could see the calculated charts and seller rows. |
| Reopen Model Validation with unchanged source files. | Full reports appeared in about one second. File changes invalidate the previous calculation. Separate API workers calculate their own results. |

The database-backed suite passed 363 tests with 55 warnings and 67.61% coverage. After a final adjustment to stop a failed poll early, 49 focused tests passed with one warning. Ruff passed and the local API, worker and dashboard images were rebuilt.

## Original findings before the fixes

The main workflows passed in the test environment. A planner can demonstrate an alert, get a manager's decision and record a real change in the simulated stock balance. Two issues matter when presenting with multiple users.

1. **An open Overview can show an old count.** In separate Chrome sessions, a planner acknowledged #1352 while a viewer watched W08. The API returned zero open high-risk stockpoints immediately. The viewer still saw one after 16 seconds. **Apply and refresh** changed it to zero. The one high-risk stockpoint and ₹1.9 lakh exposure correctly remained. Refresh Overview after another user's action. For product use, add an update notification or automatically refresh the cards and linked lists together while preserving the warehouse selection.
2. **Model Validation was slow.** The page took roughly 18–26 seconds across the browser checks. A separate timing sample measured 21.7 seconds for the historical backtest and 5.0 seconds for the Olist benchmark. These calls read historical files and run sequentially when streaming is enabled. Consider reusing benchmark results keyed to the source file versions, while keeping operational inventory and alert reads fresh.

## Who could do what

| User | Pages opened | Checks and results |
| --- | ---: | --- |
| Viewer | 9 | Read reports and inventory. Saw simulated events arrive in Data Health. Could not claim or acknowledge an alert, manage users, trigger a pipeline or start the simulator. |
| Planner | 11 | Claimed an alert, saved a review, proposed and revised a mitigation, assigned and started work, recorded receipts, imported files, ran a scenario and downloaded a readable Power BI JSON export. |
| Manager | 11 | Rejected a proposal, approved its revision, verified completion and accessed Audit History. Could not take an already claimed case, manage accounts or start the simulator. |
| Administrator | 13 | Approved and rejected account requests, changed a user's role, disabled the account, started and stopped the simulator, queued a successful briefing refresh and inspected the audit trail. |
| Service account | API only | Automated permission tests allowed data quality, monitoring and pipeline reads and denied business data endpoints. |

The browser checks also covered account activation, a saved link after login, sign-out and password reset. The old password failed after reset. Role changes and disabling an account invalidated the existing session. The disabled user could not sign in again.

## What changed after each action

### Manager approval and implementation

On C167 at W02, the planner submitted proposal #1351. The manager rejected revision 1 with a reason. The planner resubmitted and the manager approved revision 2. The planner saw the decision and the manager's pending queue cleared. Both revisions remained in PostgreSQL.

The planner recorded a confirmed risk, assigned an owner and started work with a workflow reference. Only the manager or administrator could verify completion. The planner saw the manager's recorded result. The alert remained open because verifying work and closing an alert are separate actions. Assigning the work also changed the alert owner.

### Stock delivery and risk

On C-VALVE at W-CASE, an oversized receipt was rejected. The planner then received 85 units against PO-VALVE-100. The order and shipment pages agreed on 500 ordered, 85 received and 415 remaining.

| Measure | Before | After 85 units |
| --- | ---: | ---: |
| Stock on hand | 16 | 101 |
| Days of supply | 1.6 | 10.1 |
| Risk score | 74.8 High | 18.6 Low |
| W-CASE high-risk stockpoints | 1 | 0 |
| W-CASE estimated exposure | ₹14,000 | ₹0 |
| All high-risk stockpoints | 12 | 11 |
| All-warehouse estimated exposure | ₹30,68,092 | ₹30,54,092 |

The original score stayed visible in #1356. With 101 units and 10 units of daily usage, there was still a projected 39-unit shortfall over 14 days. Current estimated impact was ₹92,912. The Overview exposure card includes only high or critical stockpoints, so a low-risk item can show a possible shortage while contributing ₹0 to that card.

The other eight warehouses kept their stockpoint counts, open counts and exposure in this comparison. A new supplier alert for S-VALVE (#1400) offset the drop in the component count in the combined API alert total. The Overview card counts stockpoints with open alerts separately from supplier alerts.

Later, two sessions opened the same 415-unit balance. The first completed the receipt. The other attempted the same receipt using its old screen and received HTTP 409. The database showed 500 received, zero outstanding and 516 on hand. The second session showed 516 after reloading. No double counting occurred.

### Closing an alert versus changing stock

At W01 the planner acknowledged, snoozed and resolved C246 alert #1355. The open count fell from two to one on acknowledgement. Exposure stayed at ₹4,41,478 through all three actions. The audit log recorded each step.

A later simulated inventory count set C246 to 46 units. The score changed from 68.2 to 22.5 and W01 exposure fell to ₹3,12,823. Inventory & Demand displayed the new quantity and score. The resolved alert stayed resolved.

### All warehouses

This comparison was taken after the four simulated events and the W08 acknowledgement. Figures describe the test copy at that moment. The three counts on each warehouse's Overview matched the API, and each nonempty risk drilldown had the expected number of rows.

| Warehouse | Stockpoints scored | At risk | At risk with an open alert | Suppliers needing review | Exposure, rounded INR |
| --- | ---: | ---: | ---: | ---: | ---: |
| W01 | 8 | 1 | 1 | 1 | 3,12,823 |
| W02 | 9 | 1 | 1 | 0 | 96,883 |
| W03 | 9 | 2 | 0 | 2 | 11,66,097 |
| W04 | 8 | 1 | 0 | 1 | 2,24,063 |
| W05 | 7 | 1 | 1 | 0 | 1,63,139 |
| W06 | 7 | 1 | 1 | 0 | 90,228 |
| W07 | 8 | 2 | 1 | 1 | 6,79,162 |
| W08 | 7 | 1 | 0 | 1 | 1,93,042 |
| W-CASE | 1 | 0 | 0 | 1 | 0 |
| **Total** | **64** | **10** | **5** | **Count distinct suppliers** | **29,25,437** |

All 61 linked suppliers had scores. A supplier can serve several warehouses. The whole portfolio counted five open high-risk stockpoints and four open high-risk supplier alerts, giving nine actionable alerts in the API. The exposure total matched the sum of the unrounded warehouse values.

### Imports and live updates

- A malformed purchase order file could not be saved. Reimporting a valid order or shipment added zero duplicate rows. A 100-unit commitment showed 60 received and 40 still due after the partial receipt import.
- Kafka processed one inventory count, one demand update, one shipment delay and one supplier disruption. The viewer saw all four through automatic polling. There were zero failed events and zero consumer lag at the check. Demand changed CX039 at W03 from 2.9 to 7.0. Two events left their stockpoint scores unchanged.
- The separate test broker initially failed to start with an incomplete configuration. After starting it in single-node mode, both stream workers connected. The admin's briefing job and the delivery refresh completed successfully.

## Test scope and limits

- Used isolated PostgreSQL copies, a local API, Dash dashboard, worker, Kafka and headless Chrome with separate role sessions. Used SQL to cross-check alerts, proposals, receipts, audit history and event records.
- Ruff passed. The database-backed pytest suite passed 357 tests with 55 warnings and 67.43% code coverage. No HTTP 5xx errors were found in the test API or dashboard logs.
- Checked 44 role and page combinations across 13 distinct pages. The planner sweep exercised 27 representative internal links, 73 table filters and 73 sort controls, plus a narrow-screen menu and logout. Slow Model Validation checks passed with a longer wait.
- This review sampled workflows and controls. It did not exercise every possible input, user combination, browser or concurrent load. It did not rerun scheduled Airflow jobs, send external notifications, connect to a sponsor ERP or validate savings with company records. The findings apply to this test configuration and dataset.
