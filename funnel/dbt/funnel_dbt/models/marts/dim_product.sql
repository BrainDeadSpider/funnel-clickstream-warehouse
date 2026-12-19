{{ config(materialized='table') }}

-- Product dimension. Price is NOT static in this dump (markdowns, especially in
-- the Black Friday window), so we keep the observed range as well as the modal
-- price rather than pretending there is one true price per SKU.

select
    product_id,
    any_value(category_id)                                   as category_id,
    mode(category_code)                                      as category_code,
    mode(category_l1)                                        as category_l1,
    mode(brand)                                              as brand,
    count(*)                                                 as n_events,
    count(*) filter (where event_type = 'view')               as n_views,
    count(*) filter (where event_type = 'cart')               as n_carts,
    count(*) filter (where event_type = 'purchase')           as n_purchases,
    min(price) filter (where price > 0)                       as min_price,
    max(price)                                                as max_price,
    median(price) filter (where price > 0)                    as median_price,
    max(price) filter (where price > 0)
      - min(price) filter (where price > 0)                   as price_spread,
    min(event_time)                                           as first_seen_at,
    max(event_time)                                           as last_seen_at
from {{ ref('fct_events') }}
group by product_id
