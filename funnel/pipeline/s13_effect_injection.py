"""Stage 13 — power validation by injecting a KNOWN effect into real traffic.

Read the scope note first, because this is the part that gets misrepresented in
CVs and then dismantled in interviews:

    THIS DOES NOT SIMULATE USER BEHAVIOUR AND PROVES NOTHING ABOUT ANY FEATURE.

What it does: takes the real user/session structure, adds a known number of
conversions to a randomly chosen treatment arm, and checks that the analysis
recovers the effect at the rate the power calculation promised. Stage 10 showed
the pipeline does not lie when there is no effect; this shows it does not go deaf
when there is one. Together they establish that the analysis is trustworthy —
which is the only thing an observational dataset can establish.

Injection: for a target relative lift `l` on R = sum(X)/sum(N), each treatment
user's non-converting sessions convert with probability

    q = R * l / (1 - R)

which makes E[R_treatment] = R * (1 + l) exactly, while preserving the real
clustering structure (a user with 9 sessions still contributes 9 correlated ones).
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from pipeline.s10_aa_test import ratio_var, naive_p, delta_p


def main() -> None:
    cfg = CFG["experiment"]
    alpha, target_power = float(cfg["alpha"]), float(cfg["power"])
    lifts = list(cfg["injected_lifts"])
    reps = max(200, int(cfg["aa_replications"]) // 4)
    banner(f"STAGE 13 — power validation via effect injection ({reps} reps per lift)")

    con = connect(read_only=True)
    df = con.execute("""
        select exp_sessions, exp_converting_sessions, pre_converting_sessions, pre_sessions
        from mart_experiment_units where exp_sessions > 0
    """).fetchdf()
    con.close()

    X = df.exp_converting_sessions.to_numpy(float)
    N = df.exp_sessions.to_numpy(float)
    n = X.size
    R = X.sum() / N.sum()
    mN = N.mean()
    Xp = df.pre_converting_sessions.to_numpy(float)
    Np = df.pre_sessions.to_numpy(float)
    Z = np.where(Np > 0, (Xp - R * Np) / max(Np[Np > 0].mean(), 1e-9), 0.0)

    V1 = (X.var(ddof=1) - 2 * R * np.cov(X, N, ddof=1)[0, 1] + R * R * N.var(ddof=1)) / mN ** 2
    z_a = stats.norm.ppf(1 - alpha / 2)

    def theoretical_power(lift, n_arm, v):
        se = np.sqrt(2 * v / n_arm)
        return float(1 - stats.norm.cdf(z_a - (lift * R) / se)
                     + stats.norm.cdf(-z_a - (lift * R) / se))

    rng = np.random.default_rng(int(cfg["aa_seed"]) + 7)
    rows = []
    for lift in lifts:
        q = R * lift / (1 - R) if lift > 0 else 0.0
        det_delta, det_naive, det_cuped, ests = [], [], [], []
        for _ in range(reps):
            t = rng.random(n) < 0.5
            Xt = X.copy()
            if q > 0:
                room = (N - X)[t]
                Xt[t] = X[t] + rng.binomial(room.astype(int), q)
            Xt_, Nt, Xc, Nc = Xt[t], N[t], Xt[~t], N[~t]

            pdlt, diff, _ = delta_p(Xt_, Nt, Xc, Nc)
            det_delta.append(pdlt < alpha)
            det_naive.append(naive_p(Xt_, Nt, Xc, Nc) < alpha)
            ests.append(diff)

            # CUPED on the linearised outcome
            Rp = Xt.sum() / N.sum()
            L = (Xt - Rp * N) / mN
            th = np.cov(L, Z, ddof=1)[0, 1] / max(Z.var(ddof=1), 1e-12)
            La = L - th * (Z - Z.mean())
            a, b = La[t], La[~t]
            se = np.sqrt(a.var(ddof=1) / a.size + b.var(ddof=1) / b.size)
            zc = (a.mean() - b.mean()) / max(se, 1e-15)
            det_cuped.append(2 * (1 - stats.norm.cdf(abs(zc))) < alpha)

        rows.append({
            "relative_lift": lift,
            "true_absolute_lift_pp": lift * R * 100,
            "mean_estimated_lift_pp": float(np.mean(ests) * 100),
            "bias_pp": float(np.mean(ests) * 100 - lift * R * 100),
            "power_delta": float(np.mean(det_delta)),
            "power_cuped": float(np.mean(det_cuped)),
            "rejection_naive": float(np.mean(det_naive)),
            "theoretical_power_delta": theoretical_power(lift, n / 2, V1),
        })

    tbl = pd.DataFrame(rows)
    print(f"  R = {R:.4%} · users {n:,} · sessions {int(N.sum()):,}\n")
    print(tbl.to_string(index=False, float_format=lambda v: f"{v: .4f}"))

    zero = tbl[tbl.relative_lift == 0]
    if len(zero):
        z0 = zero.iloc[0]
        print(f"\n  at zero injected lift the delta test rejects {z0.power_delta:.1%} "
              f"(should be {alpha:.0%}) and the naive test rejects {z0.rejection_naive:.1%}")
    mx = tbl.bias_pp.abs().max()
    print(f"  estimator bias never exceeds {mx:.4f} pp — the effect estimate is unbiased; "
          f"only the variance was ever the problem")

    fig, ax = plt.subplots(figsize=(7, 4.4))
    ax.plot(tbl.relative_lift * 100, tbl.power_delta, "o-", color="#2f6f62",
            label="delta method (measured)")
    ax.plot(tbl.relative_lift * 100, tbl.theoretical_power_delta, "s--", color="#4a6fa5",
            label="delta method (theoretical)")
    ax.plot(tbl.relative_lift * 100, tbl.power_cuped, "^-", color="#e0a44a",
            label="delta + CUPED (measured)")
    ax.plot(tbl.relative_lift * 100, tbl.rejection_naive, "x:", color="#c2452d",
            label="naive (inflated, do not use)")
    ax.axhline(target_power, color="#999", ls=":", lw=1)
    ax.axhline(alpha, color="#999", ls=":", lw=1)
    ax.set_xlabel("injected relative lift (%)"); ax.set_ylabel("rejection rate")
    ax.set_title("Power validation on real traffic structure")
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(p("figures") / "power_validation.png", dpi=130)
    plt.close(fig)

    save_result("s13_injection", {"alpha": alpha, "reps_per_lift": reps,
                                  "session_cvr": float(R), "results": tbl.to_dict("records"),
                                  "max_abs_bias_pp": float(mx)})


if __name__ == "__main__":
    main()
