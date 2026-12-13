"""Preserve public observations and independent delay-model evaluations."""

from pathlib import Path

from alembic import op

revision = "024_continuous_history"
down_revision = "023_factory_weather"
branch_labels = depends_on = None


def upgrade():
    op.execute((Path(__file__).resolve().parents[2] / "sql/24_continuous_history.sql").read_text())


def downgrade():
    op.execute("DROP TABLE serving.public_history, serving.delay_evaluations")
    op.execute("ALTER TABLE serving.stream_control DROP COLUMN last_factory_day")
