{{ config(materialized='table') }}

-- Event grain, session-stamped. This is the table every ad-hoc SQL case is
-- written against, so it carries the two columns people always need and always
-- recompute by hand: position within the session, and seconds into the session.
--
-- The wide columns (category, brand, price, vendor session id) are re-attached
-- here rather than being carried through the sessionization window — see the
-- memory note in int_events_sessionized. The join key is the natural event key,
-- which stg_events has already made unique, so this is a 1:1 hash join.

with joined as (

    select
        s.event_time,
        s.event_type,
        s.user_id,
        z.session_key,
        s.product_id,
        s.category_id,
        s.category_code,
        s.category_l1,
        s.category_l2,
        s.brand,
        s.price,
        s.is_zero_price,
        s.vendor_session_id,
        z.intra_session_gap_seconds
    from {{ ref('stg_events') }} s
    join {{ ref('int_events_sessionized') }} z
      on  s.user_id    = z.user_id
      and s.event_time = z.event_time
      and s.event_type = z.event_type
      and s.product_id = z.product_id

)

select
    *,
    row_number() over (
        partition by session_key
        order by event_time, event_type, product_id
    ) as session_event_seq,

    date_diff('second',
              min(event_time) over (partition by session_key),
              event_time) as seconds_into_session,

    cast(event_time as date)        as event_date,
    date_trunc('week', event_time)  as event_week,
    extract(hour from event_time)   as event_hour,
    extract(dow  from event_time)   as event_dow
from joined
