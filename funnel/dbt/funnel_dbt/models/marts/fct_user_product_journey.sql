{{ config(materialized='table') }}

-- User x product across the WHOLE window, not within a session.
--
-- Session-scoped funnels systematically understate conversion because real
-- purchase journeys straddle sessions: browse on Tuesday, buy on Thursday.
-- This mart is how we quantify that understatement instead of hand-waving it,
-- and it produces the time-to-purchase distribution the memo leans on.

with up as (

    select
        user_id,
        product_id,
        min(event_time) filter (where event_type = 'view')     as first_view_at,
        min(event_time) filter (where event_type = 'cart')     as first_cart_at,
        min(event_time) filter (where event_type = 'purchase') as first_purchase_at,
        count(distinct session_key)                            as n_sessions_touching,
        count(distinct session_key) filter (where event_type = 'view') as n_sessions_viewed
    from {{ ref('fct_events') }}
    group by user_id, product_id

)

select
    *,
    (first_purchase_at is not null)                                   as ever_purchased,
    (first_view_at is not null and first_purchase_at is not null
        and first_purchase_at >= first_view_at)                       as viewed_then_purchased,
    date_diff('second', first_view_at, first_purchase_at)             as seconds_view_to_purchase,
    date_diff('hour',   first_view_at, first_purchase_at)             as hours_view_to_purchase
from up
