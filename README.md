# FUNNEL — Clickstream Warehouse, Experimentation & Propensity ML

An end-to-end data warehouse, statistical experimentation harness, and early-session ML pipeline built on **109,950,743 real e-commerce clickstream events** (REES46 multi-category store, Oct–Nov 2019).

Every layer is built around measurement discipline: validating the estimator before trusting p-values, enforcing leakage cuts as dbt build tests rather than comments, and separating propensity scoring from persuasion (uplift/CATE).

---

## Verified results (real 110M-event REES46 dataset)

All numbers below are auto-generated directly from [`funnel/RESULTS.md`](funnel/RESULTS.md) and `funnel/results/*.json`.

### 1. Warehouse & sessionization (`DuckDB` + `dbt`)

- **Raw events loaded:** `109,950,743` (`109,806,540` cleaned fact events; every dropped row reconciled in `audit_row_reconciliation`)
- **dbt build:** `14` models built, **`50` dbt tests passing** (including singular point-in-time leakage assertions and cohort truncation checks)
- **Sessions rebuilt:** `18,756,054` using a 30-minute inactivity cutoff (justified by the bimodal inter-event gap valley; sensitivity measured at `0.70 pp` conversion swing across 10–120 min; `1.8%` of vendor `user_session` IDs split by the rule)
- **Ordered vs. loose funnel:** Session cart rate `10.89%`, cart→purchase `42.95%`, session CVR `6.88%`. Enforcing same-product event ordering shrinks the funnel by **`35.0%`** relative to naive presence checks, and **`48.9%`** of purchases span more than one session.

![Sessionization & funnel cohorts](funnel/results/figures/funnel_cohorts.png)

### 2. Experimentation harness (1,000 A/A replications, 3.70M users)

| Check / Method | Measured Result | Why it matters |
|:---|:---|:---|
| Naive session-level z-test FPR (target 5%) | **`28.1%`** | Sessions cluster within users (design effect `3.09x`); assuming independence greenlights neutral changes |
| **User-clustered Delta Method FPR** | **`5.4%`** | Restores nominal Type I error on ratio metrics (`purchases / sessions`) |
| SRM false alarms: sessions vs. users | `48.4%` → **`5.4%`** | Sample Ratio Mismatch must run on the randomisation unit; detects injected 55/45 bias `100%` of the time |
| **Multivariate linearised CUPED** | **`-16.1%` variance** | Best single covariate `pre_linearised_cvr` (`15.9%`); ceiling noted transparently (`62.1%` of users lack pre-period) |
| **Sequential alpha-spending (5 interim looks)** | Naive peeking **`12.3%`** → **O'Brien-Fleming `3.9%`** (Pocock `4.5%`) | Controls peeking FPR while cutting mean stop time on a 2% lift from `30.0` to `15.2` days (`99.8%` power) |
| Estimator bias under injected effects | `0.0038 pp` max | Confirms estimator is unbiased; power curves match analytical MDE |

![A/A validation](funnel/results/figures/aa_validation.png)

![CUPED variance reduction](funnel/results/figures/cuped.png)

![Sequential alpha-spending](funnel/results/figures/sequential_alpha.png)

### 3. Early-session purchase propensity (`11.24M` rows, `7.72%` base rate)

Predicts purchase strictly from the **first 5 events or 3 minutes** of a session. Point-in-time cutoffs are enforced as dbt tests (`assert_no_feature_leakage.sql`, `assert_label_strictly_after_cutoff.sql`); user history uses an expanding window excluding the current row; category price stats are fit on the training window only ([`funnel/docs/leakage_policy.md`](funnel/docs/leakage_policy.md)).

| Model | PR-AUC | vs. Base Rate | ROC-AUC | Brier | ECE |
|:---|---:|---:|---:|---:|---:|
| `base_rate` | 0.0772 | 1.00x | 0.5000 | 0.07161 | 0.01866 |
| `rule_has_cart` | 0.2128 | 2.76x | 0.7048 | 0.06210 | 0.00138 |
| `logistic` | 0.3480 | 4.51x | 0.8124 | 0.05979 | 0.00754 |
| **`xgboost`** | **`0.4013`** | **`5.20x`** | **`0.8316`** | **0.05697** | **0.00670** |
| `xgboost_calibrated` *(isotonic)* | 0.3973 | 5.14x | 0.8315 | 0.06409 | 0.04351 |
| `xgb_no_cart_feature` *(ablation)* | 0.4008 | 5.19x | 0.8307 | 0.05701 | 0.00674 |
| `xgb_no_user_history` *(ablation)* | 0.3517 | 4.55x | 0.8078 | 0.05908 | 0.00606 |

- **Top-decile targeting:** Top **1%** reaches **`70.73%`** precision (**`9.16x`** lift over random); top **5%** captures **`33.12%`** of all purchases (**`6.62x`** lift); top **10%** captures **`50.54%`** (`5.05x` lift).
- **Calibration finding:** Isotonic calibration *degraded* test ECE (`0.0067 → 0.0435`) because validation and test windows differ in base rate; raw XGBoost probabilities remain well-calibrated and should only be recalibrated on a rolling recent window.
- **Ablation finding:** Dropping the cart flag changes PR-AUC by `-0.1%`, while removing prior-user history costs `-12.4%` — the model is not just a cart detector.

![Propensity model evaluation](funnel/results/figures/model_eval.png)

### 4. Uplift / CATE meta-learners (`funnel/pipeline/s22_uplift_cate.py`)

High purchase propensity does not equal high persuasion lift ("sure things" buy anyway). On a semi-synthetic RCT benchmark over `177.9K` sessions (`139.5K` train / `38.5K` test, `31` features, mean true CATE `+3.60 pp`):

| Estimator | PEHE (↓) | CATE Corr (↑) | Qini Coeff (↑) | Top-20% True CATE |
|:---|---:|---:|---:|---:|
| `propensity_baseline` | — | -0.298 | -0.00043 | +1.47 pp |
| **`s_learner`** | **0.0176** | **+0.838** | **0.00818** | **+6.93 pp** |
| `x_learner` | 0.0249 | +0.790 | 0.00809 | +6.81 pp |
| `dr_learner` | 0.0419 | +0.636 | 0.00717 | +6.37 pp |
| `t_learner` | 0.0423 | +0.591 | 0.00600 | +6.13 pp |

Also includes an observational IPW/AIPW diagnostic on price-tier exposure (reduces covariate SMD from `0.107 → 0.027`, naive diff `+2.27 pp` vs AIPW `+0.97 pp`) with an explicit non-causal caveat regarding unmeasured product confounding.

![Uplift Qini curves](funnel/results/figures/uplift_qini.png)

---

## Architecture

```
funnel/data/raw/*.csv  (REES46 Oct–Nov 2019, ~15 GB)
      │  s01 — immutable landing into DuckDB
      ▼
  raw_events  ──►  dbt (14 models, 50 tests)
                     ├─ stg_events (materialised TABLE; row drop reconciliation)
                     ├─ int_events_sessionized (30-min inactivity rule, user-hash buckets)
                     ├─ int_user_session_history (expanding window excluding current row)
                     └─ fct_* · dim_* · agg_daily_metrics · mart_experiment_units · mart_ml_session_features
                           ├──► s06        Pre-aggregated BI exports (~1K rows -> Metabase)
                           ├──► s10 – s14  A/A · power/MDE · CUPED · effect injection · sequential alpha
                           └──► s20 – s22  Propensity XGBoost · calibration/lift/ablations · uplift/CATE
```

---

## Running it

All commands run from inside `funnel/`:

```bash
cd funnel
pip install -r requirements.txt
python -m pipeline.tools doctor        # verify DuckDB, dbt, and Python setup

# Offline quickstart (synthetic REES46-shaped data, no 15 GB download required)
python -m pipeline.s00_make_synthetic
python -m pipeline.run_all

# Real 110M-event REES46 run (place Kaggle 2019-Oct.csv / 2019-Nov.csv in funnel/data/raw/)
python -m pipeline.tools use-real
python -m pipeline.run_all
python -m pipeline.s14_sequential_alpha
python -m pipeline.s22_uplift_cate
```

Set `FUNNEL_MEM=6GB` (default) to cap DuckDB memory with automatic disk spill. On Windows, `make.bat` provides the same targets without GNU `make` (see [`funnel/WINDOWS.md`](funnel/WINDOWS.md)).

---

## Key documentation

| Document | Contents |
|:---|:---|
| [`funnel/RESULTS.md`](funnel/RESULTS.md) | Complete auto-generated metrics appendix and row counts |
| [`funnel/docs/insight_memo.md`](funnel/docs/insight_memo.md) | Decision-focused findings and experimentation recommendations |
| [`funnel/docs/model_card.md`](funnel/docs/model_card.md) | Splits, metrics, calibration analysis, ablations, and limitations |
| [`funnel/docs/leakage_policy.md`](funnel/docs/leakage_policy.md) | The four leakage traps and the dbt tests that block them |
| [`funnel/docs/sessionization_decision.md`](funnel/docs/sessionization_decision.md) | Inter-event gap analysis and 10–120 min sensitivity grid |
| [`funnel/docs/metric_tree.md`](funnel/docs/metric_tree.md) | North star, primary, guardrail, and diagnostic metrics |
| [`funnel/docs/experiment_preregistration.md`](funnel/docs/experiment_preregistration.md) | Pre-registered online experiment design |
| [`funnel/docs/metric_definitions_note.md`](funnel/docs/metric_definitions_note.md) | Postmortem on a rate-bounds test failure on real data |
| [`funnel/sql/analysis/`](funnel/sql/analysis/) | Standalone analytical SQL queries over the warehouse marts |
