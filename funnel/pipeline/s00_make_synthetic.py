"""Stage 00 — synthetic clickstream in the EXACT REES46 schema.

Why this exists: the real Kaggle files are ~15 GB and take hours to pull. This
generator emits the identical columns, dtypes, timestamp format and known data
quirks, so every downstream stage is written, run and debugged *before* the real
data lands. On the day the download finishes you flip `data.mode: real` in
config.yml and rerun — nothing else changes.

Quirks deliberately reproduced (all present in the real REES46 dump):
  * exact duplicate rows
  * null category_code and brand
  * a vendor-supplied `user_session` that MISSES some real session boundaries
  * purchases with no preceding cart event
  * price changes on a subset of products during the Black Friday window
  * heavy right-skew in per-user activity and in product popularity

It also writes data/raw/_synthetic_truth.parquet holding the TRUE session ids.
That file exists only for synthetic mode, and only to score the sessionizer
(see s03). It is never read by any model or metric.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pipeline.config import CFG, ROOT, banner, p

RNG_CATS = [
    ("electronics.smartphone", 220.0), ("electronics.audio.headphone", 55.0),
    ("electronics.video.tv", 380.0), ("electronics.clocks", 90.0),
    ("computers.notebook", 640.0), ("computers.peripherals.mouse", 18.0),
    ("appliances.kitchen.refrigerators", 520.0), ("appliances.kitchen.washer", 340.0),
    ("appliances.environment.vacuum", 120.0), ("apparel.shoes", 48.0),
    ("apparel.trousers", 30.0), ("furniture.living_room.sofa", 410.0),
    ("furniture.bedroom.bed", 290.0), ("auto.accessories.player", 75.0),
    ("kids.toys", 22.0), ("sport.bicycle", 260.0),
    ("construction.tools.light", 35.0), ("stationery.cartrige", 14.0),
]
BRANDS = ["samsung", "apple", "xiaomi", "huawei", "lg", "sony", "bosch", "lenovo",
          "hp", "acer", "asus", "philips", "indesit", "beko", "artel", "nokia",
          "oppo", "respect", "elenberg", "cordiant"]


def main() -> None:
    banner("STAGE 00 — synthetic clickstream (REES46 schema)")
    cfg = CFG["data"]
    rng = np.random.default_rng(cfg["synthetic_seed"])
    n_target = int(cfg["synthetic_events"])

    t0 = pd.Timestamp(cfg["window_start"])
    t1 = pd.Timestamp(cfg["window_end"]) + pd.Timedelta(days=1)
    span_s = int((t1 - t0).total_seconds())

    # ---------- catalogue ----------
    n_products = max(2000, n_target // 400)
    cat_idx = rng.integers(0, len(RNG_CATS), n_products)
    cat_codes = np.array([RNG_CATS[i][0] for i in cat_idx], dtype=object)
    cat_means = np.array([RNG_CATS[i][1] for i in cat_idx])
    product_id = rng.integers(1_000_000, 60_000_000, n_products)
    category_id = (2_053_013_550_000_000_000 + cat_idx * 1_000_000 +
                   rng.integers(0, 900_000, n_products)).astype("int64")
    price = np.round(cat_means * rng.lognormal(0.0, 0.45, n_products), 2)
    brand = np.array(rng.choice(BRANDS, n_products), dtype=object)
    # real data: ~32% category_code null, ~14% brand null
    cat_codes[rng.random(n_products) < 0.32] = None
    brand[rng.random(n_products) < 0.14] = None
    # product popularity is heavy tailed: top 5% of SKUs carry most views
    pop = rng.pareto(1.1, n_products) + 0.05
    pop = pop / pop.sum()

    # ---------- users ----------
    # ~24.8 events/user given the geometric params below; calibrate so the file
    # lands near the requested event count.
    n_users = max(5000, int(n_target / 29.6))
    user_id = rng.integers(300_000_000, 600_000_000, n_users)
    # latent per-user buying propensity -> makes user-history features genuinely
    # predictive, so the leakage-safe history join has something real to earn.
    # Real marketplaces are a mixture, not a single population: a small
    # high-intent segment buys often and repeatedly, everyone else rarely. That
    # persistence is exactly what pre-period covariates (CUPED) exploit and what
    # user-level clustering inflates variance with, so it has to be in the
    # generator or the experiment machinery gets tested against an easy world.
    is_high_intent = rng.random(n_users) < 0.12
    user_prop = np.where(is_high_intent,
                         0.18 + 0.45 * rng.beta(3.0, 4.0, n_users),
                         rng.beta(1.0, 28.0, n_users))
    n_sessions_user = 1 + rng.geometric(0.28, n_users)

    sess_user_ix = np.repeat(np.arange(n_users), n_sessions_user)
    n_sessions = sess_user_ix.size

    # session length: right skewed, min 1
    sess_len = 1 + rng.geometric(0.19, n_sessions)
    sess_len = np.minimum(sess_len, 120)

    # ---------- session start times: hour-of-day + Black Friday shaping ----------
    starts = rng.integers(0, span_s, n_sessions).astype("int64")
    hod = (t0.hour + (starts // 3600)) % 24
    hour_w = (0.35 + 0.65 * np.sin((hod - 3) / 24 * 2 * np.pi) ** 2)
    keep = rng.random(n_sessions) < hour_w
    starts = np.where(keep, starts, rng.integers(0, span_s, n_sessions))

    bf_lo = int((pd.Timestamp(CFG["experiment"]["blackfriday_start"]) - t0).total_seconds())
    bf_hi = int((pd.Timestamp(CFG["experiment"]["blackfriday_end"]) - t0).total_seconds())
    bf_lo, bf_hi = max(bf_lo, 0), min(bf_hi, span_s)
    if bf_hi > bf_lo:
        n_bf = int(n_sessions * 0.06)
        bf_pick = rng.choice(n_sessions, size=n_bf, replace=False)
        starts[bf_pick] = rng.integers(bf_lo, bf_hi, n_bf)

    order = np.lexsort((starts, sess_user_ix))
    sess_user_ix, sess_len, starts = sess_user_ix[order], sess_len[order], starts[order]

    # ---------- expand to events ----------
    total = int(sess_len.sum())
    ev_sess = np.repeat(np.arange(n_sessions), sess_len)
    pos = np.arange(total) - np.repeat(np.cumsum(sess_len) - sess_len, sess_len)
    # intra-session gaps: exponential, mean ~45s, hard-capped well under the
    # 30-min inactivity rule so true boundaries are unambiguous.
    gaps = np.minimum(rng.exponential(45.0, total), 1500.0)
    gaps[pos == 0] = 0.0
    first_ix = np.cumsum(sess_len) - sess_len          # index of each session's first event
    cs = np.cumsum(gaps)
    offs = cs - np.repeat(cs[first_ix], sess_len)      # seconds since session start
    ev_time_s = np.repeat(starts, sess_len) + offs

    ev_user = sess_user_ix[ev_sess]
    prod_ix = rng.choice(n_products, total, p=pop)

    df = pd.DataFrame({
        "sess": ev_sess.astype("int64"),
        "user_ix": ev_user.astype("int64"),
        "prod_ix": prod_ix.astype("int32"),
        "ts": ev_time_s.astype("float64"),
        "event_type": "view",
    })

    # ---------- funnel: cart / remove_from_cart / purchase ----------
    prop_s = user_prop[sess_user_ix]
    # session-level cart propensity; calibrated so overall session CVR lands in the
    # low single digits, the way a real marketplace does.
    p_cart = np.clip(0.028 + 0.010 * np.log1p(sess_len) + 0.75 * prop_s, 0, 0.6)
    has_cart = rng.random(n_sessions) < p_cart
    cart_sess = np.flatnonzero(has_cart & (sess_len >= 2))

    # A cart is an ADDITIONAL event after the view of that product — it does not
    # replace the view. (Getting this wrong makes the ordered funnel collapse,
    # because the product then has a cart and a purchase but no view.)
    cart_pos = (rng.random(cart_sess.size) * (sess_len[cart_sess] - 1)).astype(int) + 1
    cart_row = first_ix[cart_sess] + cart_pos
    cart = df.loc[cart_row, ["sess", "user_ix", "prod_ix", "ts"]].copy()
    cart["ts"] += rng.exponential(25.0, len(cart)) + 3
    cart["event_type"] = "cart"

    # purchase, conditional on cart
    p_buy = np.clip(0.12 + 1.5 * user_prop[sess_user_ix[cart_sess]], 0, 0.8)
    buy_mask = rng.random(cart_sess.size) < p_buy
    purch = cart.loc[buy_mask].copy()
    purch["ts"] += rng.exponential(90.0, len(purch)) + 5
    purch["event_type"] = "purchase"

    # remove_from_cart on a slice of cart sessions that did NOT buy
    nb = cart.loc[~buy_mask]
    rem = nb.sample(frac=0.42, random_state=11).copy()
    rem["ts"] += rng.exponential(60.0, len(rem)) + 5
    rem["event_type"] = "remove_from_cart"

    # ~3% of purchases arrive with NO cart event — a real quirk of this dump
    orphan_sess = rng.choice(np.flatnonzero(~has_cart & (sess_len >= 2)),
                             size=max(1, int(len(purch) * 0.03)), replace=False)
    orph_row = first_ix[orphan_sess] + sess_len[orphan_sess] - 1
    orph = df.loc[orph_row, ["sess", "user_ix", "prod_ix", "ts"]].copy()
    orph["ts"] += rng.exponential(70.0, len(orph)) + 5
    orph["event_type"] = "purchase"

    df = pd.concat([df, cart, purch, rem, orph], ignore_index=True)
    df = df.sort_values(["user_ix", "ts"], kind="mergesort").reset_index(drop=True)

    # ---------- assemble REES46 columns ----------
    out = pd.DataFrame({
        "event_time": t0 + pd.to_timedelta(df["ts"].values, unit="s"),
        "event_type": df["event_type"].values,
        "product_id": product_id[df["prod_ix"].values],
        "category_id": category_id[df["prod_ix"].values],
        "category_code": cat_codes[df["prod_ix"].values],
        "brand": brand[df["prod_ix"].values],
        "price": price[df["prod_ix"].values],
        "user_id": user_id[df["user_ix"].values],
    })

    # Black Friday markdowns on 18% of SKUs -> something real for the memo to find
    disc_prod = rng.random(n_products) < 0.18
    in_bf = ((out["event_time"] >= CFG["experiment"]["blackfriday_start"]) &
             (out["event_time"] < CFG["experiment"]["blackfriday_end"]))
    out.loc[in_bf & disc_prod[df["prod_ix"].values], "price"] *= 0.72
    out["price"] = out["price"].round(2)

    # vendor user_session: the TRUE session, except 12% of boundaries are missed
    # (two adjacent sessions share an id). This is why s03 rebuilds sessions.
    true_sess = df["sess"].values
    sess_uuid = np.array([f"{h:08x}-{(h >> 8) & 0xffff:04x}-4{(h >> 12) & 0xfff:03x}-"
                          f"a{(h >> 20) & 0xfff:03x}-{(h * 2654435761) % (1 << 48):012x}"
                          for h in ((np.arange(n_sessions, dtype=np.int64) * 2246822519 + 374761393) % (1 << 32)).tolist()],
                         dtype=object)
    merged = np.arange(n_sessions)
    same_user = np.concatenate(([False], sess_user_ix[1:] == sess_user_ix[:-1]))
    miss = same_user & (rng.random(n_sessions) < 0.12)
    for i in np.flatnonzero(miss):
        merged[i] = merged[i - 1]
    out["user_session"] = sess_uuid[merged[true_sess]]

    # exact duplicate rows (~0.1%)
    dup = out.sample(frac=0.001, random_state=7)
    out = pd.concat([out, dup], ignore_index=True)
    out = out.sort_values("event_time", kind="mergesort").reset_index(drop=True)

    raw = p("raw_dir")
    raw.mkdir(parents=True, exist_ok=True)
    fp = raw / "synthetic-events.csv"
    o = out.copy()
    o["event_time"] = o["event_time"].dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    o.to_csv(fp, index=False)

    truth = pd.DataFrame({"user_id": user_id[df["user_ix"].values],
                          "event_time": t0 + pd.to_timedelta(df["ts"].values, unit="s"),
                          "true_session_ix": true_sess})
    truth.to_parquet(raw / "_synthetic_truth.parquet", index=False)

    print(f"  events written : {len(out):,}")
    print(f"  users          : {n_users:,}   products: {n_products:,}   true sessions: {n_sessions:,}")
    print(f"  purchases      : {(out.event_type=='purchase').sum():,}")
    print(f"  file           : {fp.relative_to(ROOT)}  ({fp.stat().st_size/1e6:.0f} MB)")


if __name__ == "__main__":
    main()
