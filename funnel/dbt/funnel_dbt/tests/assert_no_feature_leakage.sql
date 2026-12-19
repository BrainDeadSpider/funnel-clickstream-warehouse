-- THE leakage guard. If any feature row was built from an event at or after the
-- prediction cutoff, the build fails. This is the difference between "I was
-- careful about leakage" and "leakage breaks my CI".
select session_key, cutoff_at, max_feature_event_time
from {{ ref('mart_ml_session_features') }}
where max_feature_event_time > cutoff_at
