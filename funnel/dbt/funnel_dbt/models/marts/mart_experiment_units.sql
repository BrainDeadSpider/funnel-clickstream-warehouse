{{ config(materialized='table') }}

-- One row per randomisation unit (user), with pre-period covariates and
-- experiment-period outcomes side by side. This is the table the A/A harness,
-- the power calculation and CUPED all read.
--
-- Unit is the USER, not the session. Sessions are not independent: the same
-- person generates many, and a treatment seen once carries into the next visit.
-- Randomising sessions would split one person across both arms, contaminate the
-- comparison, and — because the variance calculation would assume independence —
-- produce standard errors that are too small and p-values that are too happy.
-- The A/A harness measures exactly that failure rather than asserting it.
--
-- Consequence of user-level randomisation with a session-level metric: the
-- primary metric is a RATIO of sums (purchasing sessions / sessions), so its
-- variance needs the delta method. See pipeline/s10_aa_test.py.

with pre as (
    select
        user_id,
        count(*)                                  as pre_sessions,
        count(*) filter (where converted)         as pre_converting_sessions,
        sum(n_purchases)                          as pre_purchases,
        sum(gmv_filled)                           as pre_gmv,
        sum(n_events)                             as pre_events,
        sum(n_views)                              as pre_views,
        max(session_start)                        as pre_last_seen
    from {{ ref('fct_sessions') }}
    where session_start >= '{{ var("pre_period_start") }}'::timestamp
      and session_start <  ('{{ var("pre_period_end") }}'::timestamp + interval 1 day)
    group by user_id
),

exp as (
    select
        user_id,
        count(*)                                  as exp_sessions,
        count(*) filter (where converted)         as exp_converting_sessions,
        sum(n_purchases)                          as exp_purchases,
        sum(gmv_filled)                           as exp_gmv,
        sum(n_events)                             as exp_events,
        sum(n_views)                              as exp_views,
        count(*) filter (where converted and not is_blackfriday_window)
                                                  as exp_converting_sessions_exbf,
        count(*) filter (where not is_blackfriday_window)
                                                  as exp_sessions_exbf
    from {{ ref('fct_sessions') }}
    where session_start >= '{{ var("exp_period_start") }}'::timestamp
      and session_start <  ('{{ var("exp_period_end") }}'::timestamp + interval 1 day)
    group by user_id
)

select
    e.user_id,

    -- outcomes (experiment period)
    e.exp_sessions,
    e.exp_converting_sessions,
    e.exp_purchases,
    e.exp_gmv,
    e.exp_sessions_exbf,
    e.exp_converting_sessions_exbf,
    (e.exp_converting_sessions > 0)                            as exp_converted_user,
    e.exp_converting_sessions / e.exp_sessions::double         as exp_user_session_cvr,

    -- covariates (pre period) — zero-filled, with the fill made explicit
    coalesce(p.pre_sessions, 0)                                as pre_sessions,
    coalesce(p.pre_converting_sessions, 0)                     as pre_converting_sessions,
    coalesce(p.pre_purchases, 0)                               as pre_purchases,
    coalesce(p.pre_gmv, 0.0)                                   as pre_gmv,
    coalesce(p.pre_events, 0)                                  as pre_events,
    coalesce(p.pre_views, 0)                                   as pre_views,
    case when p.pre_sessions > 0
         then p.pre_converting_sessions / p.pre_sessions::double end as pre_user_session_cvr,

    -- CUPED can only reduce variance where a covariate EXISTS. In a marketplace
    -- with heavy new-user inflow a large share of units have no pre-period at
    -- all, and that share is the hard ceiling on how much CUPED can buy you.
    (p.user_id is not null)                                    as has_pre_period,
    date_diff('day', p.pre_last_seen,
              '{{ var("exp_period_start") }}'::timestamp)      as days_since_pre_last_seen

from exp e
left join pre p using (user_id)
