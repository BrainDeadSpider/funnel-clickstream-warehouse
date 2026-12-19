{{ config(materialized='table') }}

-- Strictly-prior user history, one row per session.
--
-- THIS MODEL IS THE LEAKAGE CONTROL. The obvious way to build "how many times
-- has this user bought?" is a group-by over the whole table, which leaks the
-- future into every training row and inflates offline metrics beautifully.
-- Instead every aggregate uses an expanding window frame that EXCLUDES the
-- current row: `rows between unbounded preceding and 1 preceding`.
-- At serve time you would know exactly these values and nothing more.

with s as (

    select
        session_key,
        user_id,
        session_start,
        session_end,
        n_purchases,
        gmv,
        converted
    from {{ ref('fct_sessions') }}

)

select
    session_key,
    user_id,
    session_start,

    coalesce(count(*)      over w, 0) as prior_sessions,
    coalesce(sum(case when converted then 1 else 0 end) over w, 0) as prior_converted_sessions,
    coalesce(sum(n_purchases) over w, 0) as prior_purchases,
    coalesce(sum(gmv)      over w, 0.0) as prior_gmv,

    case when count(*) over w > 0
         then sum(case when converted then 1 else 0 end) over w / count(*) over w::double
    end as prior_conversion_rate,

    date_diff('second', max(session_end) over w, session_start) as seconds_since_prev_session,

    (count(*) over w = 0) as is_first_session

from s
window w as (
    partition by user_id
    order by session_start, session_key
    rows between unbounded preceding and 1 preceding
)
