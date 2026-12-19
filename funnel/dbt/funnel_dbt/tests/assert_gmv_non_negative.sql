select session_key, gmv_filled from {{ ref('fct_sessions') }} where gmv_filled < 0
