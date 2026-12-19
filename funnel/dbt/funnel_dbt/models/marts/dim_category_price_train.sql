{{ config(materialized='table') }}

-- Category price reference computed on the TRAINING WINDOW ONLY.
--
-- This is the second leakage trap and it is subtler than the first. "Price
-- relative to the category median" is a strong feature, but if the median is
-- computed over the full dataset then every training row has been touched by
-- future prices — including the Black Friday markdowns that land in the test
-- window. The model learns a reference point it could not have had.
--
-- Restricting to event_time < ml_train_end is the fix, and it is why this is a
-- model with a where-clause rather than a group-by inlined into the feature mart.

select
    category_id,
    count(*)                              as n_events_train,
    median(price) filter (where price > 0) as median_price_train,
    avg(price)    filter (where price > 0) as mean_price_train,
    quantile_cont(price, 0.9) filter (where price > 0) as p90_price_train
from {{ ref('fct_events') }}
where event_time < '{{ var("ml_train_end") }}'::timestamp
group by category_id
