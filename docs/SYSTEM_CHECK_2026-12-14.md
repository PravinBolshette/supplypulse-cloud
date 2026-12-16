# SupplyPulse system check · 14 December 2026

The starting commit was `8933c2d`. The final checks include the local corrections described below. Tests used separate PostgreSQL databases, a local Kafka broker, synthetic orders and a test mail service. Dates in the sample describe simulated business days.

## What happens when a delivery arrives

A planner recorded 85 pressure control valves against PO-VALVE-100 in the expanded sample. A manager had the Rotterdam case warehouse open in a separate Chrome session. The manager's Overview changed automatically. The API and the selected alert showed the new risk. Scenario Lab ran again with the same 14-day delay and 800 trials.

| C-VALVE at W-CASE | Before | After |
|---|---:|---:|
| Units on hand | 16 | 101 |
| Units still on order | 500 | 415 |
| Days of stock cover | 1.6 | 10.1 |
| Original score on alert #1356 | 74.8 | 74.8 |
| Current score | 74.8 High | 18.6 Low |
| Estimated impact for this alert | ₹6,90,199 | ₹92,912 |
| High-risk stockpoints at this warehouse | 1 | 0 |
| Warehouse exposure | ₹14,000 | ₹0 |
| Expected units short in the 30-day disruption simulation | 190.664 | 100.996 |

The alert kept its original evidence. Exposure fell to zero because the warehouse had no high-risk stockpoints left. A remaining shortage was still possible over the longer simulation. These are estimates from sample data.

A separate test closed alert #1398 at W01. The viewer could see the result but could not close the alert. The manager had to confirm the action. The count of stockpoints with open alerts dropped from two to one. Two stockpoints remained at risk and exposure stayed at ₹4,41,478.10. Closing a case does not deliver goods.

## Automated checks and version history

- The final local release suite passed 431 tests with zero skips and 360 warnings. It used a freshly generated training database, the packaged reference models in a separate directory and the local raw benchmark data. Ruff and Git whitespace checks passed.
- All 20 Git revisions passed their own 32 API, scoring and industry acceptance checks. That is 640 test executions across revisions. The browser and complete regression results apply to the current code only.
- The original packaged sample had 7 scored suppliers and 10 stockpoints before the valve case was added. The expanded sample had 61 scored suppliers, 59 components and 64 stockpoints at nine warehouses. Both sample APIs returned a scenario comparison for an eligible supplier.

## Browser checks

The four accounts opened 44 permitted page and role combinations. Each account also exercised the history lookup, including an invalid date, an unknown warehouse and a valid warehouse. The three authorized roles retried Scenario Lab after invalid inputs and downloaded Power BI data. Admin queued a briefing job and checked the result after reload. Data Health was rechecked for all roles after the final refresh correction.

| Account | Pages | Pages opened |
|---|---:|---|
| Admin | 13 | Overview, Alerts & Actions, Inventory & Demand, Shipments, Suppliers, Warehouse imports, Orders, Scenario Lab, Executive Scorecard, Data Health, Model Validation, Audit History, Users and Access |
| Manager | 11 | Overview, Alerts & Actions, Inventory & Demand, Shipments, Suppliers, Orders, Scenario Lab, Executive Scorecard, Data Health, Model Validation, Audit History |
| Planner | 11 | Overview, Alerts & Actions, Inventory & Demand, Shipments, Suppliers, Warehouse imports, Orders, Scenario Lab, Executive Scorecard, Data Health, Model Validation |
| Viewer | 9 | Overview, Alerts & Actions, Inventory & Demand, Shipments, Suppliers, Orders, Executive Scorecard, Data Health, Model Validation |

- A planner proposed a mitigation. A manager rejected it with a note. The planner revised it and the manager approved it. Each decision reached the other session. The first automated export attempt waited on a collapsed inbox. With the inbox expanded, the downloads contained 20 page rows and 49 matching rows.
- A test employee requested access, activated an account, used password reset and signed in again. The administrator changed the role and disabled the account. Earlier sessions were revoked. A separate rejected applicant received no account.
- An invalid delivery quantity was refused. A one-unit partial receipt updated the manager's inventory, left 499 units on the order, split shipment history into received and outstanding records, and reduced an existing three-unit supplier commitment to two units due.
- A warehouse import changed C168 at W03 to 17 units in the other session. Repeating the file added and updated zero rows. A previously valid preview became invalid as soon as the operating date advanced.

## Continuous updates and reconciliation

For each snapshot, the check compared inventory and risk pages with PostgreSQL by component and warehouse. It also checked high-risk lists, open alerts, stock cover, supplier counts, exposure and the warehouse sums for order quantities and shipment counts. All four comparisons returned zero differences. The first row includes the test transactions above. The stockpoint alert column counts high-risk stockpoints with an open component alert.

| Simulated day | Points checked | At risk | With open alert | Exposure in INR | Open units | In transit |
|---|---:|---:|---:|---:|---:|---:|
| 2026-10-31 | 64 | 8 | 6 | 815,609.14 | 16,732 | 58 |
| 2026-11-01 | 64 | 3 | 1 | 152,717.25 | 14,786 | 61 |
| 2026-11-02 | 64 | 5 | 1 | 554,356.53 | 14,821 | 72 |
| 2026-11-03 | 64 | 4 | 1 | 172,292.75 | 14,585 | 71 |

With all four roles signed in, the admin advanced the simulation from 2 to 3 November. The planner's simulation retained C-VALVE and recalculated. The viewer saw stock move from 491 to 482 units. The manager saw open order quantity fall from 14,821 to 14,585 units. The Stop confirmation stayed visible after the next refresh.

### Final warehouse comparison on 3 November

| Warehouse | Points checked | At risk | With open alert | Exposure in INR | Open units | In transit |
|---|---:|---:|---:|---:|---:|---:|
| W-CASE | 1 | 0 | 0 | 0.00 | 0 | 0 |
| W01 | 8 | 0 | 0 | 0.00 | 2,783 | 8 |
| W02 | 9 | 1 | 0 | 19,575.50 | 885 | 9 |
| W03 | 9 | 1 | 1 | 70,763.35 | 2,986 | 12 |
| W04 | 8 | 1 | 0 | 9,298.80 | 1,250 | 10 |
| W05 | 7 | 1 | 0 | 72,655.10 | 1,322 | 7 |
| W06 | 7 | 0 | 0 | 0.00 | 1,240 | 5 |
| W07 | 8 | 0 | 0 | 0.00 | 2,687 | 14 |
| W08 | 7 | 0 | 0 | 0.00 | 1,432 | 6 |

## Corrections made locally

1. Scenario Lab previously picked S037 even when it had no usable open delivery. It now checks dated outstanding quantities against current stockpoints, keeps explicit supplier links, labels unavailable options and refreshes availability. If no supplier has a usable delivery, the page can start with a component.
2. A cached scenario snapshot could last ten minutes in sample mode. Each simulation now reads orders, inventory, forecasts and scores from one database snapshot taken for that run.
3. Data Health could clear the Stop confirmation when an update rebuilt the page. It now refreshes the observation and report sections while keeping the controls in place.
4. The historical feature audit previously returned a verified status even when its comparison failed. It now distinguishes matching samples, mismatched values and missing receipt history. An unavailable check is reported as unavailable.

## Limits and remaining evidence

- Seven original suppliers have historical statistics from a larger dataset than the receipts in the compact sample. In this run, 48 of 48 sampled supplier-days in the original sample and 10 of 34 in the expanded sample lacked matching receipt counts. The audit now reports insufficient history. All 48 sampled supplier-days in the generated database matched. Restoring the original underlying receipts would be necessary to independently verify those saved historical aggregates.
- A fresh training run in the reference directory changed the model used by the valve replay and one test failed. The release run kept training output separate, as GitHub CI does. Keep the packaged models for exact reproduction.
- Browser checks covered the listed pages and selected workflows. They do not prove every possible button sequence. The run covered three simulated day changes, with live public downloads disabled. Long-duration operation, sponsor ERP data, production credentials, and an independent rerun of all Airflow schedules were outside this check.

The [follow-up integration check](INTEGRATION_CHECK_2026-12-14.md) covers the recovered history, isolated retraining, live public data and Airflow execution.

### Revisions checked

`241b58d`, `00704d6`, `b5b9d73`, `47227af`, `b18aad9`, `a2e0528`, `dcee5a9`, `c195449`, `760672e`, `86a54b2`, `4d2269a`, `ec8361d`, `d500107`, `e6f5ba0`, `b4bd0c8`, `1e77c25`, `d197ed5`, `d249629`, `1fa3434`, `8933c2d`.
