{{ config(materialized='table') }}

-- Day grain. This is the ONLY table the BI dashboard reads for trend tiles.
-- It is a few hundred rows. The dashboard must never scan the 110M-row event
-- table to draw a line chart — that is the whole point of having a marts layer.
-- The metric names here are exactly the names in docs/metric_tree.md.

with s as (select * from {{ ref('fct_sessions') }}),

daily as (
    select
        session_date                                            as metric_date,
        count(*)                                                as sessions,
        count(distinct user_id)                                 as active_users,
        sum(n_views)                                            as views,
        sum(n_carts)                                            as carts,
        sum(n_removes)                                          as removes,
        sum(n_purchases)                                        as purchases,
        count(*) filter (where converted)                       as converting_sessions,
        -- Numerator for the CONDITIONAL cart->purchase rate. It must be a subset
        -- of cart_sessions, which "all converting sessions" is not: this dataset
        -- contains purchases with no cart event in the same session, so the old
        -- definition could exceed 100% on days when those were common. A dbt test
        -- caught it on real data; see docs/metric_definitions_note.md.
        count(*) filter (where converted and reached_cart)      as converting_sessions_via_cart,
        count(*) filter (where purchased_without_cart)          as purchase_without_cart_sessions,
        count(distinct user_id) filter (where converted)        as purchasing_users,
        sum(gmv_filled)                                         as gmv,
        sum(n_events)                                           as events,
        avg(duration_seconds)                                   as avg_session_seconds,
        avg(n_events)                                           as avg_events_per_session,
        count(*) filter (where reached_cart)                    as cart_sessions,
        max(is_blackfriday_window::int)::boolean                as is_blackfriday_window
    from s
    group by 1
)

select
    *,
    converting_sessions / nullif(sessions, 0)::double     as session_conversion_rate,
    cart_sessions      / nullif(sessions, 0)::double      as session_cart_rate,
    -- true conditional probability: P(purchase | reached cart), numerator ⊆ denominator
    converting_sessions_via_cart / nullif(cart_sessions, 0)::double as cart_to_purchase_rate,
    -- kept as a diagnostic, explicitly NOT a proportion and never charted as one
    converting_sessions          / nullif(cart_sessions, 0)::double as purchases_per_cart_session,
    purchase_without_cart_sessions
        / nullif(converting_sessions, 0)::double                as share_conversions_without_cart,
    purchasing_users   / nullif(active_users, 0)::double  as user_conversion_rate,
    gmv                / nullif(purchases, 0)             as aov,
    gmv                / nullif(active_users, 0)          as revenue_per_active_user,
    sessions           / nullif(active_users, 0)::double  as sessions_per_user,
    removes            / nullif(carts, 0)::double         as remove_to_cart_ratio
from daily
order by metric_date
