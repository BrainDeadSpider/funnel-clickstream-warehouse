-- Raw rows must equal staged rows plus every counted drop reason. If a filter is
-- added to staging without being added to the audit, this test catches it.
select raw_rows, staged_rows, expected_staged_rows
from {{ ref('audit_row_reconciliation') }}
where staged_rows <> expected_staged_rows
