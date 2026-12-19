select min(event_time) as min_t, max(event_time) as max_t
from {{ ref('fct_events') }}
having min(event_time) <  '{{ var("window_start") }}'::timestamp
    or max(event_time) >= ('{{ var("window_end") }}'::timestamp + interval 1 day)
