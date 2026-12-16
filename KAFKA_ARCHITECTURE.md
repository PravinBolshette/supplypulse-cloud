# Synthetic streaming architecture

## Continuous factory

The producer sends one operating day to a topic for the practice database. This path uses a different event contract from the four individual snapshot topics shown below. The simulated ERP client submits sales through FastAPI with a unique daily reference.

```mermaid
sequenceDiagram
    participant F as Factory producer
    participant K as Kafka
    participant C as Consumer
    participant D as PostgreSQL
    participant A as API and workers
    participant U as Dashboard
    F->>K: Send the current date and deterministic event ID
    K->>C: Deliver a day event
    C->>D: Open transaction and claim event ID
    alt Event already committed
        D-->>C: Duplicate, leave balances unchanged
    else Next valid day
        C->>D: Post receipts, consumption and replenishment
        C->>D: Apply eligible public data and calculate scores
        C->>D: Commit results and processed event together
    end
    C->>K: Acknowledge after success
    A->>D: Apply any pending sales once and refresh the briefing
    U->>A: Poll for committed changes
    A-->>U: Return current values and original evidence
```

If the database is unavailable, the consumer cannot commit the change. A retry after recovery can apply the pending event. A replay after a successful commit sees the existing identifier. When sales are requested, the next day waits for that batch. A pending delivery refresh also prevents advancement.

### How a model reaches scoring

```mermaid
flowchart TD
    Outcomes[Completed outcomes only] --> Split[Separate training and later evaluation periods]
    Split --> Enough{Enough positive and negative cases?}
    Enough -->|No| Keep[Keep active version]
    Enough -->|Yes| Compare[Compare Brier error on the same later records]
    Compare --> Better{Candidate beats both by at least 0.001?}
    Better -->|Yes| Promote[Select candidate]
    Better -->|No| Restore{Packaged model beats active by at least 0.001?}
    Restore -->|No| Keep
    Restore -->|Yes| Rollback[Select packaged model]
    Promote --> Next[Activate on the next operating day]
    Rollback --> Next
    Next --> Record[Store the model version with each score]
```

The three tasks are stockout, supplier disruption and shipment delay. A model switch leaves historical scores intact. See the [test record](KAFKA_TESTING.md) for the difference between a controlled supplier test and the retained model in the factory.

## Individual events in snapshot mode

Imagine a warehouse counts a part and finds an empty shelf. Our simulator sends a message with the actual part and warehouse codes from the practice dataset. Kafka holds the message until the consumer reads it. The consumer updates the stock count, asks the existing model to estimate shortage risk and checks the same alert rules a planner normally uses. PostgreSQL saves the results. FastAPI lets the dashboard read them. If two messages are copies of the same event, the second copy cannot apply the change again.

In the local exercise a count of zero for CX029 at W02 moved risk from 10.2 to 80.0. The previous day's risk was already 66.15. The two days together met the configured warning rules. The planner could open the newly created case. Sending many messages today cannot create yesterday's evidence.

```mermaid
flowchart TD
  DB[(PostgreSQL practice database)] -->|Existing synthetic IDs| G[Python simulator]
  G --> P[Producer]
  P --> K[Kafka KRaft]
  K --> S[shipment-events]
  K --> I[inventory-events]
  K --> V[supplier-events]
  K --> D[demand-events]
  S & I & V & D --> C[Consumer]
  C -->|Validated changes| R[Shared features, saved models and alert rules]
  C -->|Rejected messages| Q[supplypulse-dead-letter]
  R -->|One transaction with event ledger| DB
  DB --> A[FastAPI]
  A --> U[Dash Data Health and Alerts]
  U -->|Authorized switch via API| DB
  B[Airflow on batch database] --> F[Scheduled ingestion, quality, forecasts and reports]
```

## Contract

UTF-8 JSON, one partition per topic, replication factor one. Producers use the same entity_id as the Kafka key. Each business topic retains records for three days. Group `supplypulse-synthetic-v1` reads all four. Kafka orders messages within a partition. Different topics can interleave.

|Topic|Event type and key|Payload and purpose|
|---|---|---|
|shipment-events|shipment.delay, shipment ID|Shipment ID, delayed status, delay days and revised expected date. Replace the shipment plan and preserve the original PO promise.|
|inventory-events|inventory.count, component@warehouse|Absolute on-hand count, safety stock, daily usage and status. Update inventory without inventing a goods receipt.|
|supplier-events|supplier.disruption, supplier ID|Disrupted flag, severity 1–5, observed on-time-in-full percentage and contract days. Revise one simulated incident in the existing supplier event features.|
|demand-events|demand.update, component@warehouse|New daily quantity, prior average and percentage change. Recompute rolling demand features.|

All payloads also identify component, warehouse and supplier. The simulator cycles through the four kinds, uses primary sourcing links and samples eligible keys in sorted order. The seed and event index reproduce payload choices for an unchanged input snapshot. UUIDs distinguish simulator runs. Event timestamps use the wall clock. The snapshot date selects the business records.

```json
{
  "event_id": "40f5aafc-81a2-488e-9e7e-1badafee5e9c",
  "event_type": "inventory.count",
  "event_timestamp": "2026-12-12T12:14:11.199953Z",
  "entity_id": "CX029@W02",
  "source": "supplypulse.synthetic",
  "schema_version": 1,
  "snapshot": "2026-10-31",
  "payload": {
    "component_id": "CX029", "warehouse_id": "W02", "supplier_id": "S029",
    "on_hand": 0, "safety_stock": 32, "daily_usage": 6.43, "status": "below_safety"
  }
}
```

## What changes after delivery

The consumer validates the envelope, key, topic, source and relationships. A PostgreSQL transaction takes the delivery advisory lock, reserves event_id and skips duplicates and stale readings. Unchanged inputs skip inference. An inventory count older than a planner receipt is ignored. Shipment date revisions follow the project's historical plan mechanism. Supplier severity replaces the last reading of the same incident. Scheduled batch rebuilds can replace these synthetic feature adjustments.

The shared refresh loads the saved champions, feature order, calibration and anomaly detector once per worker. It updates linked stockpoints and component summaries, supplier scores, open shipment risk and alert episodes using existing methods. The shipment predictor uses the PO promise. Moving a shipment ETA can affect inbound supply while leaving its delay score unchanged. Demand updates reuse batch rolling statistics. Full forecasting, validation and training remain scheduled. Restart consumers after model promotion. No stream training or formula changes.

## Failure semantics and limits

* Producer acknowledgements use all replicas and idempotence. The single generator holds a PostgreSQL session lock. A durable switch and sequence allow a fixed run to resume. An in-flight send can finish after Stop.
* The consumer commits synchronously after database commit. This gives at-least-once delivery with event-ID deduplication of business writes. Crashes between commits can replay a message. Stale and unchanged messages count as handled. There is no atomic transaction across Kafka and PostgreSQL.
* Invalid envelopes go directly to quarantine. Processing and send operations have up to three attempts with 0.5 and 1 second backoff. Database statements have a 15 second timeout and Kafka poll interval is bounded at 180 seconds. A final failure goes to `supplypulse-dead-letter` with source coordinates, error class and base64 key/value. Retention is seven days. If quarantine acknowledgement or failure recording fails, the worker exits without committing that offset. Restart manually after fixing the cause. Duplicate quarantine entries are possible. No automatic redrive.
* The ledger is retained in PostgreSQL and needs a future archival policy. Heartbeats expire after 20 seconds. Broker state is inferred from recent successful worker checks. Consumer lag is sampled from committed offsets. Processed totals include manual test publications. Simulator sent counts acknowledged sends from the managed producer only.
* Single-node plaintext Kafka, serial scoring, snapshot dates and synthetic supply changes are for local teaching. No live ERP, broker failover, distributed throughput claim or automatic advance to the next business day.
