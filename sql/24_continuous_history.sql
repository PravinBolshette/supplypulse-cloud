ALTER TABLE serving.stream_control ADD COLUMN IF NOT EXISTS last_factory_day date;
CREATE TABLE IF NOT EXISTS serving.delay_evaluations (
        task text NOT NULL CHECK (task IN ('supplier','shipment')),
        as_of_date date NOT NULL, effective_from date NOT NULL CHECK(effective_from>as_of_date),
        result jsonb NOT NULL, PRIMARY KEY(task,as_of_date));
CREATE TABLE IF NOT EXISTS serving.public_history (
        name text NOT NULL, observed date NOT NULL, first_seen timestamptz NOT NULL,
        item jsonb NOT NULL, PRIMARY KEY(name,observed,item));
INSERT INTO serving.public_history
        SELECT s.name,(r->>'day')::date,s.succeeded_at,r FROM serving.live_sources s,
        LATERAL jsonb_array_elements(s.records) r WHERE s.succeeded_at IS NOT NULL
        ON CONFLICT DO NOTHING;
