# Run from the project root after the one-time setup in MODES.md.
$ErrorActionPreference = 'Stop'
$env:POSTGRES_DB = 'supplypulse_demo_streamlive'
$env:COMPOSE_FILE = 'docker-compose.yml;docker-compose.kafka.yml;docker-compose.modes.yml'
$env:COMPOSE_PROFILES = 'app,kafka,continuous,sales'
$env:STREAM_MODE = 'factory'
$env:CONTINUOUS_ENABLED = 'true'
$env:ERP_SALES = 'true'
$env:PUBLIC_SYNC = 'true'
$env:STREAM_INTERVAL = '60'
$env:STREAM_COUNT = '0'
$env:STREAM_SEED = '7'
$env:API_TOKEN = [guid]::NewGuid().ToString('N')
$env:ALLOW_DEMO_AUTH = 'true'
$env:PUBLIC_BASE_URL = 'http://localhost:8050'
docker compose up -d --wait postgres kafka mailhog
if ($LASTEXITCODE) { throw 'Check PostgreSQL and Kafka health.' }
docker compose run --rm --no-deps --entrypoint python api -m supplypulse.streaming.workspaces setup
if ($LASTEXITCODE) { throw 'Check workspace setup in MODES.md.' }
docker image inspect supplypulse-airflow:latest *> $null
if ($LASTEXITCODE) {
    docker compose build airflow-init
    if ($LASTEXITCODE) { throw 'Airflow build failed.' }
}
$exists = docker compose exec -T postgres psql -U supplypulse -d postgres -Atc "SELECT 1 FROM pg_database WHERE datname='supplypulse_event_airflow'"
if ($LASTEXITCODE) { throw 'Could not check scheduler database.' }
if ($exists -ne '1') {
    docker compose exec -T postgres createdb -U supplypulse supplypulse_event_airflow
    if ($LASTEXITCODE) { throw 'Could not create scheduler database.' }
}
docker compose run --rm --no-deps factory-scheduler db migrate
if ($LASTEXITCODE) { throw 'Could not initialize scheduling.' }
docker compose run --rm --no-deps --user root --entrypoint chown factory-scheduler airflow:root /opt/airflow/archives
if ($LASTEXITCODE) { throw 'Could not prepare archive storage.' }
docker compose stop calendar
docker compose up -d --wait --no-deps api dashboard worker stream-producer stream-consumer integrations synthetic-erp business-events factory-scheduler
if ($LASTEXITCODE) { throw 'Check docker compose logs.' }
Write-Output 'Open http://localhost:8050/login'
