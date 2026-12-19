{{ config(materialized='table') }}

-- Session x product grain: the ORDERED funnel.
--
-- The lazy funnel asks "did this session contain a view, a cart, a purchase?"
-- and reports three shrinking numbers. That is presence, not sequence: it counts
-- a session that bought product A and separately viewed product B as a complete
-- funnel. This model requires view -> cart -> purchase on the SAME product in
-- the right time order, and keeps the loose version alongside so the gap between
-- them is measurable instead of assumed.

with sp as (

    select
        session_key,
        user_id,
        product_id,
        min(event_time) filter (where event_type = 'view')             as first_view_at,
        min(event_time) filter (where event_type = 'cart')             as first_cart_at,
        min(event_time) filter (where event_type = 'remove_from_cart') as first_remove_at,
        min(event_time) filter (where event_type = 'purchase')         as first_purchase_at,
        count(*) filter (where event_type = 'view')                    as n_views,
        count(*) filter (where event_type = 'cart')                    as n_carts,
        count(*) filter (where event_type = 'purchase')                as n_purchases,
        max(price) filter (where event_type = 'purchase')              as purchase_price
    from {{ ref('fct_events') }}
    group by session_key, user_id, product_id

)

select
    *,
    (first_view_at     is not null) as viewed,
    (first_cart_at     is not null) as carted,
    (first_purchase_at is not null) as purchased,

    (first_view_at is not null and first_cart_at is not null
        and first_cart_at >= first_view_at)                  as view_then_cart,
    (first_cart_at is not null and first_purchase_at is not null
        and first_purchase_at >= first_cart_at)              as cart_then_purchase,
    (first_view_at is not null and first_cart_at is not null and first_purchase_at is not null
        and first_cart_at >= first_view_at
        and first_purchase_at >= first_cart_at)              as ordered_full_funnel,

    -- the honest data quirk: purchases that arrive with no cart event at all
    (first_purchase_at is not null and first_cart_at is null) as purchase_without_cart,

    date_diff('second', first_view_at, first_cart_at)         as seconds_view_to_cart,
    date_diff('second', first_cart_at, first_purchase_at)     as seconds_cart_to_purchase
from sp
