"""Notify authenticated dashboards when a business transaction commits."""
from pathlib import Path

from alembic import op

revision = "026_live_notifications"
down_revision = "025_sample_receipts"
branch_labels = depends_on = None


def upgrade():
    op.execute((Path(__file__).resolve().parents[2] / "sql/26_live_notifications.sql").read_text())


def downgrade():
    op.execute("DROP TRIGGER evaluation_changed ON serving.delay_evaluations")
    op.execute("DROP TRIGGER simulator_changed ON serving.stream_control")
    op.execute("DROP TRIGGER job_changed ON serving.pipeline_jobs")
    op.execute("DROP TRIGGER directory_changed ON dwh.access_requests")
    op.execute("DROP TRIGGER directory_changed ON dwh.users")
    op.execute("DROP TRIGGER notify_change ON serving.live_changes")
    op.execute("DROP FUNCTION serving.notify_change()")
