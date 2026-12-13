# Run SupplyPulse with synthetic Kafka events

This is a local exercise with a **writable practice database**. Use the packaged case and models. A stream changes operational rows on the simulated day, so keep it separate from your normal planner workspace. Use Docker Desktop with Linux containers. Run these PowerShell commands from the repository root. Follow README steps 1–2 to prepare the local demo .env first. Keep the same Compose project name that owns your existing postgres container.

For automatic updates across planner pages, ERP sales and optional public feeds, use the [continuous workspace guide](CONTINUOUS.md). The two modes below work without those extra services.

## Simulated factory

Choose this mode for a moving operating date. The default `snapshot` mode below changes one observation at a time on the same date. Use a separate database for each mode. The commands below assume the demo settings in README steps 1–2. Pause any existing simulation and let its consumer catch up first. Switching Compose services will briefly interrupt local users.

**First installation only** from PowerShell in the repository root

```powershell
docker compose up -d --wait postgres
docker compose exec -T postgres createdb -U supplypulse supplypulse_demo_streamfactory
$env:POSTGRES_DB='supplypulse_demo_streamfactory'
$env:COMPOSE_FILE='docker-compose.yml;docker-compose.kafka.yml'
$env:COMPOSE_PROFILES='app,kafka'
$env:STREAM_MODE='factory'
docker compose build api dashboard worker
docker compose build stream-producer stream-consumer
docker compose run --rm --no-deps api python -m alembic upgrade head
docker compose run --rm --no-deps api python scripts/restore_jury_demo.py
docker compose run --rm --no-deps api python scripts/restore_industry_case.py
docker compose run --rm --no-deps api python scripts/expand_synthetic_portfolio.py
```

Stop at any failed step. Never restore over an existing workspace. These commands install the 61-supplier portfolio. The broker stores each database's day events on a separate topic.

**Start or resume** in PowerShell

```powershell
$env:POSTGRES_DB='supplypulse_demo_streamfactory'
$env:COMPOSE_FILE='docker-compose.yml;docker-compose.kafka.yml'
$env:COMPOSE_PROFILES='app,kafka'
$env:STREAM_MODE='factory'
$env:STREAM_COUNT='3'
$env:STREAM_INTERVAL='30'
docker compose up -d --wait api worker dashboard stream-producer stream-consumer
```

1. Open [SupplyPulse](http://localhost:8050/login) as an administrator. In a second browser profile, sign in as a planner and open **Overview**.
2. As administrator, go to **Data Health → Real-Time Event Monitoring**. Wait for **Simulated factory** and **Consumer listening**, then click **Start simulator**. Three days run and the producer pauses. Start again for three more. Set `STREAM_COUNT` to `0` and repeat the startup command for continuous operation.
3. The planner's Overview refreshes automatically. In Data Health expand **Stock movements** and select a component to inspect its warehouse. Reopen other pages to see the latest completed date. Pause and wait for zero lag before entering a delivery manually. Use **Stop simulator** to pause generation. An event already sent can still finish.
4. Return to your original workspace using [Stop or switch back](#stop-or-switch-back). Clear the factory environment variables as shown there.

### What a day means

Each day advances the synthetic calendar by one date, including weekends. A shipment may arrive on its promised date or 1, 2 or 4 days late. Overdue shipments whose simulated arrival has passed are received on the first day. Outstanding partial orders without a shipment are dispatched again. An expired promise gets a simulated shipment ETA seven days after dispatch. The original purchase promise stays in history.

Daily demand varies around the stored usage rate, with occasional spikes. Closing stock equals opening stock plus receipts minus units used. The simulator records unmet demand separately and never consumes more than is available. It compares closing stock plus outstanding orders with the higher of the reorder point and safety stock plus lead-time demand. At or below this level, it orders enough to reach that level plus seven days of usage. The primary supplier dispatches the order the next day.

The consumer saves each day, its scores, forecast and alert changes together. Replayed events cannot apply the same day twice. On failure the transaction rolls back and the simulator pauses. Review consumer logs before restarting. Risk uses the saved predictors and rules. The 30-day demand forecast averages each weekday over the last 28 days. Model training, validation reports, public feeds and the executive briefing have separate schedules. These are synthetic assumptions for testing, with no company ERP connection.

## First installation

Use a new database name starting with `supplypulse_demo_stream`. Verify that `supplypulse` is the configured PostgreSQL username or substitute yours. Stop if a command fails. Skip database creation and restores when returning to an installed database.

```powershell
docker compose up -d --wait postgres
docker compose exec -T postgres createdb -U supplypulse supplypulse_demo_stream61
$env:POSTGRES_DB='supplypulse_demo_stream61'
$env:COMPOSE_FILE='docker-compose.yml;docker-compose.kafka.yml'
$env:COMPOSE_PROFILES='app,kafka'
docker compose build api dashboard worker
docker compose build stream-producer stream-consumer
docker compose run --rm --no-deps api python -m alembic upgrade head
docker compose run --rm --no-deps api python scripts/restore_jury_demo.py
docker compose run --rm --no-deps api python scripts/restore_industry_case.py
docker compose run --rm --no-deps api python scripts/expand_synthetic_portfolio.py
```

The worker Dockerfile extends the built API image. Rebuild the API before the two stream workers after source changes. In Bash use `export` and separate Compose files with `:` instead of `;`. Keep one database attached to one Kafka volume. Switching to an unrelated database with a pending backlog can replay events from the previous session.

## Start or resume

```powershell
$env:POSTGRES_DB='supplypulse_demo_stream61'
$env:COMPOSE_FILE='docker-compose.yml;docker-compose.kafka.yml'
$env:COMPOSE_PROFILES='app,kafka'
docker compose up -d --wait api dashboard stream-producer stream-consumer
docker compose ps
docker compose exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:29092 --list
```

Open [login](http://localhost:8050/login). In **Data Health → Real-Time Event Monitoring** observe the simulation banner, worker states and lag. Wait for **listening**. An administrator can choose **Start simulator** or **Stop simulator**. A planner can observe the stream and follow new alert numbers. The monitor polls every four seconds. Refresh other views to read the latest committed scores. Stop pauses generation, allowing in-flight messages to finish. The switch persists across restarts.

For an eight-event exercise, set these before starting, or recreate the producer while paused. Press Start once after recreation.

```powershell
$env:STREAM_INTERVAL='3'
$env:STREAM_COUNT='8'
$env:STREAM_SEED='7'
docker compose up -d stream-producer
```

A count of 0 runs continuously. Default interval is 5 seconds, minimum 0.2. The seed defaults to 7. The database, original API and dashboard use the existing .env settings. Inside Docker `KAFKA_BOOTSTRAP` defaults to `kafka:29092`. Host tools use localhost on `KAFKA_PORT` (9092 by default). Controller port 29093 is internal. The overlay sets STREAMING_ENABLED=true. Keep ENVIRONMENT=demo and ALLOW_DEMO_AUTH=true for local sign-in. Never expose this single-node plaintext exercise publicly.

## Stop or switch back

Pause the simulator, wait for zero lag, then run these in the overlay shell.

```powershell
docker compose stop stream-producer stream-consumer kafka dashboard api worker
Remove-Item Env:COMPOSE_FILE,Env:COMPOSE_PROFILES,Env:POSTGRES_DB
Remove-Item Env:STREAM_MODE,Env:STREAM_COUNT,Env:STREAM_INTERVAL -ErrorAction SilentlyContinue
docker compose --profile app up -d --wait api dashboard
```

The last command uses your original .env database. Data volumes remain in place. Log in again after switching databases.

## Troubleshooting

* Check `docker compose logs --tail 50 kafka stream-producer stream-consumer`. The storage initializer exiting successfully is expected. If Docker cannot pull the base worker image, build the API with the overlay first.
* An offline worker or unknown broker status means there is no fresh successful heartbeat. Fix connectivity or missing tables and restart the failed worker with `docker compose up -d stream-producer stream-consumer`. Do not reset offsets. A failed simulator send stops the producer after retries.
* If restore fails, check the database name, migration and restore order. Never restore over planner data. The generator requires eligible records including in-transit shipments.
* Failed validation goes to the dead-letter topic. Review [testing](KAFKA_TESTING.md) before any manual replay. A repeated event ID is ignored after successful processing.
* The normal Airflow schedule stays separate. Do not run a batch rebuild on the same exercise database while streaming.
