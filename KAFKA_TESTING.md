# Streaming verification

Use the overlay shell from [setup](KAFKA_SETUP.md). Run only against a dedicated practice database. The smoke test posts synthetic changes.

## Verify a simulated day

In [factory mode](KAFKA_SETUP.md#simulated-factory), pause generation and wait for a listening consumer with zero lag. Run `docker compose exec -T stream-consumer python scripts/check_stream.py`. This sends one day twice and advances the practice database by one date. It checks the new inventory, demand and score for every previous stockpoint against the recorded movements. The administrator's simulator send count excludes these direct test messages. In Data Health, check that the displayed date matches Overview and follow a stockpoint to Inventory & Demand.

## Check connected updates

Use [continuous mode](CONTINUOUS.md) on a separate restored database. The same replay check waits for the sales client when the factory requested a sales batch. It checks one additional demand line per warehouse, caps consumption at available stock and reconciles every balance. Leave the file drop empty during this test.

1. Open Data Health as administrator, Overview as viewer, Inventory & Demand as planner and Alerts & Actions as manager in different browser profiles. Leave an unsaved note with the manager. Start the simulator. Look for a date change, a completed sales reference for that date and an unchanged note. Clear the note and check that the update resumes.
2. Stop the simulator. Wait for the last batch. In Warehouse imports preview one current-day balance from a CSV. Save and confirm the new on-hand value in a second open tab without reloading. Repeat using a single-sheet workbook. A different warehouse holding the same part should retain its own stock.
3. Repeat an authenticated sales request using the same reference. Check that demand increased just once. Try a different quantity with the same reference, a stale date, a negative amount and a second unknown stockpoint in a batch. Check the balance again. A viewer must not be able to submit sales.
4. Compare Data Health observation dates and eligibility against the simulation calendar. A later real-world download must not enter an earlier simulated day. Inspect the latest candidate in Model Validation after sufficient simulated days and complete outcomes.

### Extended checks on 13 December 2026

These checks used a restored continuous workspace and a separate PostgreSQL regression database. The role check used the continuous dashboard with the operating day held steady. See the earlier cross-session run below for changing dates.

| Check | Result |
| --- | --- |
| Regression | 422 tests passed with 56 warnings in 168.70 seconds. Line coverage reached 68.17% against the 55% project threshold. Ruff passed. Thirty new tests cover input boundaries, imports, monitoring, data history, event replay and reconciliation. |
| Browser | All 44 permitted combinations passed in headless Chrome. Each account tried an invalid date, an unknown warehouse and a valid W01 history lookup. The three roles with Scenario Lab access rejected excessive delay, excessive demand reduction and zero bridge lead time, then successfully ran a valid comparison. Three downloads contained all three expected tables. The admin briefing completed and remained visible after reload. |
| Public observations | The extended import returned 6,300 weather records for 70 locations, 900 port records and 540 chokepoint records. The monthly series contained 120 pressure readings and 360 commodity prices. The unchanged retry inserted zero records across all five sources. LPI retained 77 survey observations. News remains limited to recent downloads. |
| Revisions | Earlier imports used different baseline windows. The test archive retained 261 additional versions for ports and 215 for chokepoints. Data Health counts each source, date and entity once and reports additional versions separately. A second Chrome pass matched the five extended sources and their revision counts against PostgreSQL for all four roles. The PortWatch calculation requests 102 preceding readings to support the full shifted baseline for both import lengths. |
| Supplier test | The controlled experiment below activated the selected predictor on its effective day, verified a forced return to the packaged predictor and discarded both changes. No stress-test version remained in the selection table. |

#### Supplier stress experiment

Run the [supplier selection check](CONTINUOUS.md#check-supplier-selection) in the continuous workspace. The script uses seed 37 and 260 simulated days for 61 suppliers. On a given day a supplier can enter or leave a period of poor performance. The probability of a severe delay per receipt is 69% during those periods and 4% otherwise. The feature builder uses observed deliveries through the score date. The outcome looks ahead 14 days and requires at least two arrivals. Non-delivery factors remain constant. The candidate used 9,045 training rows through 2 June 2025.

| Period | Supplier-days | Severe disruption outcomes | Packaged Brier error | Selected Brier error |
| --- | ---: | ---: | ---: | ---: |
| Selection from 17 to 30 June | 831 | 241 | 0.25472 | 0.18429 |
| Later check from 16 July | 2,995 | 735 | 0.21306 | 0.15830 |

A lower Brier error means that the probabilities were closer to the observed outcomes. These overlapping supplier-days come from generated stress periods. They test selection logic and provide no evidence of performance on an employer's orders. The separate factory comparison with zero positives retained its packaged supplier model.

### Recovery and connected workflow checks on 13 December 2026

All tests used synthetic data. The shared PostgreSQL service remained online. A separate PostgreSQL 15 instance received a custom-format dump of the paused factory with 22,508 daily inventory rows. All 78 application table counts and sorted row hashes matched. All 17 sequence values matched. This was a single-database logical restore with the same local owner. Cluster roles, host files and Kafka storage need separate recovery procedures.

| Check | Observed result |
| --- | --- |
| Database outage | A consumer waited with a message queued while its private database stopped. After startup, the consumer applied the day once and rejected a replay as a duplicate. Two days and 128 stockpoint balances reconciled with zero failed events and zero lag. |
| Restart accounting | The duplicate initially used up a second send. After adding the last counted factory date, another forced producer restart left the counter at one for both publishes. Three distinct days completed. A subsequent six-day reconciliation covered 384 balances and the latest briefing. |
| Chrome and API | All 44 permitted role and page combinations passed navigation, 13 for administrator, 11 each for manager and planner, 9 for viewer. Three roles downloaded Power BI JSON. The administrator queued a successful briefing. API checks denied simulator control to the other roles. |
| Cross-session updates | A new day reached the planner stock page and viewer Overview. An unfinished manager note survived. The planner submitted a proposal, the manager rejected it, the planner revised it and the manager approved. The viewer had no editing controls. |
| Planner actions | Tested alert filters, both CSV exports, linked evidence, ownership, acknowledgement, snooze, resolution, bulk acknowledgement, supplier and inventory selectors, and scenario controls. These are specific workflows, not exhaustive coverage of every input and button. |
| Partial delivery | Fifteen delivered synthetic orders appeared as outstanding because later fixture projections superseded a completed receipt. After the repair all listed balances matched across nine warehouses. A one-unit C168 delivery in W03 changed on-hand stock from zero to one and inbound from 22 to 21. The related scoring job succeeded. A three-unit supplier commitment showed one received and two due. |
| Delay models | The supplier retained its packaged model with zero positive cases among 701 test rows. Shipment Brier error decreased from 0.16356 to 0.13130 on 240 later completed journeys with 32 positives. The next day used the selected version for 191 shipments. Supplier promotion and rollback were exercised on controlled test cases. |
| Archive | 2,100 weather observations, 300 port observations, 180 chokepoint observations, 77 logistics indicators, 24 pressure readings and 72 commodity prices. News history accumulates recent downloads. Current scoring still respects first availability. |
| Concurrent load | 64 concurrent HTTP clients using four test accounts and ten routes during factory updates. 2,560 requests in 49.5 seconds, zero failures. Median 1.175 seconds, 95th percentile 1.720 seconds and maximum 2.401 seconds. |
| Warehouse files | A stale inventory date blocked saving. A valid balance change reached a separate viewer session. Resubmitting the same file updated zero rows. |
| Shipment consistency | Before the date filter fix, 171 of 184 shipment details showed earlier scores. The repeated comparison matched all 184, and an already delivered shipment no longer returned a live risk score. All 61 supplier scores and 64 inventory and forecast checks passed across nine warehouses. |
| Local regression | 392 tests passed, 56 warnings and 66.83% line coverage. A separate 42-test notification and action suite reached 88.44%. The shipment date regression passed again after the final fix. |
| Wall-clock reliability | A separate 145-event run started on the corrected receipt code with a 600-second interval and one-minute probes. The run stopped after about 46 minutes and 47 probes. This is an incomplete run. The long-duration test was excluded from the follow-up. |

To repeat the backup test, pause all writers and wait for pending sales, jobs and Kafka lag to clear. Use `pg_dump -Fc` on the source database. Restore with `pg_restore --exit-on-error --no-owner --no-acl` into a newly created empty private test database. Compare row counts, row hashes, sequence values and operating dates before starting any services. Run outage checks only against that private instance. Do not check in dumps, passwords, logs or account exports.

### Connected workspace verification on 13 December 2026

The following checks used isolated PostgreSQL databases with the continuous services enabled. Calendar dates inside the simulation differ from the laptop clock. The earlier verification below describes the build before automatic selection and the Shanghai coordinate update.

| Test | Result |
| --- | --- |
| Python regression | 380 passed, 55 warnings, 65.61% line coverage. Ruff, the offline secret scan and Compose validation passed. API, dashboard, job worker and Kafka images built. |
| Event history | The measured interval ran for 1,808 seconds from first to last processed event. From 14 November 2026 to 18 March 2027 inclusive, the ledger held 125 simulated days. All 8,000 stockpoint balances and scores reconciled, with one successful additional sales batch per day covering all nine warehouses. Zero failed events and zero final consumer lag. |
| Recovery | Paused and restarted the consumer, restarted the API with sales retries, and interrupted the dedicated broker for 22 seconds. The producer restarted once. After the broker returned the consumer reconnected and processing continued. The database outage path has a unit test for leaving the offset uncommitted. The shared PostgreSQL service stayed running. |
| Executive briefing | Chrome showed the briefing update from 15 to 17 March as the accelerated simulation advanced. The final 18 March facts matched a separate read of Overview metrics. Two additional refreshes with unchanged facts created no records. Briefings track current state. They do not archive every intermediate event. |
| Weather | An Open-Meteo download returned data for 61 synthetic suppliers and 9 warehouses. All 70 observations were applied on the eligible simulated day of 13 December. Data Health showed both coverage counts. The original Shanghai supplier uses approximate city coordinates. |
| Automatic stockout selection | Eight decisions across the run included four promotions, three decisions to retain and one rollback. The 6 January comparison gave 0.11945 candidate versus 0.12320 incumbent Brier error. All 64 stockpoints began using the new version on 7 January. The packaged model subsequently outperformed the active version in the 20 January evaluation. |
| Effective dates | During development a worker running an earlier build switched back on 21 January, one simulated day before the recorded 22 January boundary. This historical test row was left intact. All workers were reloaded together. PostgreSQL regression tests now exercise delayed promotion and rollback. The subsequent switches on 5 February, 19 February and 5 March matched their effective dates. Recomputing 704 probabilities across 11 sampled dates, excluding the known mixed-build day, agreed with stored scores to numerical tolerance. |

#### Load and browser checks

The HTTP workload rotated through ten authenticated endpoints using demo accounts for four roles. Clients were concurrent HTTP sessions, with separate Chrome checks for the UI. The workload measures these paths on one local machine. The results are not a production service guarantee.

| Dataset and workload | Requests | Failed | Median | 95th percentile | Maximum |
| --- | ---: | ---: | ---: | ---: | ---: |
| 61 suppliers during live factory updates, 32 clients | 2,560 | 0 | 0.781 s | 1.276 s | 1.979 s |
| 2,013 suppliers under recalculation before report reuse, 24 clients | 1,200 | 0 | 0.849 s | 6.221 s | 11.749 s |
| Same scaled workload after changes, 24 clients | 1,200 | 0 | 0.465 s | 0.702 s | 1.089 s |

The scale copy used 33 sets of synthetic supplier, component and recent operational rows. Its first expansion, scoring and briefing took 101.61 seconds. The final concurrent re-score committed 2,112 stockpoints, 2,013 suppliers, 1,914 shipment scores and 58,410 forecast rows in 73.39 seconds. Order analytics and scorecards reuse results only for the same committed change revision. Priority alerts now limit receipt history to the relevant parts and include competing suppliers of those parts. The priority query measured 0.37 seconds after the change versus 3.03 seconds in an earlier sample. The final browser pass opened Overview, Suppliers, Orders, Shipments, Executive Scorecard, Data Health and Model Validation without reported browser errors. Overview took 5.33 seconds in this pass.

Use [the repeatable checks](CONTINUOUS.md#repeat-the-checks) to repeat or extend the run. The scaled workspace tests batch processing, concurrent API reads and page rendering. The moving factory and outage checks used the original nine-warehouse portfolio. A multi-day wall-clock soak, real enterprise ERP traffic and production failover remain untested.

### Earlier local verification on 13 December 2026

These results came from disposable copies. Replaying the simulation on a different date can produce different observations and outcomes.

| Check | Observed result |
| --- | --- |
| Fresh migration and restore | 61 scored suppliers, 64 scored stockpoints, 9 warehouses, 59 forecast components, zero missing shipment scores |
| Database-backed regression | 374 tests passed with 55 warnings and 65.74% coverage. Ruff and the offline secret scan passed. |
| Browser sessions | Admin start and stop, planner inventory, manager draft preservation, viewer Overview and history. Also checked shipments, orders, suppliers, alerts, scenarios, scorecard, model monitoring and data health during a date change. |
| Duplicate factory day | One advance to 12 November, with all 64 balances reconciled after ERP sales |
| Paused inventory import | C167 at W02 on 13 November changed from 15 units to 78 by CSV, then to 36 by Excel. The other tab showed 13.1 days of cover and a 45.3 risk score after Excel. |
| Authenticated API updates | An inventory update to 8 units raised the score from 45.3 to 76.7. Selling 2 units left 6 at a score of 77.9. The sale recalculated 64 stockpoints, 61 suppliers, 74 shipments and 1,770 forecast rows. Duplicate submissions, invalid quantities, conflicting IDs, stale dates, unauthorized updates and a partially invalid batch did not change the final balance. |
| Public data | 69 weather locations, 10 ports, 6 chokepoints, 11 country indicators, 1 pressure index and 3 commodity observations entered the extended run on 13 December. Five news links remained separate. |
| Extended run | The simulated date reached 16 December after 46 days. Candidate and served Brier errors were 0.0580 and 0.0463 on 22 November, then 0.0382 and 0.0408 on 7 December. Each holdout had 896 rows. Neither candidate was promoted. |
| In-memory scoring | The fresh-install benchmark scored 6,100 supplier and 6,400 stockpoint rows in 0.337 seconds in one run. It used repeated features and excluded database and browser costs. |

This checks the local simulation and selected workflows. It does not measure a sponsor deployment, long-term public feed availability or concurrent production capacity.

## Reproduce a warning in snapshot mode

1. Restore the expanded 61-supplier snapshot. Leave the generator paused. Check that the consumer is listening in Data Health.
2. Run `docker compose exec -T stream-consumer python scripts/check_stream.py`. It publishes shipment, supplier, demand and inventory messages and repeats the inventory message. It checks the four unique ledger entries, zero lag, updated shipment date and score, inventory, stockpoint risk and one same-day alert for CX029 at W02. Repeating the exercise can produce unchanged readings.
3. Open [Data Health](http://localhost:8050/app/health). Click the new alert number. Check the component, warehouse and score in Alerts & Actions. IDs depend on existing records. Check the same pair in Inventory & Demand. Refresh Overview before comparing.
4. A delayed shipment can change risk without generating a new alert. Inspect XSH000591 in the measured example. The same-day warning was triggered by the CX029 stock count, not by that shipment.

## Regression and failure checks

* In a prepared development environment, run `python -m pytest -q tests/test_streaming.py`. Unit tests use simulated broker acknowledgements, invalid JSON, bad schema, timeout, transient database failure, model failure, bounded retries, quarantine failure, duplicate replay and disabled API behavior. Kafka is optional for pytest.
* Use the populated CI fixture specified by .github/workflows/ci.yml and run `python -m pytest -q` with SUPPLYPULSE_REQUIRE_DB_TESTS=true. Use a separate checkout for CI training so the shipped valve predictor stays intact. Run `ruff check src tests scripts/check_stream.py`.
* For recovery, stop the consumer with `docker compose stop stream-consumer`, then start generation in Data Health. Allow two messages and pause. The simulator counter should advance while processed stays fixed. Run `docker compose start stream-consumer`. Wait for the processed count to catch up and lag to reach zero. Review `docker compose logs --tail 30 stream-consumer`.
* To deliberately test malformed input in this local exercise, run the following. This adds a visible failure record. The second command reads the first quarantined message.

```powershell
'{broken' | docker compose exec -T kafka /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server kafka:29092 --topic inventory-events
docker compose exec -T kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server kafka:29092 --topic supplypulse-dead-letter --from-beginning --max-messages 1 --timeout-ms 10000
```

In a real investigation, inspect the source coordinates and error, correct the input and revalidate it before republishing. Preserve the original event ID for a retry of the same business change. Do not automatically resubmit dead letters.

## Inspect results directly

```powershell
docker compose exec -T postgres psql -U supplypulse -d $env:POSTGRES_DB -c "SELECT topic,processing_status,count(*),round(avg(latency_ms)::numeric,1) AS ms,sum(alerts_generated) AS alerts FROM serving.processed_events GROUP BY 1,2"
docker compose exec -T postgres psql -U supplypulse -d $env:POSTGRES_DB -c "SELECT event_id,entity_id,event_timestamp,details FROM serving.processed_events ORDER BY processed_at DESC LIMIT 5"
docker compose exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:29092 --describe --group supplypulse-synthetic-v1
```

Use the authenticated [API documentation](http://localhost:8000/docs) for status and metrics. Verify unauthenticated access is denied, planner requests to control the simulator are forbidden, and an admin can start and stop. The default app should report enabled=false and omit the panel.

## Measured local run

The first managed run delivered 9 events, 3 shipment changes and 2 each for inventory, demand and supplier. No failures. Consumer lag finished at 0. The 8 intervals between first and last generation covered 44.363 seconds, about 0.18 events/s. The 8 completion intervals covered 24.716 seconds, about 0.32 events/s while draining a backlog. Average handler time was 1037.8 ms, excluding queue wait and offset commit. This is a small recovery exercise. It does not measure capacity.

The first run created zero alerts. A separate inventory event 40f5aafc-81a2-488e-9e7e-1badafee5e9c produced alert #1401 exactly once despite being sent twice. An invalid message at inventory-events partition 0 offset 4 reached the dead-letter topic. The dashboard retains this intentional failure. Later direct smoke-test events are included in processed totals separately from managed simulator sends.

![Data Health showing the synthetic event monitor](docs/kafka-monitor.png)
