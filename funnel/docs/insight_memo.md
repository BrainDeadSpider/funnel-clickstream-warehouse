# What the funnel is telling us, and what to test next

_Analysis memo · 12 August 2026 · source: 109,950,743 clickstream events, 2019-10-01 to 2019-11-30_

## The one-paragraph version

We move 10.89% of sessions into a cart and 42.95% of those into a purchase, for an overall session conversion rate of 6.88%. Two structural facts should change how we read that number and how we run tests against it. First, purchase decisions are not made inside a single visit — a large share of purchases were first viewed in an earlier session — so any test that measures same-session conversion over a short window is measuring a truncated version of the thing it cares about. Second, our historical way of analysing experiments would have called neutral changes significant roughly twice as often as it should. Fixing the second is free and should happen before we spend traffic on the first.

---

## Three findings

### 1. The ordered funnel is materially smaller than the funnel most dashboards show — **35.0%**

Counting a session as 'converted' whenever it contains a view, a cart and a purchase — regardless of whether they were the same product in that order — overstates completed funnels by 35.0% relative to requiring view→cart→purchase on the same product. The loose definition credits the funnel for a purchase of something the user arrived intending to buy.

**So what:** Report the ordered rate as the funnel metric; keep the loose rate only as a traffic-quality diagnostic.

### 2. Purchase journeys are not contained in one session — **48.9%**

48.9% of purchased user-product pairs were first viewed in an *earlier* session, with a median of 0.0 hours and a p90 of 104.0 hours between first view and purchase.

**So what:** Session-scoped conversion structurally understates the funnel, and any experiment measuring only same-session conversion will under-detect real effects. It also sets the minimum sensible experiment duration: shorter than the p90 view-to-purchase lag and you truncate the outcome you are measuring.

### 3. The aggregate funnel is an average of very different businesses — **6.1x**

View→purchase runs at 3.49% in 'electronics' versus 0.57% in 'apparel' — a 6.1x spread.

**So what:** A single site-wide conversion target is the wrong goal; the metric tree segments by category, and experiments should pre-register category as a planned cut rather than discovering it afterwards.

---

## The measurement problem we should fix first

Across 1,000 A/A splits of real users — no treatment, so every rejection is by definition a false positive:

| analysis method | false positive rate (target 5%) |
|---|---|
| session-level test assuming independence | **28.1%** |
| user-clustered delta method | **5.4%** |

Sessions are not independent: 50% of users contribute more than one, 2.97 on average. Treating them as independent understates the standard error, which means a share of the flat results we have called wins were noise.

A second, cheaper fix: **the sample-ratio-mismatch check must run on users, not sessions.** Run on sessions it false-alarms 48% of the time versus 5% on users. A team that sees SRM fire on a third of healthy tests learns to ignore it, which is worse than not having the check.

## What this means for test planning

Correcting for clustering raises the required sample size by **3.09x** — an independence-based plan under-provisions by that factor and ships underpowered while its planning doc claims otherwise. Applying CUPED with pre-period covariates recovers **16.1%** of the variance, capped by the 62% of users who have no history to condition on. Both effects are already in the sample-size table.

The analysis pipeline was then validated in the other direction: injecting known effects into real traffic recovers them with a bias never exceeding 0.0038 percentage points, and the measured power curve tracks the theoretical one. The estimator is unbiased; variance was always the only problem.

---

## The model, and what it is actually good for

Given only the first 5 events or 3 minutes of a live session, we can rank sessions by how likely they are to end in a purchase at PR-AUC 0.401 against a 7.72% base rate — 5.2x better than chance.

In decision terms:

| target the top | of live sessions | we reach | of all purchases | vs random |
|---|---|---|---|---|
| 1% | 28,897 sessions | 20,438 purchases | 9% | **9.2x** |
| 5% | 144,486 sessions | 73,910 purchases | 33% | **6.6x** |
| 10% | 288,972 sessions | 112,785 purchases | 51% | **5.1x** |
| 20% | 577,943 sessions | 148,938 purchases | 67% | **3.3x** |

Two caveats that matter more than the headline:

1. **This predicts who will buy, not who can be persuaded.** Those are different quantities, and only the second one justifies spending money on an intervention. Targeting the users most likely to convert may simply be paying people who were going to convert anyway. Answering it properly needs an experiment, not a better model.
2. **It is not a cart detector, and the history features matter more than the in-session ones.** Removing the cart flag entirely costs -0.1% — the signal is redundant with the rest of the early-session behaviour. Removing prior-user history costs -12.4%, and stripping back to in-session signals only costs -14.2%. So who the user is contributes materially, but the majority of the performance survives without it — which is what makes this usable on first-time visitors, not just on a known returning audience.

---

## Recommendation

1. **Switch experiment analysis to the user-clustered estimator and move the SRM check to users.** No traffic cost, and it changes which past results we still believe.
2. **Adopt CUPED on the linearised metric** for every conversion test. It is a double-digit percentage saving in required traffic for a one-time implementation.
3. **Set a minimum test duration** from the observed view-to-purchase lag rather than convention, so tests stop truncating the outcome they measure.
4. **Run the cart-reminder test** (design pre-registered in `docs/experiment_preregistration.md`) as the first test on the corrected pipeline.
5. **Do not deploy the propensity model to spend money yet.** Use it to rank, measure it against a holdout, and only then decide whether an uplift model is worth building.

---

_Every number in this memo is generated from `results/*.json` by `pipeline/s99_report.py`. Method notes: `docs/metric_tree.md`, `docs/sessionization_decision.md`, `docs/leakage_policy.md`, `docs/model_card.md`._
