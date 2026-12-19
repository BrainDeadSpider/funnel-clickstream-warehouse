{{ config(materialized='table') }}

-- Session grain. One row per rebuilt session.
--
-- Note `converted` is defined as "contains >= 1 purchase event", i.e. the
-- session-level binary that experiments are powered on. GMV is summed over
-- purchase events only, and zero-price purchases are excluded from AOV but NOT
-- from the conversion numerator — they are still conversions, they just have no
-- revenue attached. Mixing those two up is the most common way a funnel
-- dashboard ends up disagreeing with finance.

with agg as (

    select
        session_key,
        user_id,

        min(event_time) as session_start,
        max(event_time) as session_end,
        date_diff('second', min(event_time), max(event_time)) as duration_seconds,

        count(*)                                                  as n_events,
        count(*) filter (where event_type = 'view')               as n_views,
        count(*) filter (where event_type = 'cart')               as n_carts,
        count(*) filter (where event_type = 'remove_from_cart')   as n_removes,
        count(*) filter (where event_type = 'purchase')           as n_purchases,

        count(distinct product_id)                                as n_distinct_products,
        count(distinct category_id)                               as n_distinct_categories,
        count(distinct brand)                                     as n_distinct_brands,

        sum(price) filter (where event_type = 'purchase')         as gmv,
        sum(price) filter (where event_type = 'purchase' and price > 0) as gmv_nonzero,
        count(*) filter (where event_type = 'purchase' and price > 0)   as n_purchases_priced,

        median(price) filter (where event_type = 'view')          as median_view_price,
        max(price)    filter (where event_type = 'view')          as max_view_price,

        avg(intra_session_gap_seconds)                            as mean_gap_seconds,
        count(distinct vendor_session_id)                         as n_vendor_sessions_spanned,
        any_value(vendor_session_id)                              as first_vendor_session_id

    from {{ ref('fct_events') }}
    group by session_key, user_id

)

select
    a.*,
    coalesce(a.gmv, 0.0)                                     as gmv_filled,
    (a.n_purchases > 0)                                      as converted,
    (a.n_carts > 0)                                          as reached_cart,
    (a.n_purchases > 0 and a.n_carts = 0)                    as purchased_without_cart,
    case when a.n_purchases_priced > 0
         then a.gmv_nonzero / a.n_purchases_priced end        as aov,
    cast(a.session_start as date)                            as session_date,
    date_trunc('week', a.session_start)                      as session_week,
    extract(hour from a.session_start)                       as start_hour,
    extract(dow  from a.session_start)                       as start_dow,
    (extract(dow from a.session_start) in (0, 6))            as is_weekend,
    (a.session_start >= '{{ var("bf_start") }}'::timestamp
     and a.session_start < '{{ var("bf_end") }}'::timestamp) as is_blackfriday_window
from agg a
