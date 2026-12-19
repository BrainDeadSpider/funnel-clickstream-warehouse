-- Invariant: by construction every cohort is 100% "retained" at offset 0,
-- because offset 0 is the week they were acquired in. If this drifts, the
-- cohort join or the first-seen definition is broken.
select cohort_week, cohort_size, retained_users, retention_rate
from {{ ref('fct_cohort_retention_weekly') }}
where week_offset = 0
  and is_observable
  and retained_users is not null
  and retained_users <> cohort_size
