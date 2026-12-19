"""Stage 12 — CUPED: variance reduction using pre-period covariates.

CUPED in one sentence for a PM: use what each user did BEFORE the experiment to
subtract off the part of their behaviour we could already have predicted, so the
comparison is left with less noise and needs fewer users for the same confidence.

Two things are done properly here that are usually skipped:

1. THE METRIC IS A RATIO, SO IT IS LINEARISED FIRST. Textbook CUPED assumes a
   mean of i.i.d. user-level values. Our metric is purchasing-sessions over
   sessions, a ratio of sums. Applying CUPED naively to a ratio gives a variance
   estimate that is simply wrong. The fix is the standard linearisation: replace
   each user with the pseudo-outcome

        L_i = (X_i - R * N_i) / mean(N)

   whose sample mean has the same asymptotic variance as the ratio. CUPED then
   applies to L exactly as the textbook intends.

2. THE CEILING IS REPORTED, NOT HIDDEN. CUPED can only help where a pre-period
   covariate exists. In a marketplace with heavy new-user inflow a large share of
   units have no history at all, and for them theta * (Z - Zbar) is a constant.
   That share is a hard ceiling on the achievable reduction, and it is quoted.

theta = Cov(L, Z) / Var(Z);  L' = L - theta * (Z - mean(Z));  reduction = rho^2.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def linearise(X: np.ndarray, N: np.ndarray) -> tuple[np.ndarray, float]:
    R = X.sum() / N.sum()
    return (X - R * N) / N.mean(), float(R)


def main() -> None:
    cfg = CFG["experiment"]
    alpha = float(cfg["alpha"])
    banner("STAGE 12 — CUPED variance reduction")

    con = connect(read_only=True)
    df = con.execute("""
        select user_id, exp_sessions, exp_converting_sessions,
               pre_sessions, pre_converting_sessions, pre_events, pre_views, pre_gmv,
               has_pre_period
        from mart_experiment_units where exp_sessions > 0
    """).fetchdf()
    con.close()

    X = df.exp_converting_sessions.to_numpy(float)
    N = df.exp_sessions.to_numpy(float)
    L, R = linearise(X, N)
    n = L.size

    # pre-period covariates, all observable strictly before the experiment starts
    Xp = df.pre_converting_sessions.to_numpy(float)
    Np = df.pre_sessions.to_numpy(float)
    has_pre = df.has_pre_period.to_numpy(bool)
    # linearised pre-period version of the SAME metric = the natural covariate
    Lp = np.where(Np > 0, (Xp - R * Np) / max(Np[Np > 0].mean(), 1e-9), 0.0)

    covs = {
        "pre_linearised_cvr": Lp,
        "pre_converting_sessions": Xp,
        "pre_sessions": Np,
        "pre_views": df.pre_views.to_numpy(float),
        "pre_gmv": df.pre_gmv.to_numpy(float),
    }

    def cuped(L, Z):
        theta = np.cov(L, Z, ddof=1)[0, 1] / max(Z.var(ddof=1), 1e-12)
        Ladj = L - theta * (Z - Z.mean())
        rho = np.corrcoef(L, Z)[0, 1]
        red = 1 - Ladj.var(ddof=1) / L.var(ddof=1)
        return theta, Ladj, float(rho), float(red)

    rows = []
    for name, Z in covs.items():
        th, _, rho, red = cuped(L, Z)
        rows.append({"covariate": name, "theta": th, "corr_with_outcome": rho,
                     "variance_reduction": red,
                     "sample_size_multiplier": 1 - red})
    single = pd.DataFrame(rows).sort_values("variance_reduction", ascending=False)

    # multivariate CUPED: regress L on all covariates at once
    Zmat = np.column_stack([covs[k] for k in covs] + [np.ones(n)])
    beta, *_ = np.linalg.lstsq(Zmat, L, rcond=None)
    Lm = L - (Zmat @ beta - (Zmat @ beta).mean())
    red_multi = float(1 - Lm.var(ddof=1) / L.var(ddof=1))

    best = single.iloc[0]
    print(f"  outcome variance (linearised) = {L.var(ddof=1):.4e} over {n:,} users")
    print("\n  single-covariate CUPED")
    print(single.to_string(index=False, float_format=lambda v: f"{v: .5f}"))
    print(f"\n  multivariate CUPED (all covariates): variance reduction "
          f"{red_multi:.2%}  -> needs {1-red_multi:.1%} of the sample size")

    # ---------- the ceiling ----------
    share_no_pre = float((~has_pre).mean())
    Lr, Zr = L[has_pre], covs["pre_linearised_cvr"][has_pre]
    _, _, rho_r, red_r = cuped(Lr, Zr)
    print(f"\n  {share_no_pre:.1%} of units have NO pre-period at all — for them the "
          f"adjustment is a constant.")
    print(f"  restricted to returning users, the same covariate gives "
          f"{red_r:.2%} reduction (vs {best.variance_reduction:.2%} overall)")

    # ---------- does CUPED break the false positive rate? ----------
    # It must not. If applying CUPED moves the A/A rejection rate away from alpha,
    # the adjustment is being estimated in a way that leaks the split.
    rng = np.random.default_rng(int(cfg["aa_seed"]) + 1)
    Zbest = covs[best.covariate]
    reps = min(int(cfg["aa_replications"]), 600)
    p_plain, p_cuped = [], []
    for _ in range(reps):
        t = rng.random(n) < 0.5
        # theta estimated on POOLED data (standard practice; unbiased under H0)
        th = np.cov(L, Zbest, ddof=1)[0, 1] / max(Zbest.var(ddof=1), 1e-12)
        Ladj = L - th * (Zbest - Zbest.mean())
        for arr, out in ((L, p_plain), (Ladj, p_cuped)):
            a, b = arr[t], arr[~t]
            se = np.sqrt(a.var(ddof=1) / a.size + b.var(ddof=1) / b.size)
            z = (a.mean() - b.mean()) / max(se, 1e-15)
            out.append(2 * (1 - stats.norm.cdf(abs(z))))
    fpr_plain = float((np.asarray(p_plain) < alpha).mean())
    fpr_cuped = float((np.asarray(p_cuped) < alpha).mean())
    print(f"\n  A/A false-positive rate  plain {fpr_plain:.1%} · CUPED {fpr_cuped:.1%} "
          f"(both must sit near {alpha:.0%} — CUPED buys precision, not significance)")

    # ---------- MDE improvement ----------
    prev = ROOT / "results" / "s11_power.json"
    mde_note = {}
    if prev.exists():
        import json
        with open(prev, encoding="utf-8") as fh:
            s11 = json.load(fh)
        f = np.sqrt(1 - red_multi)
        mde_note = {"mde_multiplier_after_cuped": float(f),
                    "example_days_for_2pct_lift_before":
                        s11["sample_size_table"][1]["days_at_current_traffic"],
                    "example_days_for_2pct_lift_after":
                        s11["sample_size_table"][1]["days_at_current_traffic"] * (1 - red_multi)}
        print(f"  effect on runtime: a 2% relative lift needs "
              f"{mde_note['example_days_for_2pct_lift_before']:.0f} days without CUPED, "
              f"{mde_note['example_days_for_2pct_lift_after']:.0f} with it")

    # ---------- figure ----------
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ax[0].barh(single.covariate, single.variance_reduction * 100, color="#2f6f62")
    ax[0].axvline(red_multi * 100, color="#c2452d", ls="--",
                  label=f"all covariates: {red_multi:.1%}")
    ax[0].set_xlabel("variance reduction (%)"); ax[0].set_title("CUPED by covariate")
    ax[0].legend(frameon=False, fontsize=8)

    ax[1].hist(L, bins=60, alpha=.6, label=f"raw (var {L.var(ddof=1):.2e})", color="#c2452d")
    ax[1].hist(Lm, bins=60, alpha=.6, label=f"CUPED (var {Lm.var(ddof=1):.2e})", color="#2f6f62")
    ax[1].set_title("Linearised outcome, before vs after")
    ax[1].legend(frameon=False, fontsize=8); ax[1].set_yscale("log")
    fig.tight_layout()
    fig.savefig(p("figures") / "cuped.png", dpi=130)
    plt.close(fig)

    save_result("s12_cuped", {
        "n_users": int(n), "outcome_variance": float(L.var(ddof=1)),
        "single_covariate": single.to_dict("records"),
        "best_covariate": str(best.covariate),
        "best_single_reduction": float(best.variance_reduction),
        "multivariate_reduction": red_multi,
        "share_units_without_pre_period": share_no_pre,
        "reduction_returning_users_only": red_r,
        "aa_fpr_plain": fpr_plain, "aa_fpr_cuped": fpr_cuped,
        **mde_note,
    })


if __name__ == "__main__":
    main()
