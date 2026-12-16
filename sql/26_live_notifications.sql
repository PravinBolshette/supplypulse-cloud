-- live_changes already has one row per transaction. PostgreSQL delivers
-- NOTIFY only after commit and discards notifications on rollback.
CREATE OR REPLACE FUNCTION serving.notify_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_notify('supplypulse_changed', '');
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER notify_change AFTER INSERT ON serving.live_changes
    FOR EACH ROW EXECUTE FUNCTION serving.notify_change();

CREATE OR REPLACE TRIGGER directory_changed AFTER INSERT OR DELETE OR UPDATE OF
    role, status, work_email, department, full_name ON dwh.users
    FOR EACH ROW EXECUTE FUNCTION serving.live_changed();
CREATE OR REPLACE TRIGGER directory_changed AFTER INSERT OR UPDATE OR DELETE ON dwh.access_requests
    FOR EACH ROW EXECUTE FUNCTION serving.live_changed();
CREATE OR REPLACE TRIGGER job_changed AFTER INSERT OR DELETE OR UPDATE OF status ON serving.pipeline_jobs
    FOR EACH ROW EXECUTE FUNCTION serving.live_changed();
CREATE OR REPLACE TRIGGER simulator_changed AFTER UPDATE OF running ON serving.stream_control
    FOR EACH ROW WHEN (OLD.running IS DISTINCT FROM NEW.running) EXECUTE FUNCTION serving.live_changed();
CREATE OR REPLACE TRIGGER evaluation_changed AFTER INSERT OR UPDATE OR DELETE ON serving.delay_evaluations
    FOR EACH ROW EXECUTE FUNCTION serving.live_changed();
