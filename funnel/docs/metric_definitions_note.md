# A metric definition my own test rejected

Kept as its own document because it is the most useful thing that happened
during the real-data build, and because "a test failed and I changed the test"
is the wrong ending to this story.

## What happened

The first full build on the real 110M-event dataset completed every model and
passed 49 of 50 tests. The failure:

```
[ERROR]: in test assert_rates_bounded (tests/assert_rates_bounded.sql)
  Got 22 results, configured to fail if != 0
```

Twenty-two days out of sixty-one had a rate outside `[0, 1]`.

## The cause

`cart_to_purchase_rate` was defined as:

```sql
converting_sessions / cart_sessions
```

which reads as "of the sessions that reached a cart, what share purchased" — a
conditional probability, and therefore bounded by 1.

It isn't one. `converting_sessions` counts every session containing a purchase
event. `cart_sessions` counts sessions containing a cart event. This dataset
contains **purchases with no cart event in the same session** — roughly 3% of
converting sessions. Those sessions are in the numerator and not in the
denominator, so on days when orphan purchases were common the ratio exceeded
100%.

The numerator was not a subset of the denominator. That is the entire bug, and
it is invisible until a day comes along where it tips past 1.

## Why it survived synthetic data

The synthetic generator emits orphan purchases too, at a deliberate 3%. But it
also produces a higher cart rate, so the denominator was always comfortably
larger than the numerator and the ratio never crossed 1. The bug was present the
whole time; the synthetic data simply never pushed it over the threshold.

That is the honest limitation of developing against generated data, and it is
worth stating plainly rather than claiming the synthetic harness caught
everything.

## The fix

Give the conditional rate a numerator that is genuinely a subset:

```sql
-- P(purchase | reached cart) — numerator ⊆ denominator
converting_sessions_via_cart / cart_sessions   as cart_to_purchase_rate

-- kept, but explicitly NOT a proportion and never charted as one
converting_sessions          / cart_sessions   as purchases_per_cart_session

-- promoted to a first-class metric, because it turned out to be interesting
purchase_without_cart_sessions / converting_sessions
                                               as share_conversions_without_cart
```

`share_conversions_without_cart` is now on the dashboard. A purchase with no cart
event is either a data-collection gap or a genuinely different checkout path, and
either way it is a number a PM should see rather than one buried inside a broken
ratio.

## What I did not do

I did not relax the test. The bounds check is unchanged in spirit and now covers
one more column. The metric moved to fit reality; the invariant stayed.

## Takeaway

The rate-bounds test failed on 22 days of real data because ~3% of converting
sessions contained a purchase with no cart event, pushing `purchases / carts`
above 100%. Rather than relaxing the invariant, the metric was split into a true
conditional rate (`carted_purchases / carts`) and a separate ratio, promoting
direct checkouts without cart events to their own tracked diagnostic. Synthetic
data hid the edge case because its cart rate was artificially high — a reminder
to validate metric invariants against real production distributions.
