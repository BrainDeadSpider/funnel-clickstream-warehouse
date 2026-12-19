# Leakage policy

Every leakage control in this repo is a *test*, not a comment. The build fails if
any of them break. This document summarizes each guard so the controls can be
audited quickly without hunting through code.

## The four leakage traps in this project, and what stops each

### 1. Features from after the prediction moment
The obvious one. A session's cart event predicts its purchase because it happened
two seconds earlier.

**Control:** `mart_ml_session_features` computes `cutoff_at` per session and joins
only events with `event_time <= cutoff_at`. The mart exposes
`max_feature_event_time` purely so that
`tests/assert_no_feature_leakage.sql` can fail the build if that invariant is
ever violated.

### 2. Labels that already happened
A session that purchased before the cutoff is not a prediction problem.

**Control:** rows with `n_purchases_before_cutoff > 0` are excluded from the mart,
and `tests/assert_label_strictly_after_cutoff.sql` fails if any survive or if a
positive label's purchase timestamp is not strictly after the cutoff.

### 3. User history aggregated over the whole dataset
"How many times has this user purchased?" computed with a plain `GROUP BY` leaks
the future into every training row. It is the most common leak in session-level
propensity models because it does not look like a leak.

**Control:** `int_user_session_history` builds every historical aggregate with an
expanding window frame that **excludes the current row**:
`rows between unbounded preceding and 1 preceding`, ordered by session start. At
serve time you would know exactly these values and nothing more.

### 4. Statistics computed on the full period and used as features
"Price relative to the category median" is a good feature and a silent leak: the
median computed over the whole window includes the Black Friday markdowns that
land in the test window, so training rows are anchored to a reference the model
could not have had.

**Control:** `dim_category_price_train` restricts to `event_time < ml_train_end`.
It is a separate model with a `WHERE` clause rather than an inlined `GROUP BY`
precisely so the restriction is visible in the DAG.

## Splitting

Temporal, never random. `split` is derived from `session_start` against
`ml_train_end` and `ml_valid_end`. A random split lets the model see the same
users' later behaviour and produces a number that cannot be reproduced in
production.

The calibrator is fitted on **valid** and evaluated on **test**. Fitting it on
the data used to judge it is a subtle leak that makes any reliability diagram
look perfect.

## The sanity check that proves it worked

If leakage were present, the in-session ablation would not cost anything —
leaked outcome information would carry the model regardless of which features
were removed. Instead, removing prior-user history costs ~40% of PR-AUC and
removing the cart flag costs nothing, which is the behaviour of a model that is
genuinely working from pre-cutoff signal.

## Honest residual risk

`f_prior_conversion_rate` and friends are computed from *completed* prior
sessions. In a live system those aggregates would be recomputed on a schedule, so
a session starting minutes after the previous one might read a slightly staler
value than this training table does. The direction of that gap is optimistic, and
it is not currently quantified. Quantifying it — by recomputing history with a
deliberate lag and re-measuring — is the first thing to do before anyone trusts
this in production.
