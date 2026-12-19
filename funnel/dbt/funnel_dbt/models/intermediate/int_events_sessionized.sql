{{ config(materialized='table') }}

-- Rebuild sessions from an inactivity rule.
--
-- Why not the shipped `user_session`? Because it is wrong often enough to
-- matter: it misses real boundaries, so single "sessions" span hours. Every
-- session-grain metric downstream inherits that error. s04 quantifies the
-- disagreement; this model is the fix.
--
-- ---------------------------------------------------------------------------
-- MEMORY DESIGN. This is the most expensive operation in the project: a window
-- over every event, ordered within user. Two things keep it inside a laptop's
-- RAM at 110M rows, and both are deliberate.
--
-- 1. NARROW PAYLOAD. The window projects only the four columns it actually
--    needs to order by and identify a row. The earlier version selected `*`,
--    which dragged category_code, brand, vendor_session_id and source_file —
--    wide, mostly-unique strings — through the sort for all 110M rows. The wide
--    columns are re-attached afterwards in fct_events with a hash join, which
--    spills far more gracefully than a sort does.
--
-- 2. BUCKETING BY USER. Sessions never span users, so partitioning the work by
--    a hash of user_id is exact rather than an approximation. Each bucket sorts
--    ~1/N of the data, which bounds peak memory instead of hoping the spill
--    keeps up. Set `sessionize_buckets: 1` in config.yml to disable.
--
-- The tie-break `(event_time, event_type, product_id)` is not cosmetic:
-- clickstreams contain thousands of same-second events per user, and a
-- non-deterministic order makes the whole build unreproducible.
-- ---------------------------------------------------------------------------

{% set n_buckets = var('sessionize_buckets', 1) | int %}

with base as (

    select
        user_id,
        event_time,
        event_type,
        product_id,
        {% if n_buckets > 1 %}
        abs(hash(user_id)) % {{ n_buckets }} as _bucket
        {% else %}
        0 as _bucket
        {% endif %}
    from {{ ref('stg_events') }}

),

lagged as (

    select
        *,
        date_diff('second',
                  lag(event_time) over (
                      partition by _bucket, user_id
                      order by event_time, event_type, product_id),
                  event_time) as gap_seconds,
        lag(event_time) over (
            partition by _bucket, user_id
            order by event_time, event_type, product_id) as prev_event_time
    from base

),

sequenced as (

    select
        *,
        sum(case when prev_event_time is null
                   or gap_seconds > {{ var('inactivity_seconds') }}
                 then 1 else 0 end)
        over (partition by _bucket, user_id
              order by event_time, event_type, product_id
              rows between unbounded preceding and current row) as session_seq
    from lagged

)

select
    user_id,
    event_time,
    event_type,
    product_id,
    prev_event_time,
    gap_seconds,
    case when prev_event_time is null
           or gap_seconds > {{ var('inactivity_seconds') }}
         then 1 else 0 end                                        as is_session_start,
    session_seq,
    user_id::varchar || '-' || lpad(session_seq::varchar, 7, '0') as session_key,
    -- null out the gap at a boundary: it is a between-session gap, not an
    -- intra-session one, and averaging the two together is a classic silent bug.
    case when prev_event_time is null
           or gap_seconds > {{ var('inactivity_seconds') }}
         then null else gap_seconds end                           as intra_session_gap_seconds
from sequenced
