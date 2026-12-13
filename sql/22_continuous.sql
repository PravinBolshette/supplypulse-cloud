CREATE TABLE IF NOT EXISTS serving.live_changes (
    transaction_id bigint PRIMARY KEY DEFAULT txid_current(),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE OR REPLACE FUNCTION serving.live_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO serving.live_changes DEFAULT VALUES ON CONFLICT DO NOTHING;
    RETURN NULL;
END $$;
CREATE TABLE IF NOT EXISTS serving.live_sources (
    name text PRIMARY KEY, attempted_at timestamptz NOT NULL DEFAULT now(), succeeded_at timestamptz,
    observed date, eligible date, status text NOT NULL, reason text, records jsonb NOT NULL DEFAULT '[]',
    applied date, applied_count int DEFAULT 0
);
CREATE TABLE IF NOT EXISTS serving.live_imports (
    digest text PRIMARY KEY, filename text NOT NULL, kind text NOT NULL, status text NOT NULL,
    note text, checked_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS serving.live_training (
    as_of_date date PRIMARY KEY, report jsonb NOT NULL, candidate jsonb, created_at timestamptz NOT NULL DEFAULT now()
);
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['alerts','audit_log','delivery_promises','mitigation_actions','mitigation_proposals',
            'risk_scores_stockpoint','risk_scores_supplier','risk_scores_shipment','forecasts','llm_summaries',
            'live_sources','live_imports','live_training','validation_results','scoring_runs'] LOOP
        EXECUTE format('CREATE OR REPLACE TRIGGER changed AFTER INSERT OR UPDATE OR DELETE ON serving.%I FOR EACH ROW EXECUTE FUNCTION serving.live_changed()',t);
    END LOOP;
END $$;
