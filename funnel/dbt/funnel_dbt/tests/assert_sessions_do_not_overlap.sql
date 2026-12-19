-- Consecutive sessions for one user must not overlap in time.
select user_id, session_key, session_end, next_start
from (
    select user_id, session_key, session_end,
           lead(session_start) over (partition by user_id order by session_start) as next_start
    from {{ ref('fct_sessions') }}
) t
where next_start is not null and next_start <= session_end
