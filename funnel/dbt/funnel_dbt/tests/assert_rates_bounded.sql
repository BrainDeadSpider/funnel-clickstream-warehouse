-- Every rate listed here is a proportion: its numerator is a subset of its
-- denominator, so values outside [0,1] mean the two are on different grains.
--
-- This test earned its keep. On the real 110M-row dataset it failed on 22 days
-- because cart_to_purchase_rate was defined as (all converting sessions) /
-- (cart sessions), and this dataset contains purchases with no cart event in the
-- same session — so the numerator was not a subset of the denominator. The data
-- was fine; the metric was wrong. See docs/metric_definitions_note.md.
--
-- purchases_per_cart_session is deliberately NOT tested here: it is a ratio, not
-- a proportion, and it is allowed to exceed 1.
select metric_date, session_conversion_rate, session_cart_rate,
       cart_to_purchase_rate, user_conversion_rate, share_conversions_without_cart
from {{ ref('agg_daily_metrics') }}
where session_conversion_rate        not between 0 and 1
   or session_cart_rate              not between 0 and 1
   or cart_to_purchase_rate          not between 0 and 1
   or user_conversion_rate           not between 0 and 1
   or share_conversions_without_cart not between 0 and 1
