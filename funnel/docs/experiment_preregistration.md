# Pre-registration — cart-abandonment reminder on category pages

**Status: design document.** This experiment was never run, because the REES46
dataset is observational — nobody was randomised and no feature was shipped. That
is stated here in the first paragraph rather than buried, because a
pre-registration that pretends to be a result is worse than no pre-registration.

What *is* real: every parameter below — the baseline rate, the variance, the
design effect, the CUPED coefficient, the required sample size and the runtime —
is measured on the real traffic in this warehouse, not assumed from a textbook.
And the analysis plan it specifies was validated end to end on real user
structure (`pipeline/s10_aa_test.py`, `s13_effect_injection.py`) before being
written down here.

---

## 1. Hypothesis

Users who add an item to their cart and then continue browsing the category page
lose track of it. Surfacing a persistent "still in your cart" module on category
pages will increase the share of sessions that end in a purchase.

**Directional prediction:** session conversion rate increases. AOV does not
change (the module surfaces items already chosen, it does not upsell).

---

## 2. Unit of randomisation: **user**

Not session. Three reasons, in the order they matter:

1. **Contamination.** A user who sees the module in one visit remembers it in the
   next. Session-level randomisation puts the same person in both arms and
   attenuates the measured effect toward zero.
2. **Consistency.** A UI element that appears and disappears between visits is a
   different product from the one being tested.
3. **Variance.** Sessions from one user are correlated. Randomising sessions and
   then analysing them as independent understates the standard error — the exact
   failure quantified in section 5.

Assignment: deterministic hash of `user_id` with a salt unique to this
experiment, so re-runs are reproducible and users cannot drift between arms.

Split: 50/50.

---

## 3. Metrics

| Role | Metric | Source |
|---|---|---|
| Primary | Session conversion rate = purchasing sessions / sessions | `fct_sessions.converted` |
| Guardrail | AOV | `agg_daily_metrics.aov` |
| Guardrail | Revenue per active user | `agg_daily_metrics.revenue_per_active_user` |
| Guardrail | Sessions per user | `agg_daily_metrics.sessions_per_user` |
| Guardrail | Remove-from-cart ratio | `agg_daily_metrics.remove_to_cart_ratio` |
| Diagnostic | Cart rate | `agg_daily_metrics.session_cart_rate` |

Pre-registered segments: new vs returning, top-level category, Black Friday
window vs ordinary weeks. No other cuts are confirmatory.

---

## 4. Analysis plan (fixed in advance)

**Estimator.** The primary metric is a ratio of sums with user-level
randomisation. Variance via the delta method:

```
Var(R) = [ Var(X) - 2R*Cov(X,N) + R^2*Var(N) ] / (n * mean(N)^2)
```

where per user *i*, `X_i` = purchasing sessions, `N_i` = sessions, `R = sum(X)/sum(N)`.

**Variance reduction.** CUPED applied to the delta-method linearised outcome
`L_i = (X_i - R*N_i)/mean(N)`, with pre-period covariates from the 30 days before
enrolment. Theta estimated on pooled data across both arms.

**Test.** Two-sided z-test, alpha = 0.05, power = 0.80. One analysis at the
pre-declared end date. No peeking; if a sequential readout is wanted, it must be
declared here and use an alpha-spending rule, not a t-test run daily.

**Guardrails** are evaluated as non-inferiority against a pre-declared margin,
not as "did they also improve".

---

## 5. Why this analysis plan and not the obvious one

Measured over 1,000 A/A splits of real users (`results/s10_aa.json`) — no
treatment, so every rejection is a false positive:

| Analysis | False positive rate at alpha = 0.05 |
|---|---|
| Naive session-level two-proportion test | **~9%** |
| Delta-method (cluster-robust) | **~5%** ✓ |

The naive test rejects the null roughly twice as often as it should. Shipped as
an experimentation platform, it would greenlight a large fraction of neutral
changes. This is the single most important number in the repo and it is the
reason the estimator above is specified the way it is.

The same harness produced a second finding worth having in advance:

| SRM check run on | False alarm rate |
|---|---|
| Users (the randomisation unit) — correct | **~5%** ✓ |
| Sessions — wrong | **~34%** |

Sessions are clustered, so their counts vary far more than a binomial would
predict. Running SRM on sessions triggers a false alarm about a third of the
time, and a team that sees SRM fire that often stops believing SRM. **The SRM
check must run on the unit of randomisation.**

Sanity check in the other direction: a deliberately broken randomiser (55/45 for
returning users) is caught by the user-level SRM check 100% of the time.

---

## 6. Sample size and runtime

Computed from the measured per-user variance rather than `p(1-p)/n`. Numbers
regenerate into `results/s11_power.json`; the design effect on this traffic is
**~1.35x**, meaning an independence-assuming plan under-provisions by a third and
ships underpowered while its planning doc says otherwise.

CUPED on the linearised outcome buys roughly **11%** variance reduction — capped
by the fact that ~13% of units have no pre-period at all, for whom the adjustment
is a constant. On the returning subset alone the reduction is higher.

**Stopping rule.** Fixed duration, computed from the table in
`results/s11_power.json` for the target MDE, with a hard minimum of two full
weeks to cover weekly seasonality — and, separately, no shorter than the p90
view-to-purchase lag measured in `results/s05_funnel.json`, because a test that
ends before the median purchase decision completes truncates its own outcome.

---

## 7. Validity checks, run before unblinding

1. **SRM** on users (chi-square, p > 0.001 required to proceed).
2. **A/A on the pre-period**: run the full analysis on the 30 days before
   enrolment. A significant "effect" there means the assignment is confounded.
3. **Pre-period balance** on the covariates used by CUPED.
4. **Novelty check**: effect by week. An effect that exists only in week 1 is a
   novelty response, not a durable improvement.

---

## 8. What this design cannot tell us

- Whether the module helps users who would never have bought anyway. Conversion
  measures *who bought*, not *who was persuaded*. Separating those requires
  uplift modelling on experimental data.
- Long-run retention effects. The measurement window is far shorter than the
  retention horizon in `fct_cohort_retention_weekly`.
- Anything about latency or errors — the dataset has no instrumentation for it,
  and a real rollout must add it before launch.
