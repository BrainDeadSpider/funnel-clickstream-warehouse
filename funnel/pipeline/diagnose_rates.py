"""Explain a failing assert_rates_bounded, using the marts that are ALREADY built.

Reads only. Rebuilds nothing. Run this before changing anything so the fix is
driven by what the data actually says.

    python -m pipeline.diagnose_rates
"""
from __future__ import annotations

import pandas as pd

from pipeline.config import banner, connect

pd.set_option("display.width", 200)


def main() -> None:
    banner("DIAGNOSE — which rate broke, and why")
    con = connect(read_only=True)

    bad = con.execute("""
        select metric_date,
               session_conversion_rate, session_cart_rate,
               cart_to_purchase_rate, user_conversion_rate
        from agg_daily_metrics
        where session_conversion_rate not between 0 and 1
           or session_cart_rate       not between 0 and 1
           or cart_to_purchase_rate   not between 0 and 1
           or user_conversion_rate    not between 0 and 1
        order by metric_date
    """).fetchdf()

    print(f"  rows failing the bounds test: {len(bad)}\n")
    if len(bad):
        print(bad.to_string(index=False, float_format=lambda v: f"{v:.4f}"))

    for col in ("session_conversion_rate", "session_cart_rate",
                "cart_to_purchase_rate", "user_conversion_rate"):
        n = int(((bad[col] < 0) | (bad[col] > 1)).sum()) if len(bad) else 0
        if n:
            print(f"\n  --> {col} is out of bounds on {n} day(s); "
                  f"max = {bad[col].max():.4f}")

    print("\n  the cause, straight from fct_sessions:\n")
    cause = con.execute("""
        select
            count(*)                                          as sessions,
            count(*) filter (where converted)                 as converting,
            count(*) filter (where reached_cart)              as reached_cart,
            count(*) filter (where converted and reached_cart) as converted_via_cart,
            count(*) filter (where purchased_without_cart)    as purchased_without_cart,
            count(*) filter (where purchased_without_cart)
                / nullif(count(*) filter (where converted), 0)::double
                                                              as share_of_conversions_with_no_cart
        from fct_sessions
    """).fetchdf()
    print(cause.to_string(index=False, float_format=lambda v: f"{v:,.4f}"))

    share = float(cause.share_of_conversions_with_no_cart.iloc[0] or 0)
    print(f"""
  READING:
  {share:.1%} of converting sessions contain a purchase with NO cart event in the
  same session. The old cart_to_purchase_rate divided ALL converting sessions by
  cart sessions, so on days when orphan purchases were common the numerator
  contained sessions the denominator never counted, and the ratio went above 1.

  The data is fine. The metric definition was wrong: a conditional rate must have
  a numerator that is a subset of its denominator. The test did its job.
""")
    con.close()


if __name__ == "__main__":
    main()
