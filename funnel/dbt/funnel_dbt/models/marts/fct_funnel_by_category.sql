{{ config(materialized='table') }}

-- Funnel cut by top-level category. Cuts are where funnel dashboards earn their
-- keep: the aggregate rate is an average of very different businesses.
-- Rows with no category_code are reported as 'unknown' rather than dropped —
-- roughly a third of this catalogue has no taxonomy, and silently excluding it
-- would make every category share wrong.

with sp as (

    select
        coalesce(e.category_l1, 'unknown') as category_l1,
        sp.session_key,
        sp.product_id,
        sp.viewed, sp.carted, sp.purchased,
        sp.view_then_cart, sp.cart_then_purchase, sp.ordered_full_funnel,
        sp.purchase_without_cart,
        sp.seconds_view_to_cart,
        sp.seconds_cart_to_purchase
    from {{ ref('fct_session_product') }} sp
    join (select distinct product_id, category_l1 from {{ ref('dim_product') }}) e
      using (product_id)

)

select
    category_l1,
    count(*)                                          as session_product_pairs,
    count(*) filter (where viewed)                    as viewed_pairs,
    count(*) filter (where carted)                    as carted_pairs,
    count(*) filter (where purchased)                 as purchased_pairs,
    count(*) filter (where view_then_cart)            as ordered_view_to_cart,
    count(*) filter (where ordered_full_funnel)       as ordered_full_funnel_pairs,
    count(*) filter (where purchase_without_cart)     as purchase_without_cart_pairs,

    count(*) filter (where carted)    / nullif(count(*) filter (where viewed), 0)::double as view_to_cart_rate,
    count(*) filter (where purchased) / nullif(count(*) filter (where carted), 0)::double as cart_to_purchase_rate,
    count(*) filter (where purchased) / nullif(count(*) filter (where viewed), 0)::double as view_to_purchase_rate,

    median(seconds_view_to_cart)                      as median_seconds_view_to_cart,
    median(seconds_cart_to_purchase)                  as median_seconds_cart_to_purchase
from sp
group by category_l1
order by session_product_pairs desc
