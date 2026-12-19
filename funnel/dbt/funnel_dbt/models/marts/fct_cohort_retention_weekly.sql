{{ config(materialized='table') }}

-- Weekly cohort retention, truncation-aware.
--
-- The standard cohort triangle is wrong in a way that is easy to miss and
-- embarrassing to have pointed out: a cohort that first appeared in the last
-- week of the window has had no OPPORTUNITY to be retained at offset 3. Filling
-- that cell with 0 makes recent cohorts look like they churned instantly, and
-- makes the whole grid trend downward regardless of the truth.
--
-- Here every cell carries `is_observable`. A cell is observable only if the
-- entire offset-week fits inside the observation window. Non-observable cells
-- are emitted with a NULL rate so any chart built on this table shows a hole
-- rather than a lie. `cohort_week_complete` separately flags the first and last
-- cohort weeks, which are clipped by the window edges and therefore have
-- artificially small cohort sizes.

with bounds as (
    select
        '{{ var("window_start") }}'::timestamp as win_start,
        ('{{ var("window_end") }}'::timestamp + interval 1 day) as win_end
),

user_first as (
    select
        user_id,
        min(session_start) as first_seen_at,
        date_trunc('week', min(session_start)) as cohort_week
    from {{ ref('fct_sessions') }}
    group by user_id
),

user_weeks as (
    select distinct
        s.user_id,
        date_trunc('week', s.session_start) as active_week
    from {{ ref('fct_sessions') }} s
),

joined as (
    select
        f.cohort_week,
        f.user_id,
        uw.active_week,
        date_diff('week', f.cohort_week, uw.active_week) as week_offset
    from user_first f
    join user_weeks uw using (user_id)
),

cohort_sizes as (
    select cohort_week, count(*) as cohort_size
    from user_first
    group by cohort_week
),

-- every (cohort, offset) cell we could conceivably report
grid as (
    select
        c.cohort_week,
        c.cohort_size,
        o.week_offset
    from cohort_sizes c
    cross join (
        select unnest(generate_series(0, 12)) as week_offset
    ) o
),

counted as (
    select
        g.cohort_week,
        g.cohort_size,
        g.week_offset,
        count(distinct j.user_id) as retained_users
    from grid g
    left join joined j
        on j.cohort_week = g.cohort_week
       and j.week_offset = g.week_offset
    group by 1, 2, 3
)

select
    c.cohort_week,
    c.week_offset,
    c.cohort_size,
    -- the offset-week window this cell measures
    c.cohort_week + (c.week_offset * interval 7 day)                     as offset_week_start,
    c.cohort_week + ((c.week_offset + 1) * interval 7 day)               as offset_week_end,

    (c.cohort_week + ((c.week_offset + 1) * interval 7 day) <= b.win_end
     and c.cohort_week >= b.win_start - interval 7 day)                  as is_observable,

    (c.cohort_week >= b.win_start
     and c.cohort_week + interval 7 day <= b.win_end)                    as cohort_week_complete,

    case when c.cohort_week + ((c.week_offset + 1) * interval 7 day) <= b.win_end
         then c.retained_users end                                       as retained_users,

    case when c.cohort_week + ((c.week_offset + 1) * interval 7 day) <= b.win_end
         then c.retained_users / nullif(c.cohort_size, 0)::double end    as retention_rate

from counted c
cross join bounds b
order by cohort_week, week_offset
