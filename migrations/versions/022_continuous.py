from pathlib import Path

from alembic import op

revision = "022_continuous"
down_revision = "021_streaming"
branch_labels = depends_on = None


def upgrade():
    op.execute((Path(__file__).resolve().parents[2] / "sql/22_continuous.sql").read_text())


def downgrade():
    op.execute("DROP FUNCTION serving.live_changed() CASCADE")
    for table in ("live_training", "live_imports", "live_sources", "live_changes"):
        op.drop_table(table, schema="serving")
