"""Stage 05 — funnel, cohorts and the numbers the memo is built from.

Produces the two or three findings that get memorised for interviews. The bar
for including a finding here: it must be a NUMBER, it must be surprising or
decision-relevant, and it must survive the obvious follow-up question.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main() -> None:
    banner("STAGE 05 — funnel, cohorts, insights")
    con = connect(read_only=True)
    q = lambda s: con.execute(s).fetchdf()

    # ---------- session funnel ----------
    f = q("""
        select
            count(*)                                       as sessions,
            count(*) filter (where reached_cart)           as cart_sessions,
            count(*) filter (where converted)              as converting_sessions,
            count(*) filter (where converted and reached_cart) as converting_sessions_via_cart,
            count(*) filter (where purchased_without_cart) as purchase_no_cart_sessions,
            sum(gmv_filled)                                as gmv,
            avg(duration_seconds)                          as mean_duration_s,
            median(n_events)                               as median_events
        from fct_sessions
    """).iloc[0].to_dict()
    f["cart_rate"] = f["cart_sessions"] / f["sessions"]
    # ONE definition of this metric in the whole repo, matching agg_daily_metrics.
    # P(purchase | reached cart) needs a numerator that is a SUBSET of the
    # denominator. Dividing all converting sessions by cart sessions is a
    # different quantity and can exceed 1 — this dataset contains purchases with
    # no cart event in the same session. See docs/metric_definitions_note.md.
    f["cart_to_purchase"] = f["converting_sessions_via_cart"] / max(f["cart_sessions"], 1)
    f["purchases_per_cart_session"] = f["converting_sessions"] / max(f["cart_sessions"], 1)
    f["share_conversions_without_cart"] = (
        f["purchase_no_cart_sessions"] / max(f["converting_sessions"], 1))
    f["session_cvr"] = f["converting_sessions"] / f["sessions"]

    # ---------- loose vs ORDERED funnel ----------
    o = q("""
        select
            count(*)                                    as pairs,
            count(*) filter (where viewed)              as viewed,
            count(*) filter (where carted)              as carted,
            count(*) filter (where purchased)           as purchased,
            count(*) filter (where view_then_cart)      as ordered_view_cart,
            count(*) filter (where ordered_full_funnel) as ordered_full,
            count(*) filter (where purchase_without_cart) as buy_no_cart,
            median(seconds_view_to_cart)                as med_view_cart_s,
            median(seconds_cart_to_purchase)            as med_cart_buy_s
        from fct_session_product
    """).iloc[0].to_dict()
    loose_full = o["purchased"]
    ordered_full = o["ordered_full"]
    o["ordered_vs_loose_gap_pct"] = 1 - ordered_full / max(loose_full, 1)

    # ---------- cross-session journeys ----------
    j = q("""
        select
            count(*) filter (where ever_purchased)                          as purchased_pairs,
            count(*) filter (where ever_purchased and n_sessions_touching > 1) as multi_session_pairs,
            median(hours_view_to_purchase) filter (where viewed_then_purchased) as median_hours_to_buy,
            quantile_cont(hours_view_to_purchase, 0.9)
                filter (where viewed_then_purchased)                        as p90_hours_to_buy
        from fct_user_product_journey
    """).iloc[0].to_dict()
    j["pct_purchases_spanning_sessions"] = (
        j["multi_session_pairs"] / max(j["purchased_pairs"], 1))

    # ---------- category cuts ----------
    cats = q("""
        select category_l1, session_product_pairs, view_to_cart_rate,
               cart_to_purchase_rate, view_to_purchase_rate
        from fct_funnel_by_category
        where session_product_pairs >= 500
        order by view_to_purchase_rate desc
    """)

    # ---------- retention ----------
    ret = q("""
        select week_offset,
               sum(retained_users) as retained, sum(cohort_size) as base,
               sum(retained_users)/nullif(sum(cohort_size),0)::double as rate,
               count(*) as cohorts_contributing
        from fct_cohort_retention_weekly
        where retention_rate is not null and cohort_week_complete
        group by 1 order by 1
    """)

    # ---------- Black Friday ----------
    bf = q("""
        select is_blackfriday_window,
               count(*) sessions, count(distinct user_id) users,
               avg(converted::int)::double cvr,
               sum(gmv_filled) gmv,
               sum(gmv_filled)/nullif(count(*) filter (where converted),0) gmv_per_conv_session
        from fct_sessions group by 1 order by 1
    """)

    # ---------- new vs returning ----------
    nr = q("""
        select h.is_first_session,
               count(*) sessions,
               avg(s.converted::int)::double cvr,
               avg(s.n_events) events
        from int_user_session_history h
        join fct_sessions s using (session_key)
        group by 1 order by 1
    """)

    print(f"  sessions {int(f['sessions']):,} · cart rate {f['cart_rate']:.2%} · "
          f"cart→purchase {f['cart_to_purchase']:.2%} · session CVR {f['session_cvr']:.2%}")
    print(f"  conversions with no cart event in the same session: "
          f"{f['share_conversions_without_cart']:.2%} "
          f"(loose ratio would read {f['purchases_per_cart_session']:.2%})")
    print(f"  ordered funnel is {o['ordered_vs_loose_gap_pct']:.1%} smaller than the loose one")
    print(f"  purchases whose journey spans >1 session: "
          f"{j['pct_purchases_spanning_sessions']:.1%} "
          f"(median {j['median_hours_to_buy']:.1f}h from first view to purchase)")
    print("\n  weekly retention (complete cohorts only)")
    print(ret.to_string(index=False, float_format=lambda v: f"{v:,.4f}"))
    print("\n  new vs returning sessions")
    print(nr.to_string(index=False, float_format=lambda v: f"{v:,.4f}"))

    # ---------- figures ----------
    fig, ax = plt.subplots(1, 3, figsize=(15, 4))
    steps = ["sessions", "reached cart", "purchased\n(via cart)"]
    vals = [f["sessions"], f["cart_sessions"], f["converting_sessions_via_cart"]]
    b = ax[0].bar(steps, vals, color=["#2f6f62", "#4a9c86", "#7fc4ae"])
    for r, v in zip(b, vals):
        ax[0].text(r.get_x() + r.get_width() / 2, v, f"{int(v):,}\n",
                   ha="center", va="bottom", fontsize=9)
    ax[0].set_title("Session funnel"); ax[0].set_ylabel("sessions")

    d = q("select metric_date, session_conversion_rate, sessions from agg_daily_metrics order by 1")
    ax[1].plot(d.metric_date, d.session_conversion_rate * 100, color="#2f6f62")
    ax[1].axvspan(pd.Timestamp(CFG["experiment"]["blackfriday_start"]),
                  pd.Timestamp(CFG["experiment"]["blackfriday_end"]),
                  color="#c2452d", alpha=.15, label="Black Friday window")
    ax[1].set_title("Daily session conversion rate"); ax[1].set_ylabel("%")
    ax[1].legend(frameon=False, fontsize=8); ax[1].tick_params(axis="x", rotation=45)

    piv = q("""
        select cohort_week, week_offset, retention_rate
        from fct_cohort_retention_weekly
        where cohort_week_complete and week_offset <= 6
    """).pivot(index="cohort_week", columns="week_offset", values="retention_rate")
    im = ax[2].imshow(piv.values, aspect="auto", cmap="BuGn", vmin=0, vmax=1)
    ax[2].set_xticks(range(piv.shape[1])); ax[2].set_xticklabels(piv.columns)
    ax[2].set_yticks(range(piv.shape[0]))
    ax[2].set_yticklabels([str(x)[:10] for x in piv.index], fontsize=7)
    ax[2].set_title("Weekly retention\n(blank = not observable)")
    ax[2].set_xlabel("weeks since first seen")
    fig.colorbar(im, ax=ax[2], fraction=.04)
    fig.tight_layout()
    fp = p("figures") / "funnel_cohorts.png"
    fig.savefig(fp, dpi=130); plt.close(fig)

    # ---------- the insights ----------
    top = cats.iloc[0] if len(cats) else None
    bot = cats.iloc[-1] if len(cats) else None
    insights = []
    insights.append({
        "headline": "The ordered funnel is materially smaller than the funnel most dashboards show",
        "number": f"{o['ordered_vs_loose_gap_pct']:.1%}",
        "detail": (
            f"Counting a session as 'converted' whenever it contains a view, a cart and a "
            f"purchase — regardless of whether they were the same product in that order — "
            f"overstates completed funnels by {o['ordered_vs_loose_gap_pct']:.1%} relative to "
            f"requiring view→cart→purchase on the same product. The loose definition credits "
            f"the funnel for a purchase of something the user arrived intending to buy."),
        "so_what": "Report the ordered rate as the funnel metric; keep the loose rate only as a "
                   "traffic-quality diagnostic.",
    })
    insights.append({
        "headline": "Purchase journeys are not contained in one session",
        "number": f"{j['pct_purchases_spanning_sessions']:.1%}",
        "detail": (
            f"{j['pct_purchases_spanning_sessions']:.1%} of purchased user-product pairs were "
            f"first viewed in an *earlier* session, with a median of "
            f"{j['median_hours_to_buy']:.1f} hours and a p90 of {j['p90_hours_to_buy']:.1f} hours "
            f"between first view and purchase."),
        "so_what": "Session-scoped conversion structurally understates the funnel, and any "
                   "experiment measuring only same-session conversion will under-detect real "
                   "effects. It also sets the minimum sensible experiment duration: shorter than "
                   "the p90 view-to-purchase lag and you truncate the outcome you are measuring.",
    })
    if top is not None and bot is not None:
        insights.append({
            "headline": "The aggregate funnel is an average of very different businesses",
            "number": f"{top.view_to_purchase_rate / max(bot.view_to_purchase_rate, 1e-9):.1f}x",
            "detail": (
                f"View→purchase runs at {top.view_to_purchase_rate:.2%} in "
                f"'{top.category_l1}' versus {bot.view_to_purchase_rate:.2%} in "
                f"'{bot.category_l1}' — a "
                f"{top.view_to_purchase_rate / max(bot.view_to_purchase_rate, 1e-9):.1f}x spread."),
            "so_what": "A single site-wide conversion target is the wrong goal; the metric tree "
                       "segments by category, and experiments should pre-register category as a "
                       "planned cut rather than discovering it afterwards.",
        })

    print("\n  insights:")
    for i in insights:
        print(f"    • {i['headline']} — {i['number']}")

    save_result("s05_funnel", {
        "session_funnel": {k: (float(v) if v is not None else None) for k, v in f.items()},
        "ordered_funnel": {k: (float(v) if v is not None else None) for k, v in o.items()},
        "journeys": {k: (float(v) if v is not None else None) for k, v in j.items()},
        "categories": cats.to_dict("records"),
        "retention": ret.to_dict("records"),
        "blackfriday": bf.to_dict("records"),
        "new_vs_returning": nr.to_dict("records"),
        "insights": insights,
    })
    con.close()


if __name__ == "__main__":
    main()
