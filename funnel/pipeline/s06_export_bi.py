"""Stage 06 — publish the BI layer.

Architecture decision worth defending: **the dashboard does not connect to the
110M-row event table.** DuckDB is the compute engine; the BI tool reads a handful
of pre-aggregated marts, none of which is more than a few thousand rows. A
dashboard that re-scans the fact table on every tile load is how BI tools get
blamed for being slow when the real problem is that no marts layer exists.

Two publish targets:

  * CSV/Parquet into `dashboards/exports/` — always runs, zero dependencies, and
    enough for Metabase's "upload CSV", Tableau, or a quick pandas check.
  * Postgres, if `BI_POSTGRES_URL` is set — the path used with the
    docker-compose in `dashboards/`. Metabase ships a first-class Postgres
    driver, so this avoids depending on a community DuckDB driver.

Nothing is aggregated here that is not already aggregated in dbt. This stage
moves bytes; it does not define metrics.
"""
from __future__ import annotations

import os

import pandas as pd

from pipeline.config import ROOT, banner, connect, p, save_result

# Small, dashboard-shaped marts only. If a table here ever gets large, the fix is
# a new mart in dbt, not a bigger export.
BI_TABLES = [
    "agg_daily_metrics",
    "fct_funnel_by_category",
    "fct_cohort_retention_weekly",
    "audit_row_reconciliation",
]

# Extra rollups that exist purely for tiles, kept tiny.
BI_QUERIES = {
    "bi_weekly_metrics": """
        select date_trunc('week', metric_date) as metric_week,
               sum(sessions) sessions, sum(active_users) active_users,
               sum(converting_sessions) converting_sessions,
               sum(purchases) purchases, sum(gmv) gmv,
               sum(converting_sessions)/nullif(sum(sessions),0)::double as session_conversion_rate,
               sum(gmv)/nullif(sum(active_users),0) as revenue_per_active_user,
               sum(gmv)/nullif(sum(purchases),0) as aov
        from agg_daily_metrics group by 1 order by 1
    """,
    "bi_top_products": """
        select p.product_id, p.category_l1, p.brand, p.median_price,
               p.n_views, p.n_carts, p.n_purchases,
               p.n_carts/nullif(p.n_views,0)::double as view_to_cart_rate,
               p.n_purchases/nullif(p.n_carts,0)::double as cart_to_purchase_rate
        from dim_product p
        where p.n_views >= 50
        order by p.n_purchases desc limit 500
    """,
    "bi_hourly_pattern": """
        select event_hour, event_dow, count(*) events,
               count(distinct session_key) sessions
        from fct_events group by 1,2 order by 1,2
    """,
    "bi_new_vs_returning": """
        select h.is_first_session, s.session_date,
               count(*) sessions, avg(s.converted::int)::double cvr, sum(s.gmv_filled) gmv
        from int_user_session_history h join fct_sessions s using (session_key)
        group by 1,2 order by 2,1
    """,
}


def main() -> None:
    banner("STAGE 06 — publish BI layer")
    con = connect(read_only=True)
    out = ROOT / "dashboards" / "exports"
    out.mkdir(parents=True, exist_ok=True)

    frames: dict[str, pd.DataFrame] = {}
    for t in BI_TABLES:
        frames[t] = con.execute(f"select * from {t}").fetchdf()
    for name, sql in BI_QUERIES.items():
        frames[name] = con.execute(sql).fetchdf()
    con.close()

    sizes = {}
    for name, df in frames.items():
        df.to_csv(out / f"{name}.csv", index=False)
        df.to_parquet(out / f"{name}.parquet", index=False)
        sizes[name] = len(df)
        print(f"    {name:<32} {len(df):>8,} rows")

    total = sum(sizes.values())
    print(f"\n  total rows published to BI: {total:,} "
          f"(the event table has orders of magnitude more, and the dashboard "
          f"never touches it)")

    url = os.environ.get("BI_POSTGRES_URL")
    if url:
        try:
            from sqlalchemy import create_engine
            eng = create_engine(url)
            for name, df in frames.items():
                df.to_sql(name, eng, if_exists="replace", index=False)
            print(f"  loaded {len(frames)} tables into Postgres")
        except Exception as e:  # noqa: BLE001
            print(f"  Postgres load skipped: {e}")
    else:
        print("  BI_POSTGRES_URL not set — CSV/Parquet only. "
              "See dashboards/metabase_setup.md to bring up Postgres + Metabase.")

    save_result("s06_bi", {"tables": sizes, "total_rows": total,
                           "export_dir": str(out.relative_to(ROOT))})


if __name__ == "__main__":
    main()
