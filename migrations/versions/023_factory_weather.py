"""Locate the original synthetic Shanghai case in existing installations."""

from alembic import op

revision = "023_factory_weather"
down_revision = "022_continuous"
branch_labels = depends_on = None
depends_on = None


def upgrade():
    op.execute("""UPDATE dwh.dim_supplier SET lat=31.23,lon=121.47
        WHERE supplier_id='S-VALVE' AND source='synthetic_case'
          AND supplier_name='Shanghai Valve Works (synthetic)' AND country_iso3='CHN'
          AND lat IS NULL AND lon IS NULL""")
    op.execute("""UPDATE serving.live_sources SET attempted_at=now()-interval '7 hours'
        WHERE name='Weather' AND NOT records @> '[{"kind":"supplier","id":"S-VALVE"}]'::jsonb""")


def downgrade():
    # Preserve any corrections to master data.
    pass
