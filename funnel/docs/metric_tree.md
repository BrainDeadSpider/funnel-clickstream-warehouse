# Metric tree

Written before any experiment was designed, which is the only time a metric tree
is worth anything. Its job is to make the decision rule boring: what moves, what
must not move, and what we merely watch.

Every metric name here is the exact column name in `agg_daily_metrics` or
`fct_sessions`. If a metric is not in this document it does not go on the
dashboard.

---

## North star

**Weekly revenue per active user** — `gmv / active_users`, aggregated weekly.

Chosen over raw GMV because raw GMV rises whenever traffic rises, which makes it
useless for judging whether the *product* improved. Chosen over conversion rate
because conversion rate can be gamed to death by pushing cheap items, and a
business that converts more while earning less is not winning.

It decomposes multiplicatively, and every factor is separately actionable:

```
Weekly revenue per active user
  = sessions per user                    (do they come back?)
  x session conversion rate              (does a visit turn into a purchase?)
  x purchases per converting session     (do they buy more than one thing?)
  x average order value                  (is what they buy worth anything?)
```

That identity is the whole tree. Any experiment that claims to move the north
star must name which factor it moves and why, and every one of the other three
becomes a guardrail for that experiment automatically.

---

## Primary decision metric (for experiments)

**Session conversion rate** — `converting_sessions / sessions`.

- Numerator: sessions containing at least one purchase event.
- Denominator: rebuilt sessions (30-minute inactivity rule).
- **Randomisation unit: user.** The metric is therefore a *ratio of sums*, and
  its variance needs the delta method. See `docs/experiment_preregistration.md`.

Why this and not revenue per user as the primary: revenue is heavy-tailed enough
that a handful of large orders dominate the variance, so revenue-based tests need
several times the traffic to reach the same power. Conversion is the sensitive
metric; revenue is the guardrail that stops us from winning it dishonestly.

---

## Guardrails

A guardrail is a metric that cannot get worse, even if the primary metric wins.
Each one is here because there is a specific cheap way to win conversion that it
blocks.

| Guardrail | Column | Blocks this failure |
|---|---|---|
| Average order value | `aov` | Winning conversion by steering everyone to the cheapest items |
| Revenue per active user | `revenue_per_active_user` | Winning conversion while shrinking the business |
| Sessions per user | `sessions_per_user` | Winning per-session conversion by driving away casual visits |
| Remove-from-cart ratio | `remove_to_cart_ratio` | Pressuring users into carts they then abandon |
| Cart rate | `session_cart_rate` | Diagnosing *where* in the funnel a change acted |
| Conversions with no cart event | `share_conversions_without_cart` | A checkout path that bypasses the cart, or a tracking gap — either way it must not drift silently |
| Category concentration | share of purchases from the top 50 SKUs | Collapsing discovery onto head inventory |
| Latency / error rate | **not available in this dataset** | Named here anyway, because a real deployment must instrument it and pretending otherwise would be the dishonest version of this document |

Guardrails are tested at the same alpha but interpreted as non-inferiority: the
question is not "did it improve" but "can we rule out a meaningful drop".

---

## A note on proportions vs ratios

`cart_to_purchase_rate` is **P(purchase | reached cart)** — its numerator counts
only sessions that both reached a cart and converted. The looser version, all
converting sessions over cart sessions, is kept as `purchases_per_cart_session`
and is explicitly a ratio, not a proportion: it may exceed 1, because this
dataset contains purchases with no cart event in the same session.

That distinction is not pedantry. Defining the conditional rate the loose way
put values above 100% on 22 days of the real data and was caught by a dbt test —
see `docs/metric_definitions_note.md`.

## Diagnostics (never decision metrics)

Watched to explain results, never used to declare a winner. Listing them
explicitly is the point — an unlabelled metric on a dashboard eventually gets
used to justify a launch.

- `views`, `carts`, `purchases` (raw counts — move with traffic)
- `avg_session_seconds`, `avg_events_per_session` (engagement, ambiguous sign:
  longer sessions can mean interest or confusion)
- `user_conversion_rate` (correlated with the primary; reported for context)
- weekly cohort retention (too slow to read inside a two-week experiment)
- funnel rates by category (`fct_funnel_by_category`) — a **pre-registered cut**,
  not a fishing licence

---

## Segments declared in advance

Cutting by these is planned, so it does not count as multiple comparisons
discovered after the fact. Anything outside this list found post hoc is reported
as exploratory and requires its own confirmatory test.

1. New vs returning user (`is_first_session`)
2. Top-level category (`category_l1`, with `unknown` kept as its own bucket)
3. Black Friday window vs ordinary weeks (`is_blackfriday_window`)

---

## Things deliberately NOT in the tree

- **Bounce rate.** Not definable honestly here: a single-event session may be a
  bounce or may be a price check. The profile shows single-event sessions are a
  large share of traffic, and a metric that large and that ambiguous is a
  liability.
- **Time on site.** No page-close events in the dataset, so the last event's
  duration is unknowable. Any number would be an artefact of the sessionisation
  rule rather than of user behaviour.
- **Any metric with a denominator that the treatment can change.** If a change
  affects who is in the denominator, the ratio moves without anything real
  happening.
