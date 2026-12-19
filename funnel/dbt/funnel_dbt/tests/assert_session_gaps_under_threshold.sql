-- The sessionizer's own definition, enforced: no gap inside a session may
-- exceed the inactivity threshold. If this fails, the window frame is wrong.
select session_key, max(intra_session_gap_seconds) as max_gap
from {{ ref('fct_events') }}
group by session_key
having max(intra_session_gap_seconds) > {{ var('inactivity_seconds') }}
