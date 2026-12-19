{{ config(materialized='table') }}

-- Purchase-propensity training table. EARLY-SESSION prediction.
--
-- The framing is the whole design. "Will this session convert?" computed from
-- the finished session is a question nobody can act on and a model that is
-- trivially leaky — the cart event that predicts the purchase happened two
-- seconds before it. The deployable question is: given only the first few
-- moments of a live session, will it end in a purchase? That gives an
-- intervention window (a nudge, a coupon, a support prompt) and it makes the
-- leakage cut a concrete timestamp instead of a promise.
--
-- The cut:
--   cutoff_at = min( timestamp of the Kth event , session_start + T minutes )
--   features  = events with event_time <= cutoff_at
--   label     = a purchase exists with event_time >  cutoff_at
--
-- Eligibility rules, each one removing a class of nonsense rather than tuning
-- the metric:
--   * >= {{ var('ml_min_events') }} events before the cutoff — otherwise there
--     is no signal, only a prior.
--   * no purchase at or before the cutoff — the session has already converted,
--     there is nothing left to predict.
--
-- Two columns exist purely so the leakage cut can be TESTED, not asserted:
-- max_feature_event_time and first_purchase_at. tests/assert_no_feature_leakage
-- .sql and tests/assert_label_strictly_after_cutoff.sql fail the build if either
-- invariant breaks. Leakage control belongs in CI, not in a notebook comment.

with sessions as (

    select * from {{ ref('fct_sessions') }}
    where n_events >= {{ var('ml_min_events') }}

),

events as (

    select
        e.session_key,
        e.user_id,
        e.event_time,
        e.event_type,
        e.product_id,
        e.category_id,
        e.category_l1,
        e.brand,
        e.price,
        e.session_event_seq,
        e.seconds_into_session
    from {{ ref('fct_events') }} e
    join sessions s using (session_key)

),

cutoffs as (

    select
        s.session_key,
        s.session_start,
        -- timestamp of the Kth event, if the session got that far
        min(e.event_time) filter (where e.session_event_seq = {{ var('ml_cutoff_events') }})
                                                              as kth_event_at,
        s.session_start + interval {{ var('ml_cutoff_minutes') }} minute
                                                              as time_cutoff_at
    from sessions s
    left join events e using (session_key)
    group by s.session_key, s.session_start

),

cutoff_at as (

    select
        session_key,
        session_start,
        least(coalesce(kth_event_at, time_cutoff_at), time_cutoff_at) as cutoff_at
    from cutoffs

),

feature_events as (

    select e.*, c.cutoff_at, c.session_start
    from events e
    join cutoff_at c using (session_key)
    where e.event_time <= c.cutoff_at

),

-- everything the model is allowed to see
pre_agg as (

    select
        fe.session_key,
        any_value(fe.user_id)                                    as user_id,
        any_value(fe.session_start)                              as session_start,
        any_value(fe.cutoff_at)                                  as cutoff_at,
        max(fe.event_time)                                       as max_feature_event_time,

        count(*)                                                 as f_n_events,
        count(*) filter (where fe.event_type = 'view')           as f_n_views,
        count(*) filter (where fe.event_type = 'cart')           as f_n_carts,
        count(*) filter (where fe.event_type = 'remove_from_cart') as f_n_removes,

        count(distinct fe.product_id)                            as f_n_products,
        count(distinct fe.category_id)                           as f_n_categories,
        count(distinct fe.brand)                                 as f_n_brands,
        count(*) filter (where fe.brand is null)                 as f_n_missing_brand,
        count(*) filter (where fe.category_l1 is null)           as f_n_missing_category,

        max(fe.seconds_into_session)                             as f_span_seconds,
        avg(fe.price)                                            as f_mean_price,
        max(fe.price)                                            as f_max_price,
        min(fe.price)                                            as f_min_price,
        sum(fe.price)                                            as f_sum_price,
        stddev_pop(fe.price)                                     as f_std_price,
        any_value(fe.category_l1)                                as f_first_category_l1,
        any_value(fe.category_id)                                as f_first_category_id,

        -- price relative to the category norm, using TRAIN-WINDOW medians only
        avg(fe.price / nullif(cp.median_price_train, 0))         as f_price_vs_category_median,
        max(fe.price / nullif(cp.p90_price_train, 0))            as f_max_price_vs_category_p90

    from feature_events fe
    left join {{ ref('dim_category_price_train') }} cp using (category_id)
    group by fe.session_key

),

-- everything the model is NOT allowed to see, kept only to build the label
post as (

    select
        c.session_key,
        min(e.event_time) filter (where e.event_type = 'purchase')  as first_purchase_at,
        count(*) filter (where e.event_type = 'purchase'
                           and e.event_time >  c.cutoff_at)         as n_purchases_after_cutoff,
        count(*) filter (where e.event_type = 'purchase'
                           and e.event_time <= c.cutoff_at)         as n_purchases_before_cutoff,
        sum(e.price) filter (where e.event_type = 'purchase'
                           and e.event_time >  c.cutoff_at)         as gmv_after_cutoff
    from cutoff_at c
    left join events e using (session_key)
    group by c.session_key

)

select
    a.session_key,
    a.user_id,
    a.session_start,
    a.cutoff_at,
    a.max_feature_event_time,
    p.first_purchase_at,

    -- ---------- features: in-session, pre-cutoff ----------
    a.f_n_events, a.f_n_views, a.f_n_carts, a.f_n_removes,
    a.f_n_products, a.f_n_categories, a.f_n_brands,
    a.f_n_missing_brand, a.f_n_missing_category,
    a.f_span_seconds,
    a.f_span_seconds / nullif(a.f_n_events - 1, 0)::double   as f_mean_gap_seconds,
    a.f_mean_price, a.f_max_price, a.f_min_price, a.f_sum_price, a.f_std_price,
    a.f_price_vs_category_median, a.f_max_price_vs_category_p90,
    a.f_first_category_l1,
    (a.f_n_carts > 0)                                        as f_has_cart,
    a.f_n_products / nullif(a.f_n_events, 0)::double         as f_product_diversity,

    -- ---------- features: calendar ----------
    extract(hour from a.session_start)                       as f_hour,
    extract(dow  from a.session_start)                       as f_dow,
    (extract(dow from a.session_start) in (0, 6))            as f_is_weekend,
    (a.session_start >= '{{ var("bf_start") }}'::timestamp
     and a.session_start < '{{ var("bf_end") }}'::timestamp) as f_is_blackfriday_window,

    -- ---------- features: strictly-prior user history ----------
    h.prior_sessions                                         as f_prior_sessions,
    h.prior_converted_sessions                               as f_prior_converted_sessions,
    h.prior_purchases                                        as f_prior_purchases,
    h.prior_gmv                                              as f_prior_gmv,
    h.prior_conversion_rate                                  as f_prior_conversion_rate,
    h.seconds_since_prev_session                             as f_seconds_since_prev_session,
    h.is_first_session                                       as f_is_first_session,

    -- ---------- label ----------
    (p.n_purchases_after_cutoff > 0)                         as label_purchase_after_cutoff,
    p.n_purchases_after_cutoff,
    p.n_purchases_before_cutoff,
    coalesce(p.gmv_after_cutoff, 0.0)                        as gmv_after_cutoff,

    -- ---------- split: temporal, never random ----------
    case
        when a.session_start <  '{{ var("ml_train_end") }}'::timestamp then 'train'
        when a.session_start <  '{{ var("ml_valid_end") }}'::timestamp then 'valid'
        else 'test'
    end                                                      as split

from pre_agg a
join post p using (session_key)
left join {{ ref('int_user_session_history') }} h using (session_key)
where a.f_n_events >= {{ var('ml_min_events') }}
  and p.n_purchases_before_cutoff = 0
