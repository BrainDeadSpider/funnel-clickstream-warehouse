# FUNNEL — clickstream warehouse, experimentation, and purchase propensity

An end-to-end analytics and ML project on **110M+ real e-commerce events**
(REES46 multi-category store, Oct–Nov 2019): a tested DuckDB/dbt warehouse, a
validated experimentation framework, and an early-session purchase-propensity
model.

The through-line is measurement discipline. Almost every design decision here
exists because the obvious version of it is quietly wrong, and each one is
demonstrated with a number rather than asserted.

```bash
pip install -r requirements.txt
python -m pipeline.tools doctor        # check the environment first
python -m pipeline.s00_make_synthetic  # REES46-shaped test data, no download needed
python -m pipeline.run_all             # warehouse -> experiments -> model -> docs
```

Every `make` target in this README has an identical `python -m pipeline.*` form.
Windows does not ship `make`; `make.bat` in this directory provides the same
targets in `cmd`, and the Python commands always work regardless of platform.

Then read **`RESULTS.md`** (every number, auto-generated),
**`docs/insight_memo.md`** (the PM-facing writeup), and
**`docs/model_card.md`** (the model in detail).

---

## What's in here

| Layer | What it does | Where |
|---|---|---|
| **Warehouse** | 15 dbt models, raw → staging → intermediate → marts, on DuckDB | `dbt/funnel_dbt/` |
| **Tests** | 50 dbt tests incl. 9 hand-written singular tests, 2 of them leakage guards | `dbt/funnel_dbt/tests/` |
| **Sessionization** | Rebuilt from an inactivity rule; threshold justified and validated | `pipeline/s04_*`, `docs/sessionization_decision.md` |
| **Funnel & cohorts** | Ordered funnel, cross-session journeys, truncation-aware retention | `pipeline/s05_*` |
| **Experimentation** | A/A validation, power/MDE, CUPED, effect injection | `pipeline/s10_*` … `s13_*` |
| **ML** | Early-session propensity: baselines → logistic → XGBoost, calibrated | `pipeline/s20_*`, `s21_*` |
| **BI** | Pre-aggregated marts → Metabase (dashboard never scans the fact table) | `dashboards/` |
| **SQL cases** | Analytical window-function & funnel queries against these marts | `sql/analysis/` |

---

<!-- AUTOGEN:START — this block is rewritten by pipeline/s99_report.py from
     results/headline.json. Do not hand-edit: every number here is measured, and
     hand-editing is how a README ends up arguing with its own tables. -->

## Five things this project gets right that most don't

_All figures below are measured on 109,950,743 events (real mode) and regenerate with the pipeline._

### 1. The analysis pipeline is validated before it's trusted

Over **1,000 A/A splits of real users** — no treatment, so every rejection is a false positive by construction:

| Analysis method | False positive rate (target 5%) |
|---|---|
| Session-level test assuming independence | **28.1%** |
| User-clustered delta method | **5.4%** ✓ |

Sessions are not independent — most users contribute several. Treating them as independent understates the standard error, and an experimentation platform built that way greenlights a large share of neutral changes.

A second finding from the same harness: **the SRM check must run on the randomisation unit.** Run on sessions it false-alarms 48.4% of the time; run on users, 5.4%. A deliberately broken randomiser (55/45 for returning users) is caught 100% of the time — the check works, it just has to be pointed at the right thing.

Then validated in the other direction: injecting known effects into real traffic recovers them with near-zero bias, and the measured power curve tracks theory. The estimator is unbiased; variance was always the only problem.

### 2. Leakage control is a test, not a comment

The propensity model predicts from the **first 5 events or 3 minutes** of a session — the deployable framing, since a model that needs the finished session to predict the session is useless at serve time. That makes the leakage cut a timestamp, and the build enforces it:

- `assert_no_feature_leakage.sql` — fails if any feature row used an event at or after the cutoff
- `assert_label_strictly_after_cutoff.sql` — fails if a labelled purchase happened before the prediction moment

Two subtler leaks are handled structurally: user history is built with an expanding window that **excludes the current row**, and category price references are computed on the **training window only**. Full account in `docs/leakage_policy.md`.

### 3. Thresholds are justified, and their sensitivity is reported

The session threshold is 30 minutes because the inter-event gap distribution is bimodal and 30 minutes sits in the sparse valley. More usefully: conversion moves **0.70 pp across the 10-120 minute grid** — around 10% in relative terms. That is not negligible, so the threshold **is** load-bearing and the sensitivity table is part of the result rather than a footnote.

The vendor's own `user_session` column is not used — 1.8% of them get split by a 30-minute rule — but it is kept in the warehouse so the comparison stays reproducible.

### 4. The funnel is defined honestly

Most funnel dashboards ask "did this session contain a view, a cart, and a purchase?" That's presence, not sequence — it credits the funnel for a session that bought product A and separately browsed product B. This warehouse computes the **ordered** funnel (same product, right order) alongside the loose one, and reports the gap: **35.0%**.

It also measures what session-scoped funnels miss: **48.9%** of purchased user-product pairs were first viewed in an *earlier* session, which sets a floor on how short a conversion experiment can be.

Retention is **truncation-aware**: a cohort acquired in the final week has had no opportunity to be retained at offset 3, so that cell is `NULL`, never `0`. A dbt test asserts every cohort is 100% retained at offset 0. And the row count reconciles — `audit_row_reconciliation` accounts for every raw row by drop reason.

### 5. The model reports what it's actually worth

PR-AUC is the headline, not ROC-AUC — at a 7.72% base rate ROC-AUC flatters a model that's useless at any deployable operating point. No resampling and no `scale_pos_weight`: reweighting destroys calibration, which is what makes the output usable for a spend decision.

**PR-AUC 0.4013** against that base rate is **5.2x** better than chance. In decision terms, targeting the top 5% of live sessions reaches **33% of all purchases** — **6.6x** better than random.

Isotonic calibration made things **worse** here — ECE went from 0.0067 to 0.0435 — because the calibrator is fitted on a validation window whose positive rate differs from the test window's. That is a finding, not a bug: calibration is only as stable as the base rate it was learned on, and the correct call is to ship the raw scores and re-fit on a recent window at serve time.

The ablations are part of the deliverable: removing the cart flag changes performance by -0.1%, while removing prior-user history costs -12.4%. So the model is not a cart detector — the cart signal is redundant with the rest of the early-session behaviour — and user history contributes materially without dominating.

<!-- AUTOGEN:END -->

## Architecture

```
data/raw/*.csv
      │  s01 — immutable landing, no cleaning
      ▼
  raw_events  (DuckDB)
      │
      ▼  dbt ───────────────────────────────────────────────
  stg_events   (TABLE)    cleaning; every drop counted, flags not deletes
                          materialised, not a view: as a view its dedupe was
                          re-executed by every downstream model
      │
  int_events_sessionized  30-min inactivity rule, deterministic tie-break
                          narrow projection + user-hash buckets to bound memory
  int_user_session_history  expanding window EXCLUDING current row  ← leak guard
      │
  fct_events · fct_sessions · fct_session_product · fct_user_product_journey
  dim_product · dim_category_price_train  (train window only)      ← leak guard
  agg_daily_metrics · fct_funnel_by_category · fct_cohort_retention_weekly
  mart_experiment_units · mart_ml_session_features
      │
      ├──► s06  BI export  ──►  Metabase / Tableau  (~1k rows, never the facts)
      ├──► s10-s13  A/A · power/MDE · CUPED · effect injection
      └──► s20-s21  propensity model · calibration · lift · ablations
                          │
                          ▼
              RESULTS.md · docs/insight_memo.md · docs/model_card.md
```

Every threshold lives in `config.yml` and is injected into dbt as a var, so
nothing is configured in two places.

---

## Running it on the real data

```bash
# 1. Download from Kaggle (~15 GB), unzip 2019-Oct.csv / 2019-Nov.csv into data/raw/
# 2. Switch mode (checks the files are actually there before switching):
python -m pipeline.tools use-real
python -m pipeline.tools status        # confirm what will load
python -m pipeline.run_all
```

Nothing else changes. **Synthetic and real data cannot be loaded together**: the
loader filters by `data.mode`, so a leftover `synthetic-events.csv` is ignored
rather than silently concatenated into the same table. The synthetic generator emits the identical schema,
timestamp format and data quirks — duplicate rows, null categories, an unreliable
vendor session id, purchases with no cart event — specifically so the pipeline is
debugged before the real download lands.

Set `FUNNEL_MEM` to control DuckDB's memory ceiling (default 6GB). It spills to
disk beyond that rather than dying, which is the entire reason 110M rows is a
laptop job.

---

## Scope, stated plainly

- **Offline only.** No feature was shipped and no user was randomised. The A/A
  work validates the *analysis*; it cannot validate an *effect*. The
  pre-registration in `docs/experiment_preregistration.md` is a design document
  and says so in its first paragraph.
- **The model predicts who will buy, not who can be persuaded.** Only the second
  justifies spending money on an intervention. That needs uplift modelling on
  experimental data, and isn't claimed here.
- **No Spark, no Airflow.** DuckDB with disk spill is the right size for 110M
  events on a single machine; Spark only earns its operational overhead once data
  exceeds single-node storage or concurrent multi-team SLAs.
- **Data is public**, from the REES46 open dataset. No proprietary or personal
  data is involved.

## Docs

| Document | What it covers |
|---|---|
| `RESULTS.md` | Every number, auto-generated from `results/*.json` |
| `docs/insight_memo.md` | PM-voice findings and recommendations |
| `docs/metric_tree.md` | North star, primary, guardrails, diagnostics |
| `docs/experiment_preregistration.md` | The experiment design, fixed in advance |
| `docs/sessionization_decision.md` | Threshold justification and sensitivity |
| `docs/leakage_policy.md` | The four leaks and the tests that catch them |
| `docs/model_card.md` | Model, splits, metrics, ablations, limitations |
| `docs/data_profile.md` | What's actually in the data, warts included |
| `docs/metric_definitions_note.md` | A metric my own dbt test rejected on real data, and the fix |
| `WINDOWS.md` | Exact cmd commands for Windows (no make/rm/mv needed) |
