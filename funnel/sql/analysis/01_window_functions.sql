-- =============================================================================
-- SQL cases: window functions
--
-- These are written as interview prompts against this warehouse. They exist for
-- two reasons: they are the SQL an analyst interview actually asks for, and
-- running them against your own data means the answer to "walk me through a
-- complex query you wrote" is a query you can still explain.
--
-- Run:  duckdb data/funnel.duckdb -c ".read sql/analysis/01_window_functions.sql"
-- =============================================================================


-- -----------------------------------------------------------------------------
-- CASE 1. "Sessionize this event stream." (the classic, asked verbatim)
--
-- A new session starts when a user has been inactive for more than 30 minutes.
-- The pattern: LAG for the gap, a boolean for the boundary, a running SUM of that
-- boolean for the session number. Once you see it as "cumulative sum of a flag"
-- you never forget it.
-- -----------------------------------------------------------------------------
with lagged as (
    select user_id, event_time, event_type,
           lag(event_time) over (partition by user_id order by event_time) as prev_time
    from fct_events
),
flagged as (
    select *,
           case when prev_time is null
                  or date_diff('second', prev_time, event_time) > 1800
                then 1 else 0 end as is_new_session
    from lagged
)
select user_id, event_time, event_type,
       sum(is_new_session) over (partition by user_id
                                 order by event_time
                                 rows between unbounded preceding and current row) as session_number
from flagged
order by user_id, event_time
limit 20;


-- -----------------------------------------------------------------------------
-- CASE 2. "Top 3 products by purchases within each category."
--
-- Top-N-per-group. RANK vs DENSE_RANK vs ROW_NUMBER is the follow-up: ROW_NUMBER
-- breaks ties arbitrarily, RANK skips numbers after a tie, DENSE_RANK does not.
-- For "top 3" with ties you usually want RANK and to accept more than 3 rows.
-- -----------------------------------------------------------------------------
select category_l1, product_id, brand, n_purchases, rn
from (
    select coalesce(category_l1, 'unknown') as category_l1,
           product_id, brand, n_purchases,
           rank() over (partition by coalesce(category_l1, 'unknown')
                        order by n_purchases desc) as rn
    from dim_product
    where n_purchases > 0
)
where rn <= 3
order by category_l1, rn;


-- -----------------------------------------------------------------------------
-- CASE 3. "Running total of revenue, and each day's share of the month."
--
-- Two frames in one query: an unbounded-preceding cumulative sum and a partition
-- -wide total. The trap is forgetting that a plain SUM() OVER (PARTITION BY ...)
-- with no ORDER BY spans the whole partition, which is exactly what you want for
-- the denominator and exactly wrong for the numerator.
-- -----------------------------------------------------------------------------
select metric_date,
       gmv,
       sum(gmv) over (order by metric_date
                      rows between unbounded preceding and current row) as running_gmv,
       sum(gmv) over (partition by date_trunc('month', metric_date))    as month_gmv,
       gmv / nullif(sum(gmv) over (partition by date_trunc('month', metric_date)), 0)
                                                                        as share_of_month
from agg_daily_metrics
order by metric_date;


-- -----------------------------------------------------------------------------
-- CASE 4. "Week-over-week growth in conversion rate, in percentage points."
--
-- LAG with a comparison. The subtlety interviewers probe: a ratio of ratios is
-- not a percentage-point difference. Report both and say which is which.
-- -----------------------------------------------------------------------------
with wk as (
    select date_trunc('week', metric_date) as wk,
           sum(converting_sessions) as conv, sum(sessions) as sess
    from agg_daily_metrics group by 1
)
select wk,
       conv / sess::double                                        as cvr,
       lag(conv / sess::double) over (order by wk)                as prev_cvr,
       (conv / sess::double)
         - lag(conv / sess::double) over (order by wk)            as delta_pp,
       (conv / sess::double)
         / nullif(lag(conv / sess::double) over (order by wk), 0) - 1 as relative_change
from wk order by wk;


-- -----------------------------------------------------------------------------
-- CASE 5. "Longest streak of consecutive active days per user." (gaps and islands)
--
-- The trick: date minus row_number is constant within a consecutive run, so it
-- becomes a grouping key. This one gets asked because it looks impossible until
-- you have seen it once.
-- -----------------------------------------------------------------------------
with days as (
    select distinct user_id, session_date from fct_sessions
),
grouped as (
    select user_id, session_date,
           session_date - (row_number() over (partition by user_id
                                              order by session_date))::int as grp
    from days
)
select user_id, count(*) as streak_days,
       min(session_date) as streak_start, max(session_date) as streak_end
from grouped
group by user_id, grp
order by streak_days desc, user_id
limit 15;


-- -----------------------------------------------------------------------------
-- CASE 6. "For each user, time between their first and second purchase."
--
-- Self-join-free ordering with ROW_NUMBER, then conditional aggregation. Ask what
-- happens to users with one purchase: they should appear with NULL, not vanish,
-- unless the question says otherwise.
-- -----------------------------------------------------------------------------
with purchases as (
    select user_id, event_time,
           row_number() over (partition by user_id order by event_time) as purchase_seq
    from fct_events
    where event_type = 'purchase'
)
select user_id,
       max(case when purchase_seq = 1 then event_time end) as first_purchase,
       max(case when purchase_seq = 2 then event_time end) as second_purchase,
       date_diff('hour',
                 max(case when purchase_seq = 1 then event_time end),
                 max(case when purchase_seq = 2 then event_time end)) as hours_between
from purchases
where purchase_seq <= 2
group by user_id
having max(purchase_seq) = 2
order by hours_between
limit 15;


-- -----------------------------------------------------------------------------
-- CASE 7. "Median session length per category, without using MEDIAN()."
--
-- Percentile by hand with NTILE / ROW_NUMBER. Worth being able to do because
-- plenty of SQL dialects in interviews do not have a percentile function, and
-- because it forces you to say what a median of an even-sized set is.
-- -----------------------------------------------------------------------------
with s as (
    select coalesce(e.category_l1, 'unknown') as category_l1,
           s.session_key, s.duration_seconds
    from fct_sessions s
    join (select distinct session_key, category_l1 from fct_events) e using (session_key)
),
ranked as (
    select category_l1, duration_seconds,
           row_number() over (partition by category_l1 order by duration_seconds) as rn,
           count(*)     over (partition by category_l1)                           as n
    from s
)
select category_l1, avg(duration_seconds) as median_duration_seconds, max(n) as n_sessions
from ranked
where rn in ((n + 1) / 2, (n + 2) / 2)     -- handles odd and even n
group by category_l1
order by n_sessions desc;
