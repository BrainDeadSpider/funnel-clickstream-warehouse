{{ config(materialized='table') }}

-- Raw -> staging reconciliation, by reason.
--
-- "How many rows did you drop?" is asked in every data interview and answered
-- badly in most of them. This model turns the answer into one query result that
-- always sums back to the raw count. If it ever stops summing, a dbt test fails.
--
-- COUNTED WITH AGGREGATES, NOT A WINDOW. Detecting duplicates with
-- `row_number() over (partition by <5 columns>)` sorts the entire 110M-row table
-- a second time purely to produce a handful of counts — it was the single
-- slowest model in the build. `count(*) - count(distinct ...)` on a grouped
-- subquery answers the same question with a hash aggregate that streams.

with filtered as (

    select
        event_time, event_type, product_id, user_id, price,
        (user_id is null or product_id is null)                as is_missing_key,
        (price < 0)                                            as is_negative_price,
        (event_time <  '{{ var("window_start") }}'::timestamp
          or event_time >= ('{{ var("window_end") }}'::timestamp + interval 1 day))
                                                               as is_outside_window,
        (lower(trim(event_type)) not in
            ('view','cart','remove_from_cart','purchase')
          or event_type is null)                               as is_bad_event_type
    from {{ source('raw', 'raw_events') }}

),

-- rows that survive every filter; duplicates among THESE are what staging collapses
surviving as (

    select event_time, event_type, product_id, user_id, price
    from filtered
    where not is_missing_key
      and not is_negative_price
      and not is_outside_window
      and not is_bad_event_type

),

dup_count as (

    select
        (select count(*) from surviving)
        - (select count(*) from (
              select 1 from surviving
              group by event_time, event_type, product_id, user_id, price)) as dropped_exact_duplicate

),

counts as (

    select
        count(*)                                              as raw_rows,
        count(*) filter (where is_bad_event_type)             as dropped_bad_event_type,
        count(*) filter (where not is_bad_event_type
                           and is_missing_key)                as dropped_missing_key,
        count(*) filter (where not is_bad_event_type
                           and not is_missing_key
                           and is_negative_price)             as dropped_negative_price,
        count(*) filter (where not is_bad_event_type
                           and not is_missing_key
                           and not is_negative_price
                           and is_outside_window)             as dropped_outside_window
    from filtered

)

select
    c.raw_rows,
    d.dropped_exact_duplicate,
    c.dropped_bad_event_type,
    c.dropped_missing_key,
    c.dropped_negative_price,
    c.dropped_outside_window,
    (select count(*) from {{ ref('stg_events') }})            as staged_rows,
    c.raw_rows - d.dropped_exact_duplicate - c.dropped_bad_event_type
      - c.dropped_missing_key - c.dropped_negative_price
      - c.dropped_outside_window                              as expected_staged_rows,
    (d.dropped_exact_duplicate + c.dropped_bad_event_type + c.dropped_missing_key
      + c.dropped_negative_price + c.dropped_outside_window)
      / nullif(c.raw_rows, 0)::double                         as pct_dropped
from counts c
cross join dup_count d
