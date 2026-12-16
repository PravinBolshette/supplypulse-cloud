"""Restore missing delivery history only for the identified October sample."""
from pathlib import Path

from alembic import op

from supplypulse.data_gen.sample_receipts import restore_receipts

revision = "025_sample_receipts"
down_revision = "024_continuous_history"
branch_labels = depends_on = None


def upgrade():
    op.execute((Path(__file__).resolve().parents[2] / "sql/25_sample_receipts.sql").read_text())
    if not op.get_context().as_sql:
        with op.get_bind().connection.cursor() as cur:
            restore_receipts(cur)


def downgrade():
    op.execute("DROP VIEW dwh.supplemental_receipts")
    op.execute("DROP TABLE dwh.sample_supplier_receipts")
