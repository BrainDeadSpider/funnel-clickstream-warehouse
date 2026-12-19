# Dashboard setup

## Why this shape

DuckDB is the compute engine. Metabase reads a small Postgres containing only the
pre-aggregated marts — under ~1,000 rows total. The dashboard never queries the
event table.

That is a deliberate architecture choice, and it is the answer to "how would this
scale?": the expensive scan happens once, in dbt, on a schedule; the dashboard
does key-lookups against tiny tables. Pointing a BI tool at raw events works fine
in a demo and falls over the moment two people open it at once.

## Bring it up

```bash
cd dashboards
docker compose up -d
export BI_POSTGRES_URL=postgresql+psycopg2://funnel:funnel@localhost:5433/funnel
pip install sqlalchemy psycopg2-binary
cd .. && python -m pipeline.s06_export_bi          # loads the marts into Postgres
open http://localhost:3000
```

In Metabase: **Add database → PostgreSQL** — host `bi-postgres`, port `5432`,
db/user/password all `funnel`.

No Docker? Every table is also written to `dashboards/exports/*.csv`. Metabase,
Tableau Public and Google Sheets all import those directly, and the numbers are
identical.

## The dashboard to build

Eight tiles. Keep it to one screen — a dashboard nobody can read in ten seconds
does not get looked at twice.

**Row 1 — the north star**
1. *Weekly revenue per active user* — line, from `bi_weekly_metrics`. The metric
   the tree is built around.
2. *Weekly sessions and active users* — dual line, same table. Context for tile 1:
   revenue per user moving because traffic moved is a different story.

**Row 2 — the funnel**
3. *Funnel* — bar: sessions → cart sessions → converting sessions, from
   `agg_daily_metrics` summed over the selected range.
4. *Daily session conversion rate* — line from `agg_daily_metrics`, with the
   Black Friday window shaded. This tile is why `is_blackfriday_window` is a
   column and not a comment.
5. *Funnel by category* — bar from `fct_funnel_by_category`, sorted by
   `view_to_purchase_rate`, `unknown` kept visible rather than filtered out.

**Row 3 — retention and mix**
6. *Weekly cohort retention* — pivot from `fct_cohort_retention_weekly`, filtered
   to `cohort_week_complete = true`. Non-observable cells are NULL by
   construction, so they render blank instead of as a fake zero. Say that out
   loud when demoing it.
7. *New vs returning conversion* — line from `bi_new_vs_returning`.
8. *Hour-of-day × day-of-week heatmap* — from `bi_hourly_pattern`. Useful, and it
   makes the point that traffic is not uniform, which is why fixed-duration tests
   must cover whole weeks.

**Filter bar:** date range, category, new/returning. All three are pre-registered
segments in `docs/metric_tree.md`, which is deliberate — the dashboard should not
offer a cut that the metric tree has not sanctioned.

## Screenshots

Save to `docs/img/` as `dashboard_overview.png` and `dashboard_cohorts.png`, then
link them from the README. Screenshots are the deliverable a reviewer actually
looks at; the docker-compose is the thing that proves the screenshots are real.

## Tableau

One weekend, hard cap. Rebuild tiles 1, 3 and 6 from
`dashboards/exports/*.csv`, publish to Tableau Public, link it. Rebuilding
existing tiles is the point — it is a tool-fluency signal, not a second analysis,
and BI demand does not justify more time than that.
