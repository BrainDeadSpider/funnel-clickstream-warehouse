"""Stage 11 — power and MDE from the variance this traffic actually has.

Textbook sample-size formulas assume independent Bernoulli observations. This
traffic is clustered: one user contributes many sessions, and their sessions are
correlated. Plugging the site conversion rate into `p(1-p)/n` therefore returns a
sample size that is too small, and the experiment ships underpowered while
appearing adequately powered on the planning doc.

Here the per-unit variance component is taken from the delta-method decomposition
measured on real users, so the MDE curve reflects the real design effect. Both
numbers are reported side by side, because the gap between them IS the finding.

    Var(R) = V1 / n_users      (V1 measured, not assumed)
    MDE    = (z_{1-a/2} + z_{power}) * sqrt(2 * V1 / n_per_arm)
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main() -> None:
    cfg = CFG["experiment"]
    alpha, power = float(cfg["alpha"]), float(cfg["power"])
    banner("STAGE 11 — power / MDE on measured variance")

    con = connect(read_only=True)
    df = con.execute("""
        select user_id, exp_sessions, exp_converting_sessions
        from mart_experiment_units where exp_sessions > 0
    """).fetchdf()
    daily = con.execute("""
        select metric_date, active_users, sessions from agg_daily_metrics order by 1
    """).fetchdf()
    con.close()

    X = df.exp_converting_sessions.to_numpy(float)
    N = df.exp_sessions.to_numpy(float)
    n = X.size
    R = X.sum() / N.sum()
    mN = N.mean()

    # per-user variance component: Var(R) = V1 / n
    V1 = (X.var(ddof=1) - 2 * R * np.cov(X, N, ddof=1)[0, 1] + R * R * N.var(ddof=1)) / (mN ** 2)
    # the naive equivalent: pretend sessions are independent Bernoulli
    # under independence each user contributes mN Bernoulli draws, so Var(R) = R(1-R)/(n*mN)
    V1_naive = R * (1 - R) / mN
    design_effect = V1 / V1_naive

    z_a = stats.norm.ppf(1 - alpha / 2)
    z_b = stats.norm.ppf(power)
    k = z_a + z_b

    print(f"  session CVR R = {R:.4%} · sessions/user = {mN:.2f} · users = {n:,}")
    print(f"  measured per-user variance component V1 = {V1:.3e}")
    print(f"  independence-assuming V1_naive        = {V1_naive:.3e}")
    print(f"  DESIGN EFFECT = {design_effect:.2f}x  -> a naive plan needs "
          f"{design_effect:.2f}x MORE users than it thinks")

    def mde_abs(n_arm, v=V1):
        return k * np.sqrt(2 * v / n_arm)

    def n_for_lift(rel_lift, v=V1):
        return 2 * v * (k / (rel_lift * R)) ** 2

    users_per_day = float(daily.active_users.median())
    rows = []
    for lift in (0.01, 0.02, 0.03, 0.05, 0.10, 0.20):
        n_cl = n_for_lift(lift, V1)
        n_nv = n_for_lift(lift, V1_naive)
        rows.append({
            "relative_lift": lift,
            "absolute_lift_pp": lift * R * 100,
            "users_per_arm_clustered": n_cl,
            "users_per_arm_naive": n_nv,
            "underestimate_factor": n_cl / n_nv,
            "days_at_current_traffic": 2 * n_cl / max(users_per_day, 1),
        })
    tbl = pd.DataFrame(rows)
    print(f"\n  median daily active users = {users_per_day:,.0f}")
    print(tbl.to_string(index=False, float_format=lambda v: f"{v:,.3f}"))

    # MDE achievable within fixed durations
    dur = []
    for days in (3, 7, 14, 21, 28):
        n_arm = users_per_day * days / 2
        dur.append({"days": days, "users_per_arm": n_arm,
                    "mde_abs_pp": mde_abs(n_arm) * 100,
                    "mde_relative": mde_abs(n_arm) / R})
    durt = pd.DataFrame(dur)
    print("\n  what a fixed-duration test can detect")
    print(durt.to_string(index=False, float_format=lambda v: f"{v:,.4f}"))

    # figure
    ns = np.logspace(2.5, 6, 120)
    fig, ax = plt.subplots(1, 2, figsize=(11, 4))
    ax[0].loglog(ns, mde_abs(ns, V1) / R * 100, color="#2f6f62",
                 label="clustered (measured)")
    ax[0].loglog(ns, mde_abs(ns, V1_naive) / R * 100, color="#c2452d", ls="--",
                 label="assuming independence")
    for lift in (0.02, 0.05):
        ax[0].axhline(lift * 100, color="#999", lw=.7, ls=":")
    ax[0].set_xlabel("users per arm"); ax[0].set_ylabel("detectable relative lift (%)")
    ax[0].set_title(f"MDE curve · design effect {design_effect:.2f}x")
    ax[0].legend(frameon=False, fontsize=8)

    ax[1].bar([f"{r['relative_lift']:.0%}" for r in rows],
              [r["days_at_current_traffic"] for r in rows], color="#4a6fa5")
    ax[1].set_xlabel("relative lift to detect"); ax[1].set_ylabel("days at current traffic")
    ax[1].set_title("Runtime required (80% power)")
    ax[1].set_yscale("log")
    fig.tight_layout()
    fig.savefig(p("figures") / "power_mde.png", dpi=130)
    plt.close(fig)

    save_result("s11_power", {
        "alpha": alpha, "power": power, "session_cvr": float(R),
        "sessions_per_user": float(mN), "n_users_observed": int(n),
        "V1_clustered": float(V1), "V1_naive": float(V1_naive),
        "design_effect": float(design_effect),
        "median_daily_active_users": users_per_day,
        "sample_size_table": tbl.to_dict("records"),
        "fixed_duration_mde": durt.to_dict("records"),
    })


if __name__ == "__main__":
    main()
