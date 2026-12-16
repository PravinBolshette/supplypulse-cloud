# SupplyPulse integration check, 14 December 2026

The final run passed 435 tests with no failures or skips and 347 warnings. Ruff passed. The tests used temporary PostgreSQL 15 databases, synthetic company records and the project's raw benchmarks. The [run evidence](integration_check_2026-12-14.json) includes Airflow task times, feed dates, test counts and model checksums.

## Scheduled processing and live data

Airflow 2.8.1 ran the three scheduled workflows through its scheduler and LocalExecutor. The simulation workflow has a manual trigger. All 20 tasks succeeded on their first attempt.

| Workflow | Trigger | Tasks | Result |
| --- | --- | ---: | --- |
| Daily pipeline | Scheduled | 15 | Ingestion, quality checks, features, forecasts, scores, alerts and briefing finished |
| Weekly retraining | Scheduled | 1 | A new candidate was saved |
| Monthly benchmark import | Scheduled | 2 | 96,470 Olist and 180,519 DataCo rows |
| Disruption simulation | Manual | 2 | Advanced the operating date from 31 October to 1 November 2026 and refreshed dependent results |

After simulation, inventory, demand, supplier and stockpoint features, both sets of risk scores and forecasts agreed on 1 November. The scheduled test used a small generated portfolio. It covered one execution per workflow. Email delivery, SLA notifications and multi-day reliability were outside this run.

The continuous connector test used a separate expanded sample with 61 suppliers and nine warehouses. All seven sources returned data in the same final refresh. Observation dates differ because each provider publishes on its own schedule.

| Source | Latest observation | Records in latest refresh |
| --- | --- | ---: |
| Open-Meteo | 13 Dec 2026 | 70 locations |
| IMF PortWatch ports | 4 Dec 2026 | 10 ports |
| IMF PortWatch chokepoints | 6 Dec 2026 | 6 waterways |
| World Bank Logistics Performance Index | 31 Dec 2022 | 11 country records |
| New York Fed supply chain pressure index | 30 Nov 2026 | 1 index |
| World Bank commodity prices | 30 Nov 2026 | 3 prices |
| News | 14 Dec 2026 | 11 items for context |

Early requests hit a PortWatch quota and one workbook read failed. The connector now bounds the query dates and batch size, rejects truncated responses, retries a quota response once after 65 seconds and reads the two Excel workbooks one at a time. Some requests to the separate World Bank macroeconomic API timed out. The batch still received 32 macroeconomic records.

The scheduled batch expects a local Pink Sheet file. It reported a warning and imported zero prices without that file. A separate commodity-only test supplied the three live prices as a temporary CSV and verified all three in PostgreSQL. The combined loader reported degraded status on that isolated test because country requests were disabled and it had no macroeconomic watermark. Continuous mode fetches the prices directly.

## Recovered supplier history

The compact October sample contained delivery statistics for seven suppliers but only some of the shipments behind them. A local synthetic ERP backup contained 1,154 completed shipments for these suppliers through 31 October. All 182 overlapping shipment IDs agreed on arrival dates. The [historical CSV](../sql/fixtures/jury_receipts.csv) adds the remaining 972 observations.

| Supplier | S013 | S015 | S026 | S033 | S044 | S047 | S054 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Recovered | 106 | 126 | 199 | 156 | 153 | 84 | 148 |

The regression test rebuilds arrival counts, late percentages and mean delays over 14, 30 and 90 days using only receipts known by each evaluation date. All 644 original supplier-days matched. The expanded database passed all 712 eligible supplier-day checks, with zero incomplete samples and zero mismatches.

Migration 025 checks the original sample's registry marker and checksum. The history is stored separately from orders and inventory. An existing order or shipment takes precedence over an archived record. Supplier calculations and Scenario Lab can use the history. Running the repair again added zero rows.

An upgrade from revision 024 preserved all 198 orders, 198 shipments, five alerts and the sum of 146,373 on-hand units across the historical inventory rows. This sum is a comparison across dates, not the current inventory balance. Replacing the test sample with newly generated data retired the sample marker and left zero archived rows after schema reinitialization.

## Model isolation and replay

Pipeline and command-line training create separate candidates under `data/model_registry/candidates` by default. Full runs write a verified manifest. Partial training leaves an unsealed candidate. Training rejects the reference folder, published releases and existing sealed bundles. Ordinary scoring still follows the active registry. Synthetic case replay loads the shipped models and their supplier rule weights.

Full retraining took 142.2 seconds. The 16 shipped files had identical SHA-256 hashes before and after. With the new stockpoint model selected in a temporary registry, a fresh Rotterdam valve replay still scored **32.67 Medium** on 24 October and **74.84 High** on 31 October. No model was promoted in the user's workspace.

## Applying the upgrade

Use the existing Compose project, environment and database. Rebuild the app images, start PostgreSQL, run `python -m alembic upgrade head` in the rebuilt API service, then restart the services using those images. Skip the sample restore commands on an existing database. The [installation guide](../README.md) shows the commands for the sample project. This check left the user's stopped database untouched.
