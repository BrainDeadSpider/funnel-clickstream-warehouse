{{ config(materialized='table') }}

-- The single cleaning layer. Three principles:
--   1. Drop as little as possible. Flag instead of delete wherever the row is
--      still informative (zero-price rows are real traffic; they just can't be
--      in AOV).
--   2. Every drop is counted in audit_row_reconciliation.
--   3. Keep the vendor session id. We don't trust it (see docs/sessionization
--      _decision.md) but we measure ourselves against it, so it stays.
--
-- MATERIALIZED AS A TABLE, DELIBERATELY. As a view, this model's dedupe was
-- re-executed in full by every downstream model that referenced it — at 110M
-- rows that means repeating the most expensive operation in the project a dozen
-- times, and two of those repeats running concurrently is what exhausted memory
-- on a 16GB machine. One table costs disk once; a view costs the same CPU every
-- time it is touched.
--
-- DEDUPE IS A HASH AGGREGATE, NOT A WINDOW. The obvious formulation is
-- `qualify row_number() over (partition by <natural key> order by ...) = 1`,
-- which is correct and forces a full sort of 110M rows with every column
-- dragged along as payload. `group by` on the same key is a hash aggregate: it
-- streams, spills to disk gracefully, and is equivalent here because
--   * max() ignores NULLs, reproducing the `order by ... nulls last` preference
--     for whichever duplicate actually carries a session id, and
--   * the remaining columns are functionally determined by product_id, so
--     collapsing them with max() cannot invent a combination that never existed.

with deduped as (

    select
        event_time,
        lower(trim(event_type))       as event_type,
        product_id,
        user_id,
        price,
        max(category_id)              as category_id,
        max(nullif(trim(category_code), ''))  as category_code,
        max(nullif(trim(brand), ''))          as brand,
        max(nullif(trim(user_session), ''))   as vendor_session_id,
        max(source_file)              as source_file
    from {{ source('raw', 'raw_events') }}
    where event_type is not null
      and user_id is not null
      and product_id is not null
      and price >= 0
      and event_time >= '{{ var("window_start") }}'::timestamp
      and event_time <  ('{{ var("window_end") }}'::timestamp + interval 1 day)
      and lower(trim(event_type)) in ('view', 'cart', 'remove_from_cart', 'purchase')
    group by event_time, event_type, product_id, user_id, price

)

select
    event_time,
    event_type,
    product_id,
    category_id,
    category_code,
    -- REES46 packs a taxonomy into a dotted string; explode it once here so no
    -- downstream model ever calls split_part again.
    nullif(split_part(category_code, '.', 1), '') as category_l1,
    nullif(split_part(category_code, '.', 2), '') as category_l2,
    nullif(split_part(category_code, '.', 3), '') as category_l3,
    brand,
    price,
    user_id,
    vendor_session_id,
    source_file,
    price = 0             as is_zero_price,
    category_code is null as is_missing_category,
    brand is null         as is_missing_brand
from deduped
