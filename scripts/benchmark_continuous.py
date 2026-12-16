"""Read-only scale check for risk inference on repeated synthetic portfolios."""

from time import perf_counter

import pandas as pd
from sqlalchemy import text

from supplypulse.db import get_engine
from supplypulse.models.score import Models, score_frames
from supplypulse.streaming.control import factory_mode


def copies(df, n):
    def copy(index):
        out = df.copy()
        for key in ("supplier_id", "component_id", "primary_supplier_id"):
            if key in df:
                out[key] = str(index) + "_" + df[key]
        return out

    return pd.concat([copy(i) for i in range(n)], ignore_index=True)


def main():
    if not factory_mode():
        raise SystemExit("Requires the separate synthetic factory database")
    with get_engine().connect() as conn:
        day = conn.scalar(text("SELECT max(date) FROM dwh.fact_inventory_daily"))

        def load(table):
            return pd.read_sql(
                text(f"SELECT * FROM features.{table} WHERE as_of_date=:d"), conn, params=dict(d=day), parse_dates=["as_of_date"]
            )

        supplier, stock = load("supplier_daily"), load("stockpoint_daily")
        links = pd.read_sql("SELECT supplier_id,component_id,share_pct FROM dwh.supplier_components", conn)
        models = Models()
        for n in (1, 50, 100):
            sp, su, sc = [copies(df, n) for df in (stock, supplier, links)]
            started = perf_counter()
            points, suppliers, components = score_frames(conn, models, sp, su, links=sc)
            elapsed = perf_counter() - started
            assert len(points) == n * len(stock) and len(suppliers) == n * len(supplier)
            for df in (points, suppliers, components):
                assert df.score.between(0, 100).all()
            print(f"{len(suppliers)} suppliers, {len(points)} stockpoints, {len(components)} components in {elapsed:.3f}s")


if __name__ == "__main__":
    main()
