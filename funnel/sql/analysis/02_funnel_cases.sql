-- =============================================================================
-- SQL cases: funnel, attribution, retention, cross-sell
--
-- Run:  duckdb data/funnel.duckdb -c ".read sql/analysis/02_funnel_cases.sql"
-- =============================================================================


-- -----------------------------------------------------------------------------
-- CASE 8. "Build the funnel. Now build it again, correctly."
--
-- The loose funnel asks whether a session contained each event type. The ordered
-- funnel requires the same product, in sequence. Reporting both, and the gap
-- between them, is the difference between a dashboard and an analysis.
-- -----------------------------------------------------------------------------
select
    count(*)                                                     as session_product_pairs,
    count(*) filter (where viewed)                               as viewed,
    count(*) filter (where carted)                               as carted_loose,
    count(*) filter (where view_then_cart)                       as carted_ordered,
    count(*) filter (where purchased)                            as purchased_loose,
    count(*) filter (where ordered_full_funnel)                  as purchased_ordered,
    count(*) filter (where purchase_without_cart)                as purchased_with_no_cart_event,
    1 - count(*) filter (where ordered_full_funnel)
        / nullif(count(*) filter (where purchased), 0)::double   as overstatement_of_loose_funnel
from fct_session_product;


-- -----------------------------------------------------------------------------
-- CASE 9. "What share of purchases were decided in an earlier session?"
--
-- Session-scoped conversion structurally understates the funnel. This is the
-- query that turns that from an opinion into a number, and it sets the minimum
-- sensible duration for any conversion experiment.
-- -----------------------------------------------------------------------------
select
    count(*) filter (where ever_purchased)                          as purchased_pairs,
    count(*) filter (where ever_purchased and n_sessions_touching > 1) as spanned_sessions,
    count(*) filter (where ever_purchased and n_sessions_touching > 1)
        / nullif(count(*) filter (where ever_purchased), 0)::double  as pct_cross_session,
    median(hours_view_to_purchase) filter (where viewed_then_purchased)   as median_hours,
    quantile_cont(hours_view_to_purchase, 0.9)
        filter (where viewed_then_purchased)                        as p90_hours
from fct_user_product_journey;


-- -----------------------------------------------------------------------------
-- CASE 10. "First-touch vs last-touch: which category gets credit for a purchase?"
--
-- Attribution as a SQL problem. FIRST_VALUE / LAST_VALUE with an explicit frame —
-- the classic bug is that LAST_VALUE defaults to a frame ending at the CURRENT
-- ROW, so without `rows between unbounded preceding and unbounded following` it
-- silently returns the current row instead of the last one.
-- -----------------------------------------------------------------------------
with sess as (
    select session_key, event_time, event_type, coalesce(category_l1, 'unknown') as cat,
           first_value(coalesce(category_l1, 'unknown')) over (
               partition by session_key order by event_time
               rows between unbounded preceding and unbounded following) as first_touch_cat,
           last_value(coalesce(category_l1, 'unknown')) over (
               partition by session_key order by event_time
               rows between unbounded preceding and unbounded following) as last_touch_cat
    from fct_events
)
select first_touch_cat, last_touch_cat,
       count(*) filter (where event_type = 'purchase') as purchases
from sess
group by 1, 2
having count(*) filter (where event_type = 'purchase') > 0
order by purchases desc
limit 15;


-- -----------------------------------------------------------------------------
-- CASE 11. "Weekly cohort retention as a triangle."
--
-- Note the filter: only cells the observation window could actually observe.
-- A cohort acquired in the last week has had no opportunity to be retained at
-- offset 3, and filling that with 0 makes every recent cohort look like churn.
-- -----------------------------------------------------------------------------
select cohort_week, cohort_size,
       max(case when week_offset = 0 then retention_rate end) as w0,
       max(case when week_offset = 1 then retention_rate end) as w1,
       max(case when week_offset = 2 then retention_rate end) as w2,
       max(case when week_offset = 3 then retention_rate end) as w3,
       max(case when week_offset = 4 then retention_rate end) as w4
from fct_cohort_retention_weekly
where cohort_week_complete
group by cohort_week, cohort_size
order by cohort_week;


-- -----------------------------------------------------------------------------
-- CASE 12. "Which product pairs get bought together?" (self-join on a fact table)
--
-- Market-basket at session grain. The `a.product_id < b.product_id` predicate is
-- doing two jobs: dropping self-pairs and dropping mirror duplicates. Interviewers
-- watch for whether you write it or write DISTINCT and hope.
-- -----------------------------------------------------------------------------
with purch as (
    select distinct session_key, product_id
    from fct_events where event_type = 'purchase'
)
select a.product_id as product_a, b.product_id as product_b,
       count(*) as sessions_together
from purch a
join purch b
  on a.session_key = b.session_key
 and a.product_id < b.product_id
group by 1, 2
having count(*) >= 2
order by sessions_together desc
limit 15;


-- -----------------------------------------------------------------------------
-- CASE 13. "Rank users into deciles by spend and describe each decile."
--
-- NTILE plus aggregation. The follow-up is always "what if there are ties or
-- fewer rows than buckets" — NTILE distributes remainder rows into the earliest
-- buckets, which is worth knowing before you are asked.
-- -----------------------------------------------------------------------------
with u as (
    select user_id, sum(gmv_filled) as gmv, count(*) as sessions,
           sum(n_purchases) as purchases
    from fct_sessions group by user_id
),
d as (select *, ntile(10) over (order by gmv desc) as spend_decile from u)
select spend_decile,
       count(*) as users,
       sum(gmv) as gmv,
       sum(gmv) / sum(sum(gmv)) over () as share_of_gmv,
       avg(sessions) as avg_sessions,
       avg(purchases) as avg_purchases
from d
group by spend_decile
order by spend_decile;
