"""Stage 22 — Uplift / CATE Meta-Learners (S, T, X, and Doubly Robust Learners).

Why extend the propensity model to Uplift / CATE?
-------------------------------------------------
Stage 20 (`s20_train_propensity.py`) predicts P(buy | X) — who *will* buy.
Targeting high-propensity users with an incentive (discount / free-shipping nudge)
wastes budget on "Sure Things" who were going to convert anyway. The economically
optimal targeting score is the Conditional Average Treatment Effect (CATE):

    tau(x) = E[Y(1) - Y(0) | X = x]

Because the REES46 clickstream is observational (no randomized incentive column),
this stage runs two rigorously separated, scientifically honest analyses:

  Track A — Semi-Synthetic Heterogeneous Treatment Recovery (Ground-Truth CATE):
    Consistent with Stage 13 (`s13_effect_injection.py`), we take real early-session
    feature rows from `mart_ml_session_features` (preserving the exact temporal
    train/test split) and inject a known heterogeneous treatment effect tau(x):
      * Persuadables (active browsing without cart yet, moderate price sensitivity)
        get a +5–8 pp lift.
      * Sure Things (already added to cart + high prior conversion rate) get ~0 pp.
      * Friction-sensitive low-intent sessions get slight negative lift (-0.5 pp).
    We benchmark BOTH randomized assignment (RCT, e(x) = 0.5) AND confounded
    assignment (selection bias e(x) varying with user history/cart) across:
      1. Propensity Baseline (raw P(Y=1 | X)) — proves targeting Sure Things fails
      2. S-Learner  (single XGBoost with treatment indicator T)
      3. T-Learner  (separate treated mu_1(x) and control mu_0(x) XGBoost models)
      4. X-Learner  (cross-imputed D_1, D_0 blended by propensity score e(x))
      5. DR-Learner (cross-fitted AIPW doubly-robust pseudo-outcome regressed on X)
    Measured by PEHE (RMSE vs true tau), Qini coefficient, AUUC, and Top-20%
    persuasion ROI lift.

  Track B — Observational Quasi-Treatment Diagnostic (Real REES46, Zero Injection):
    Evaluates below-category-median price exposure (`f_price_vs_category_median < 0.85`)
    with propensity-score overlap diagnostics, covariate balance (SMD before/after IPW),
    and DR-Learner heterogeneity — with explicit unmeasured-confounding caveats.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.model_selection import KFold
from xgboost import XGBClassifier, XGBRegressor

from pipeline.config import CFG, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


DROP = [
    "session_key", "user_id", "session_start", "cutoff_at",
    "max_feature_event_time", "first_purchase_at", "label_purchase_after_cutoff",
    "n_purchases_after_cutoff", "n_purchases_before_cutoff",
    "gmv_after_cutoff", "split", "f_first_category_l1",
]


def load_sample(n_train: int = 250_000, n_test: int = 150_000) -> tuple[pd.DataFrame, pd.DataFrame, list[str]]:
    """Deterministically sample real train & test sessions from `mart_ml_session_features`."""
    con = connect(read_only=True)
    tr = con.execute(f"""
        SELECT * FROM mart_ml_session_features
        WHERE split = 'train'
        USING SAMPLE {n_train} ROWS (reservoir, 4242)
    """).fetchdf()
    te = con.execute(f"""
        SELECT * FROM mart_ml_session_features
        WHERE split = 'test'
        USING SAMPLE {n_test} ROWS (reservoir, 4243)
    """).fetchdf()
    con.close()

    feats = [c for c in tr.columns if c not in DROP]
    for df in (tr, te):
        for c in feats:
            if df[c].dtype == "bool":
                df[c] = df[c].astype(np.float32)
            else:
                df[c] = pd.to_numeric(df[c], errors="coerce").astype(np.float32)
        df["label_purchase_after_cutoff"] = df["label_purchase_after_cutoff"].astype(np.int32)

    # Fit median imputer on TRAIN only (zero leakage)
    med = tr[feats].median()
    tr[feats] = tr[feats].fillna(med)
    te[feats] = te[feats].fillna(med)
    return tr, te, feats


def qini_curve(y: np.ndarray, t: np.ndarray, score: np.ndarray, n_bins: int = 50):
    """Compute cumulative incremental gains (Qini curve) and normalized Qini coefficient."""
    order = np.argsort(-score)
    y_o, t_o = y[order], t[order]
    n = len(y_o)
    idx = np.linspace(0, n, n_bins + 1, dtype=int)

    fracs = []
    gains = []
    for k in idx:
        if k == 0:
            fracs.append(0.0)
            gains.append(0.0)
            continue
        yk, tk = y_o[:k], t_o[:k]
        nt = tk.sum()
        nc = k - nt
        if nt == 0 or nc == 0:
            gain = 0.0
        else:
            # Cumulative incremental conversions if targeting top-k population
            rate_t = yk[tk == 1].mean()
            rate_c = yk[tk == 0].mean()
            gain = (rate_t - rate_c) * k
        fracs.append(k / n)
        gains.append(gain)

    fracs = np.array(fracs)
    gains = np.array(gains)
    # Random targeting baseline connects (0, 0) to (1, gains[-1])
    random_gains = fracs * gains[-1]
    auuc = float(np.trapezoid(gains / n, fracs))
    qini_area = float(np.trapezoid((gains - random_gains) / n, fracs))
    return fracs, gains / n, random_gains / n, auuc, qini_area


def _xgb_clf(seed: int = 42) -> XGBClassifier:
    return XGBClassifier(
        n_estimators=160, max_depth=5, learning_rate=0.06,
        subsample=0.8, colsample_bytree=0.8, reg_lambda=2.0,
        tree_method="hist", n_jobs=4, random_state=seed, eval_metric="logloss",
    )


def _xgb_reg(seed: int = 42) -> XGBRegressor:
    return XGBRegressor(
        n_estimators=160, max_depth=5, learning_rate=0.06,
        subsample=0.8, colsample_bytree=0.8, reg_lambda=2.0,
        tree_method="hist", n_jobs=4, random_state=seed,
    )


def fit_meta_learners(
    X_tr: np.ndarray, t_tr: np.ndarray, y_tr: np.ndarray,
    X_te: np.ndarray, e_known: np.ndarray | None = None, seed: int = 42,
) -> dict[str, np.ndarray]:
    """Fit Propensity, S-Learner, T-Learner, X-Learner, and Cross-Fitted DR-Learner."""
    preds: dict[str, np.ndarray] = {}

    # 0. Raw Propensity Baseline (predicts P(Y=1 | X), ignores treatment heterogeneity)
    prop_y = _xgb_clf(seed).fit(X_tr, y_tr)
    preds["propensity_baseline"] = prop_y.predict_proba(X_te)[:, 1]

    # 1. S-Learner: single model with T appended
    s_model = _xgb_clf(seed + 1).fit(np.column_stack([X_tr, t_tr]), y_tr)
    mu1_s = s_model.predict_proba(np.column_stack([X_te, np.ones(len(X_te))]))[:, 1]
    mu0_s = s_model.predict_proba(np.column_stack([X_te, np.zeros(len(X_te))]))[:, 1]
    preds["s_learner"] = mu1_s - mu0_s

    # 2. T-Learner: separate treated & control outcome models
    m1 = _xgb_clf(seed + 2).fit(X_tr[t_tr == 1], y_tr[t_tr == 1])
    m0 = _xgb_clf(seed + 3).fit(X_tr[t_tr == 0], y_tr[t_tr == 0])
    preds["t_learner"] = m1.predict_proba(X_te)[:, 1] - m0.predict_proba(X_te)[:, 1]

    # Propensity score e(x) = P(T=1 | X) (clipped for overlap stability)
    if e_known is not None:
        e_tr = np.clip(e_known, 0.05, 0.95)
        e_model = _xgb_clf(seed + 4).fit(X_tr, t_tr)
        e_te = np.clip(e_model.predict_proba(X_te)[:, 1], 0.05, 0.95)
    else:
        e_model = _xgb_clf(seed + 4).fit(X_tr, t_tr)
        e_tr = np.clip(e_model.predict_proba(X_tr)[:, 1], 0.05, 0.95)
        e_te = np.clip(e_model.predict_proba(X_te)[:, 1], 0.05, 0.95)

    # 3. X-Learner: cross-imputed treatment effects weighted by propensity score
    d1 = y_tr[t_tr == 1] - m0.predict_proba(X_tr[t_tr == 1])[:, 1]
    d0 = m1.predict_proba(X_tr[t_tr == 0])[:, 1] - y_tr[t_tr == 0]
    tau1 = _xgb_reg(seed + 5).fit(X_tr[t_tr == 1], d1)
    tau0 = _xgb_reg(seed + 6).fit(X_tr[t_tr == 0], d0)
    preds["x_learner"] = e_te * tau0.predict(X_te) + (1.0 - e_te) * tau1.predict(X_te)

    # 4. Cross-fitted Doubly Robust (DR / AIPW) Learner (K=3 folds)
    kf = KFold(n_splits=3, shuffle=True, random_state=seed)
    psi = np.zeros(len(X_tr), dtype=np.float64)
    for tr_idx, val_idx in kf.split(X_tr):
        Xt, tt, yt = X_tr[tr_idx], t_tr[tr_idx], y_tr[tr_idx]
        Xv, tv, yv = X_tr[val_idx], t_tr[val_idx], y_tr[val_idx]
        c1 = _xgb_clf(seed + 10).fit(Xt[tt == 1], yt[tt == 1])
        c0 = _xgb_clf(seed + 11).fit(Xt[tt == 0], yt[tt == 0])
        ce = _xgb_clf(seed + 12).fit(Xt, tt)
        mu1_v = c1.predict_proba(Xv)[:, 1]
        mu0_v = c0.predict_proba(Xv)[:, 1]
        ev = np.clip(ce.predict_proba(Xv)[:, 1], 0.05, 0.95)
        psi[val_idx] = (
            (mu1_v - mu0_v)
            + tv * (yv - mu1_v) / ev
            - (1.0 - tv) * (yv - mu0_v) / (1.0 - ev)
        )
    dr_model = _xgb_reg(seed + 13).fit(X_tr, psi)
    preds["dr_learner"] = dr_model.predict(X_te)

    return preds


def true_cate_fn(df: pd.DataFrame) -> np.ndarray:
    """Realistic heterogeneous treatment lift tau(x) for an early-session incentive.

    * Persuadables: active browsing (n_views >= 2), no cart yet, above-median price
      -> +6.5 pp lift (+8.0 pp if first-time visitor with price sensitivity).
    * Sure Things: already added to cart (`f_has_cart == 1`) + prior buyer
      -> +0.2 pp (negligible incremental gain; coupon just burns margin).
    * Low-intent / distracted (`f_n_events <= 2` and low price) -> -0.5 pp friction.
    """
    has_cart = df["f_has_cart"].to_numpy(float)
    price_rel = df["f_price_vs_category_median"].to_numpy(float)
    prior_cvr = df["f_prior_conversion_rate"].to_numpy(float)
    n_views = df["f_n_views"].to_numpy(float)
    is_first = df["f_is_first_session"].to_numpy(float)

    persuadable = (has_cart < 0.5) & (n_views >= 2) & (price_rel >= 0.95)
    sure_thing = (has_cart >= 0.5) | (prior_cvr >= 0.15)
    friction = (has_cart < 0.5) & (n_views < 2) & (price_rel < 0.85)

    tau = np.full(len(df), 0.008, dtype=np.float64)
    tau = np.where(persuadable, 0.065 + 0.015 * is_first, tau)
    tau = np.where(sure_thing, 0.002, tau)
    tau = np.where(friction, -0.005, tau)
    return tau


def run_semisynthetic_benchmark(tr: pd.DataFrame, te: pd.DataFrame, feats: list[str],
                                confounded: bool, seed: int) -> tuple[dict, dict]:
    rng = np.random.default_rng(seed)
    X_tr = tr[feats].to_numpy(np.float32)
    X_te = te[feats].to_numpy(np.float32)
    y0_tr = tr["label_purchase_after_cutoff"].to_numpy(int)
    y0_te = te["label_purchase_after_cutoff"].to_numpy(int)

    tau_tr = true_cate_fn(tr)
    tau_te = true_cate_fn(te)

    # Propensity e(x): 0.5 under RCT, or skewed toward returning/cart users under confounding
    if confounded:
        logit_tr = -0.3 + 0.9 * tr["f_has_cart"].to_numpy(float) + 0.5 * (tr["f_prior_sessions"].to_numpy(float) > 0)
        logit_te = -0.3 + 0.9 * te["f_has_cart"].to_numpy(float) + 0.5 * (te["f_prior_sessions"].to_numpy(float) > 0)
        e_tr = 1.0 / (1.0 + np.exp(-logit_tr))
        e_te = 1.0 / (1.0 + np.exp(-logit_te))
    else:
        e_tr = np.full(len(tr), 0.5)
        e_te = np.full(len(te), 0.5)

    t_tr = (rng.random(len(tr)) < e_tr).astype(int)
    t_te = (rng.random(len(te)) < e_te).astype(int)

    # Inject heterogeneous lift ONLY on treated units (preserving real baseline Y(0) structure!)
    def apply_treatment(y0, t, tau, r):
        y = y0.copy()
        pos_mask = (t == 1) & (tau > 0) & (y0 == 0)
        neg_mask = (t == 1) & (tau < 0) & (y0 == 1)
        # Scale flip probability by remaining headroom so E[Y(1)-Y(0)|X] ≈ tau(x)
        y[pos_mask] = (r.random(pos_mask.sum()) < np.clip(tau[pos_mask] / 0.92, 0.0, 0.95)).astype(int)
        y[neg_mask] = (r.random(neg_mask.sum()) >= np.clip(-tau[neg_mask] / 0.08, 0.0, 0.5)).astype(int)
        return y

    y_tr = apply_treatment(y0_tr, t_tr, tau_tr, rng)
    y_te = apply_treatment(y0_te, t_te, tau_te, rng)

    preds = fit_meta_learners(X_tr, t_tr, y_tr, X_te, e_known=None if confounded else e_tr, seed=seed)

    summary = {}
    curves = {}
    for name, score in preds.items():
        fracs, gains, rand_gains, auuc, qini = qini_curve(y_te, t_te, score)
        curves[name] = (fracs, gains, rand_gains)
        # True incremental lift captured in top 20% targeted cohort
        top20 = np.argsort(-score)[: int(0.20 * len(score))]
        top20_true_cate = float(tau_te[top20].mean())
        pehe = None if name == "propensity_baseline" else round(float(np.sqrt(np.mean((score - tau_te) ** 2))), 5)
        corr = round(float(np.corrcoef(score, tau_te)[0, 1]), 4)
        summary[name] = {
            "pehe": pehe,
            "cate_corr": corr,
            "qini_coeff": round(qini, 5),
            "auuc": round(auuc, 5),
            "top20_true_cate_pp": round(top20_true_cate * 100, 3),
        }
    return summary, curves


def run_observational_diagnostic(tr: pd.DataFrame, te: pd.DataFrame, feats: list[str]) -> dict:
    """Real REES46 observational diagnostic: below-category-median price exposure."""
    price_cols = {
        "f_price_vs_category_median", "f_max_price_vs_category_p90",
        "f_mean_price", "f_max_price", "f_min_price", "f_sum_price", "f_std_price",
    }
    cov_feats = [f for f in feats if f not in price_cols]

    X_tr = tr[cov_feats].to_numpy(np.float32)
    X_te = te[cov_feats].to_numpy(np.float32)
    t_tr = (tr["f_price_vs_category_median"].to_numpy(float) < 0.85).astype(int)
    t_te = (te["f_price_vs_category_median"].to_numpy(float) < 0.85).astype(int)
    y_tr = tr["label_purchase_after_cutoff"].to_numpy(int)
    y_te = te["label_purchase_after_cutoff"].to_numpy(int)

    e_mod = _xgb_clf(99).fit(X_tr, t_tr)
    e_te = np.clip(e_mod.predict_proba(X_te)[:, 1], 0.02, 0.98)
    common_support = float(((e_te >= 0.05) & (e_te <= 0.95)).mean())

    # Standardized Mean Difference (SMD) before vs after IPW on key confounders
    def smd_table(X_df, t, w=None):
        out = {}
        for col in ("f_has_cart", "f_n_events", "f_prior_sessions", "f_prior_conversion_rate"):
            v = X_df[col].to_numpy(float)
            if w is None:
                m1, m0 = v[t == 1].mean(), v[t == 0].mean()
                sd = np.sqrt(0.5 * (v[t == 1].var() + v[t == 0].var()) + 1e-12)
            else:
                w1, w0 = w[t == 1], w[t == 0]
                m1 = np.average(v[t == 1], weights=w1)
                m0 = np.average(v[t == 0], weights=w0)
                sd = np.sqrt(0.5 * (v[t == 1].var() + v[t == 0].var()) + 1e-12)
            out[col] = round(float(abs(m1 - m0) / sd), 4)
        return out

    ipw = np.where(t_te == 1, 1.0 / e_te, 1.0 / (1.0 - e_te))
    smd_raw = smd_table(te, t_te)
    smd_ipw = smd_table(te, t_te, ipw)

    # Fit DR-Learner on real observational data
    m1 = _xgb_clf(101).fit(X_tr[t_tr == 1], y_tr[t_tr == 1])
    m0 = _xgb_clf(102).fit(X_tr[t_tr == 0], y_tr[t_tr == 0])
    mu1 = m1.predict_proba(X_te)[:, 1]
    mu0 = m0.predict_proba(X_te)[:, 1]
    aipw_scores = (mu1 - mu0) + t_te * (y_te - mu1) / e_te - (1.0 - t_te) * (y_te - mu0) / (1.0 - e_te)

    return {
        "quasi_treatment": "f_price_vs_category_median < 0.85 (below-median price exposure)",
        "treated_share_test": round(float(t_te.mean()), 4),
        "common_support_05_95": round(common_support, 4),
        "smd_before_ipw": smd_raw,
        "smd_after_ipw": smd_ipw,
        "naive_diff_pp": round(float((y_te[t_te == 1].mean() - y_te[t_te == 0].mean()) * 100), 3),
        "aipw_ate_pp": round(float(aipw_scores.mean() * 100), 3),
        "caveat": (
            "Observational diagnostic only — unmeasured confounders (product quality, "
            "brand demand, intent to buy accessories vs phones) violate strong ignorability; "
            "do not treat AIPW estimate as causal without randomization."
        ),
    }


def main() -> None:
    banner("STAGE 22 — Uplift / CATE Meta-Learners (S / T / X / DR)")
    tr, te, feats = load_sample(n_train=250_000, n_test=150_000)
    print(f"  Sampled train={len(tr):,} test={len(te):,} features={len(feats)}")

    print("\n  Running Track A1: Semi-Synthetic Heterogeneous CATE (RCT, e=0.5)...")
    rct_res, rct_curves = run_semisynthetic_benchmark(tr, te, feats, confounded=False, seed=2201)
    for k, v in rct_res.items():
        print(f"    [RCT]        {k:<22} Qini={v['qini_coeff']:+.5f}  PEHE={str(v['pehe']):<8}  "
              f"corr={v['cate_corr']:+.3f}  Top20% true CATE=+{v['top20_true_cate_pp']:.2f}pp")

    print("\n  Running Track A2: Semi-Synthetic Heterogeneous CATE (Confounded Selection Bias)...")
    obs_sim_res, obs_curves = run_semisynthetic_benchmark(tr, te, feats, confounded=True, seed=2202)
    for k, v in obs_sim_res.items():
        print(f"    [Confounded] {k:<22} Qini={v['qini_coeff']:+.5f}  PEHE={str(v['pehe']):<8}  "
              f"corr={v['cate_corr']:+.3f}  Top20% true CATE=+{v['top20_true_cate_pp']:.2f}pp")

    print("\n  Running Track B: Real Observational Quasi-Treatment Diagnostic...")
    obs_real = run_observational_diagnostic(tr, te, feats)
    print(f"    Common support [0.05, 0.95]: {obs_real['common_support_05_95']*100:.1f}% | "
          f"Naive diff={obs_real['naive_diff_pp']:+.2f}pp | AIPW={obs_real['aipw_ate_pp']:+.2f}pp")
    print(f"    SMD before IPW: {obs_real['smd_before_ipw']}")
    print(f"    SMD after  IPW: {obs_real['smd_after_ipw']}")

    # Plot Qini curves (RCT & Confounded)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4.6))
    styles = {
        "propensity_baseline": ("Propensity Baseline (P(Y=1|X))", "crimson", "--"),
        "s_learner": ("S-Learner", "#f59e0b", "-."),
        "t_learner": ("T-Learner", "#3b82f6", ":"),
        "x_learner": ("X-Learner", "#8b5cf6", "-"),
        "dr_learner": ("DR-Learner (AIPW)", "#16a34a", "-"),
    }
    for ax, title, curves in [
        (ax1, "Qini Curve — Randomized Treatment (RCT)", rct_curves),
        (ax2, "Qini Curve — Confounded Selection Bias", obs_curves),
    ]:
        first_fracs, _, rand_gains = next(iter(curves.values()))
        ax.plot(first_fracs * 100, rand_gains * 100, "k:", lw=1.2, label="Random Targeting")
        for key, (lbl, col, ls) in styles.items():
            fr, gn, _ = curves[key]
            ax.plot(fr * 100, gn * 100, color=col, ls=ls, lw=2.0, label=lbl)
        ax.set_xlabel("% of Sessions Targeted (ranked by score)")
        ax.set_ylabel("Cumulative Incremental Conversions (% of pop)")
        ax.set_title(title)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=8)

    fig.tight_layout()
    fig_path = p("figures") / "uplift_qini.png"
    fig_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(fig_path, dpi=150)
    plt.close(fig)

    out = {
        "sample_sizes": {"train": len(tr), "test": len(te), "n_features": len(feats)},
        "true_cate_test_mean_pp": round(float(true_cate_fn(te).mean() * 100), 3),
        "semisynthetic_rct": rct_res,
        "semisynthetic_confounded": obs_sim_res,
        "observational_diagnostic": obs_real,
    }
    save_result("s22_uplift_cate", out)
    print(f"  Saved figure -> {fig_path}")


if __name__ == "__main__":
    main()
