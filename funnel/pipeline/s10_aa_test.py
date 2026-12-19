"""Stage 10 — A/A testing on real traffic.

This is the stage that answers the killer question: "your A/B test was simulated,
so what did you actually learn?"

The honest answer: a simulated *treatment* teaches you nothing about user
behaviour. But an A/A test on real traffic is not simulated — the data is real,
the clustering is real, and it tests the one thing you actually control, which is
whether your ANALYSIS is correct. A correct analysis pipeline rejects the null
5% of the time when there is no effect. If it rejects 12% of the time, every
result it will ever produce is untrustworthy, and no amount of experiment volume
fixes it.

What is measured here, over {aa_replications} random 50/50 splits of real users:

  1. The naive session-level test that treats sessions as independent.
  2. The delta-method (cluster-robust) test on the same ratio metric.
  3. SRM checked on the randomisation unit (users) vs on sessions.

The primary metric is a RATIO OF SUMS — purchasing sessions / sessions — with
randomisation at the user level. That combination is the single most common
source of false positives in industry A/B testing, because the denominator is
itself random and correlated with the numerator.

Delta method for R = sum(X)/sum(N), i.i.d. over users:

    Var(R) ~= [ Var(X) - 2R*Cov(X,N) + R^2*Var(N) ] / (n * mean(N)^2)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ALPHA = None  # set in main from config


def ratio_var(X: np.ndarray, N: np.ndarray) -> tuple[float, float]:
    """Delta-method point estimate and variance for R = sum(X)/sum(N)."""
    n = X.size
    mN = N.mean()
    R = X.sum() / N.sum()
    vX = X.var(ddof=1)
    vN = N.var(ddof=1)
    cXN = np.cov(X, N, ddof=1)[0, 1]
    var = (vX - 2 * R * cXN + R * R * vN) / (n * mN * mN)
    return float(R), float(var)


def naive_p(Xt, Nt, Xc, Nc) -> float:
    """Two-proportion z-test pretending every session is independent."""
    xt, nt, xc, nc = Xt.sum(), Nt.sum(), Xc.sum(), Nc.sum()
    pt, pc = xt / nt, xc / nc
    pp = (xt + xc) / (nt + nc)
    se = np.sqrt(pp * (1 - pp) * (1 / nt + 1 / nc))
    if se == 0:
        return 1.0
    return float(2 * (1 - stats.norm.cdf(abs(pt - pc) / se)))


def delta_p(Xt, Nt, Xc, Nc) -> tuple[float, float, float]:
    """Cluster-robust test: users are the independent unit, not sessions."""
    Rt, vt = ratio_var(Xt, Nt)
    Rc, vc = ratio_var(Xc, Nc)
    se = np.sqrt(vt + vc)
    if se == 0:
        return 1.0, Rt - Rc, se
    z = (Rt - Rc) / se
    return float(2 * (1 - stats.norm.cdf(abs(z)))), float(Rt - Rc), float(se)


def srm_p(a: float, b: float) -> float:
    """Chi-square sample-ratio-mismatch test against an expected 50/50 split."""
    tot = a + b
    if tot == 0:
        return 1.0
    exp = tot / 2
    chi2 = (a - exp) ** 2 / exp + (b - exp) ** 2 / exp
    return float(1 - stats.chi2.cdf(chi2, df=1))


def main() -> None:
    global ALPHA
    cfg = CFG["experiment"]
    ALPHA = float(cfg["alpha"])
    reps = int(cfg["aa_replications"])
    banner(f"STAGE 10 — A/A validation ({reps} replications on real users)")

    con = connect(read_only=True)
    df = con.execute("""
        select user_id, exp_sessions, exp_converting_sessions,
               pre_sessions, has_pre_period
        from mart_experiment_units
        where exp_sessions > 0
    """).fetchdf()
    con.close()

    X = df.exp_converting_sessions.to_numpy(float)
    N = df.exp_sessions.to_numpy(float)
    n_users = X.size
    R_all, _ = ratio_var(X, N)
    print(f"  units (users): {n_users:,} · sessions: {int(N.sum()):,} · "
          f"session CVR: {R_all:.4%}")
    print(f"  sessions per user: mean {N.mean():.2f} · max {N.max():.0f} · "
          f"share of users with >1 session {(N > 1).mean():.1%}")

    rng = np.random.default_rng(int(cfg["aa_seed"]))
    res = {k: [] for k in ("p_naive", "p_delta", "se_naive", "se_delta",
                           "srm_user", "srm_session", "diff")}

    for _ in range(reps):
        t = rng.random(n_users) < 0.5
        Xt, Nt, Xc, Nc = X[t], N[t], X[~t], N[~t]
        if Nt.sum() == 0 or Nc.sum() == 0:
            continue
        pn = naive_p(Xt, Nt, Xc, Nc)
        pd_, diff, se_d = delta_p(Xt, Nt, Xc, Nc)

        # naive SE, for the comparison
        xt, nt, xc, nc = Xt.sum(), Nt.sum(), Xc.sum(), Nc.sum()
        pp = (xt + xc) / (nt + nc)
        se_n = np.sqrt(pp * (1 - pp) * (1 / nt + 1 / nc))

        res["p_naive"].append(pn)
        res["p_delta"].append(pd_)
        res["se_naive"].append(se_n)
        res["se_delta"].append(se_d)
        res["diff"].append(diff)
        res["srm_user"].append(srm_p(t.sum(), (~t).sum()))
        res["srm_session"].append(srm_p(Nt.sum(), Nc.sum()))

    r = {k: np.asarray(v) for k, v in res.items()}
    fpr_naive = float((r["p_naive"] < ALPHA).mean())
    fpr_delta = float((r["p_delta"] < ALPHA).mean())
    se_ratio = float((r["se_delta"] / r["se_naive"]).mean())
    srm_u = float((r["srm_user"] < ALPHA).mean())
    srm_s = float((r["srm_session"] < ALPHA).mean())

    # Binomial CI on the measured FPR, so "5.1%" isn't over-read.
    def ci(k):
        lo, hi = stats.binomtest(int(k * len(r['p_naive'])), len(r['p_naive'])
                                 ).proportion_ci(confidence_level=0.95)
        return float(lo), float(hi)

    print(f"\n  FALSE POSITIVE RATE at alpha={ALPHA}  (target {ALPHA:.0%})")
    print(f"    naive session-level test : {fpr_naive:.1%}   {ci(fpr_naive)}")
    print(f"    delta-method (clustered) : {fpr_delta:.1%}   {ci(fpr_delta)}")
    print(f"    naive SE understates the true SE by a factor of {se_ratio:.2f}x")
    print(f"\n  SRM false-alarm rate")
    print(f"    checked on users (correct)   : {srm_u:.1%}")
    print(f"    checked on sessions (wrong)  : {srm_s:.1%}")

    # ---------- a deliberately broken randomiser, to prove SRM fires ----------
    broken = []
    for _ in range(200):
        pr = np.where(df.has_pre_period.to_numpy(), 0.55, 0.50)
        t = rng.random(n_users) < pr
        broken.append(srm_p(t.sum(), (~t).sum()))
    broken_rate = float((np.asarray(broken) < ALPHA).mean())
    print(f"\n  sanity: a randomiser biased 55/45 for returning users is caught by the "
          f"user-level SRM check {broken_rate:.0%} of the time")

    # ---------- figure ----------
    fig, ax = plt.subplots(1, 3, figsize=(15, 4))
    ax[0].hist(r["p_naive"], bins=20, range=(0, 1), color="#c2452d", alpha=.75)
    ax[0].axhline(len(r["p_naive"]) / 20, color="k", ls="--", lw=1, label="uniform")
    ax[0].set_title(f"Naive session-level p-values\nFPR = {fpr_naive:.1%}")
    ax[0].set_xlabel("p-value"); ax[0].legend(frameon=False, fontsize=8)

    ax[1].hist(r["p_delta"], bins=20, range=(0, 1), color="#2f6f62", alpha=.85)
    ax[1].axhline(len(r["p_delta"]) / 20, color="k", ls="--", lw=1, label="uniform")
    ax[1].set_title(f"Delta-method p-values\nFPR = {fpr_delta:.1%}")
    ax[1].set_xlabel("p-value"); ax[1].legend(frameon=False, fontsize=8)

    ax[2].hist(r["se_delta"] / r["se_naive"], bins=30, color="#4a6fa5")
    ax[2].axvline(1.0, color="k", ls="--", lw=1)
    ax[2].set_title(f"SE(delta) / SE(naive)\nmean = {se_ratio:.2f}x")
    ax[2].set_xlabel("ratio")
    fig.tight_layout()
    fig.savefig(p("figures") / "aa_validation.png", dpi=130)
    plt.close(fig)

    save_result("s10_aa", {
        "n_users": int(n_users), "n_sessions": int(N.sum()),
        "session_cvr": R_all, "replications": len(r["p_naive"]),
        "alpha": ALPHA,
        "fpr_naive": fpr_naive, "fpr_naive_ci": ci(fpr_naive),
        "fpr_delta": fpr_delta, "fpr_delta_ci": ci(fpr_delta),
        "mean_se_ratio_delta_over_naive": se_ratio,
        "srm_false_alarm_users": srm_u, "srm_false_alarm_sessions": srm_s,
        "broken_randomiser_srm_detection_rate": broken_rate,
        "mean_sessions_per_user": float(N.mean()),
        "share_users_multi_session": float((N > 1).mean()),
        "aa_effect_mean_pp": float(np.mean(r["diff"]) * 100),
        "aa_effect_sd_pp": float(np.std(r["diff"]) * 100),
    })


if __name__ == "__main__":
    main()
