"""Stage 02 — profile the raw data before touching it.

Every threshold in this project is defended in an interview by pointing at a
number from this stage. Profiling first is also the only way to notice that a
third of the catalogue has no category, that the vendor session id is unreliable,
and that Black Friday is going to dominate any November average — all of which
change downstream decisions.

Writes results/s02_profile.json and docs/data_profile.md.
"""
from __future__ import annotations

import pandas as pd

from pipeline.config import CFG, ROOT, banner, connect, p, save_result, write_utf8

pd.set_option("display.width", 200)


def main() -> None:
    banner("STAGE 02 — data profile")
    con = connect(read_only=True)
    q = lambda s: con.execute(s).fetchdf()

    overall = q("""
        select
            count(*)                                   as rows,
            count(distinct user_id)                    as users,
            count(distinct product_id)                 as products,
            count(distinct category_id)                as categories,
            count(distinct brand)                      as brands,
            count(distinct user_session)               as vendor_sessions,
            min(event_time)                            as min_time,
            max(event_time)                            as max_time
        from raw_events
    """).iloc[0].to_dict()

    nulls = q("""
        select
            avg((category_code is null)::int)::double as pct_null_category_code,
            avg((brand is null)::int)::double         as pct_null_brand,
            avg((user_session is null)::int)::double  as pct_null_vendor_session,
            avg((price = 0)::int)::double             as pct_zero_price,
            avg((price < 0)::int)::double             as pct_negative_price
        from raw_events
    """).iloc[0].to_dict()

    dupes = q("""
        with d as (
            select count(*) as c
            from raw_events
            group by user_id, event_time, event_type, product_id, price
        )
        select sum(c) - count(*) as exact_duplicate_rows,
               (sum(c) - count(*)) / sum(c)::double as pct
        from d
    """).iloc[0].to_dict()

    mix = q("""
        select event_type, count(*) as n, count(*) / sum(count(*)) over ()::double as share
        from raw_events group by 1 order by n desc
    """)

    # Vendor session quality: this is the evidence for rebuilding sessions.
    vendor = q("""
        with g as (
            select user_session,
                   date_diff('second', lag(event_time) over (
                       partition by user_session order by event_time), event_time) as gap
            from raw_events where user_session is not null
        ),
        per_sess as (
            select user_session, max(gap) as max_gap, count(*) as n
            from g group by 1
        )
        select
            count(*)                                            as vendor_sessions,
            avg((max_gap > 1800)::int)::double                   as pct_with_gap_over_30min,
            avg((max_gap > 3600)::int)::double                   as pct_with_gap_over_60min,
            max(max_gap) / 3600.0                                as max_internal_gap_hours,
            median(n)                                            as median_events
        from per_sess
    """).iloc[0].to_dict()

    multi_user = q("""
        select count(*) as sessions_spanning_multiple_users from (
            select user_session from raw_events
            where user_session is not null
            group by 1 having count(distinct user_id) > 1)
    """).iloc[0, 0]

    daily = q("""
        select cast(event_time as date) as d, count(*) n,
               count(distinct user_id) users,
               count(*) filter (where event_type='purchase') purchases
        from raw_events group by 1 order by 1
    """)
    peak = daily.loc[daily["n"].idxmax()]
    med_day = float(daily["n"].median())

    cats = q("""
        select coalesce(split_part(category_code,'.',1),'(null)') as l1,
               count(*) n
        from raw_events group by 1 order by n desc limit 12
    """)

    user_activity = q("""
        select
            quantile_cont(n, 0.5)  as p50, quantile_cont(n, 0.9)  as p90,
            quantile_cont(n, 0.99) as p99, max(n) as max_events
        from (select user_id, count(*) n from raw_events group by 1)
    """).iloc[0].to_dict()

    payload = {
        "overall": {k: str(v) if isinstance(v, pd.Timestamp) else (int(v) if isinstance(v, (int,)) or (hasattr(v, "item") and float(v).is_integer()) else v) for k, v in overall.items()},
        "null_rates": {k: float(v) for k, v in nulls.items()},
        "duplicates": {k: float(v) for k, v in dupes.items()},
        "event_mix": mix.to_dict("records"),
        "vendor_session_quality": {k: float(v) for k, v in vendor.items()},
        "vendor_sessions_spanning_multiple_users": int(multi_user),
        "peak_day": {"date": str(peak["d"]), "events": int(peak["n"]),
                     "vs_median_day": round(float(peak["n"]) / med_day, 2)},
        "median_daily_events": med_day,
        "user_activity_events": {k: float(v) for k, v in user_activity.items()},
        "top_categories": cats.to_dict("records"),
    }
    save_result("s02_profile", payload)

    print(f"  rows {int(overall['rows']):,}  users {int(overall['users']):,}  "
          f"products {int(overall['products']):,}")
    print(f"  window {overall['min_time']} .. {overall['max_time']}")
    print(f"  null category_code {nulls['pct_null_category_code']:.1%} · "
          f"null brand {nulls['pct_null_brand']:.1%} · zero price {nulls['pct_zero_price']:.2%}")
    print(f"  exact duplicate rows {int(dupes['exact_duplicate_rows']):,} ({dupes['pct']:.3%})")
    print(f"  vendor sessions containing a >30min gap: {vendor['pct_with_gap_over_30min']:.1%} "
          f"(max internal gap {vendor['max_internal_gap_hours']:.1f}h)")
    print(f"  peak day {peak['d']} = {float(peak['n'])/med_day:.1f}x the median day")

    # ---- narrative doc ----
    lines = [
        "# Data profile", "",
        f"_Generated by `pipeline/s02_profile.py` · mode: **{CFG['data']['mode']}**_", "",
        "## Shape", "",
        f"| rows | users | products | categories | brands | window |",
        f"|---|---|---|---|---|---|",
        f"| {int(overall['rows']):,} | {int(overall['users']):,} | {int(overall['products']):,} "
        f"| {int(overall['categories']):,} | {int(overall['brands']):,} "
        f"| {overall['min_time']} → {overall['max_time']} |", "",
        "## Event mix", "",
        "| event_type | rows | share |", "|---|---:|---:|",
    ]
    for r in mix.to_dict("records"):
        lines.append(f"| {r['event_type']} | {int(r['n']):,} | {r['share']:.2%} |")
    lines += [
        "", "## Data quality findings", "",
        f"- **Exact duplicate rows:** {int(dupes['exact_duplicate_rows']):,} ({dupes['pct']:.3%}). "
        "Deduped in `stg_events` on the natural event key; the count is reconciled in "
        "`audit_row_reconciliation`.",
        f"- **Missing `category_code`:** {nulls['pct_null_category_code']:.1%} of rows. These are "
        "*kept* and bucketed as `unknown`. Dropping them would silently rebase every category share.",
        f"- **Missing `brand`:** {nulls['pct_null_brand']:.1%}.",
        f"- **Zero-price rows:** {nulls['pct_zero_price']:.2%}. Kept and flagged: they are real "
        "traffic and real conversions, they just cannot be in AOV.",
        f"- **Vendor `user_session` is unreliable:** {vendor['pct_with_gap_over_30min']:.1%} of "
        f"vendor sessions contain an internal gap longer than 30 minutes "
        f"(largest: {vendor['max_internal_gap_hours']:.1f} hours). "
        f"{int(multi_user):,} vendor session ids span more than one `user_id`. "
        "This is the evidence for rebuilding sessions from an inactivity rule — see "
        "`docs/sessionization_decision.md`.",
        f"- **Traffic is not stationary:** the peak day ({peak['d']}) carries "
        f"{float(peak['n'])/med_day:.1f}x the median day's events. Any November average that "
        "ignores this is describing a sale, not a business. Every model and experiment analysis "
        "in this repo flags the Black Friday window explicitly.",
        f"- **Per-user activity is heavily right-skewed:** median "
        f"{user_activity['p50']:.0f} events, p99 {user_activity['p99']:.0f}, "
        f"max {user_activity['max_events']:.0f}. This is why the randomisation unit is the user "
        "and why session-level metrics need cluster-robust variance.",
    ]
    out = ROOT / "docs" / "data_profile.md"
    write_utf8(out, "\n".join(lines) + "\n")
    print(f"  -> wrote {out.relative_to(ROOT)}")
    con.close()


if __name__ == "__main__":
    main()
