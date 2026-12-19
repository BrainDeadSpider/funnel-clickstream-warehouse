-- A positive label must come from a purchase that happens strictly AFTER the
-- moment we predict. A session that had already bought before the cutoff must
-- not be in the training set at all.
select session_key, cutoff_at, first_purchase_at,
       n_purchases_before_cutoff, label_purchase_after_cutoff
from {{ ref('mart_ml_session_features') }}
where n_purchases_before_cutoff > 0
   or (label_purchase_after_cutoff and first_purchase_at <= cutoff_at)
