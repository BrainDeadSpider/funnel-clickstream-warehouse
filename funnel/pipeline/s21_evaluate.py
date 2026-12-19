"""Stage 21 — evaluate the propensity models honestly.

Metric choices, each of which is the answer to a question:

* PR-AUC IS THE HEADLINE, not ROC-AUC. At a ~3% base rate the negative class
  dominates so completely that ROC-AUC looks flattering while the model is still
  useless at the only operating point anyone would deploy. PR-AUC is anchored to
  the base rate, so it degrades honestly. Both are reported, together with the
  base rate, so the reader can see why they diverge.

* LIFT OVER THE BASE RATE IS THE BUSINESS NUMBER. "PR-AUC 0.31" means nothing to
  a PM. "Targeting the top 5% of live sessions reaches 34% of all purchases,
  6.8x better than random" is the same fact in a form that supports a decision.

* CALIBRATION IS REPORTED BECAUSE THE USE CASE NEEDS PROBABILITIES. If the
  output drives a spend decision (send a coupon when P(buy) is low but
  recoverable), a model that ranks well but says 0.6 when it means 0.2 will burn
  the budget. Brier and ECE before and after isotonic calibration.

* THE TEST WINDOW CONTAINS BLACK FRIDAY, so every headline is also reported with
  that week excluded. The gap between the two is the retraining-cadence argument.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from pipeline.config import CFG, ROOT, banner, p, read_result, save_result, write_utf8

from sklearn.metrics import (average_precision_score, roc_auc_score,
                             brier_score_loss, precision_recall_curve)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HEADLINE = "xgboost"
CAL = "xgboost_calibrated"


def ece(y, p, bins=10) -> float:
    """Expected calibration error, equal-count bins (equal-width bins are
    meaningless when 97% of predictions sit in the first bucket)."""
    idx = np.argsort(p)
    y, p = y[idx], p[idx]
    out, n = 0.0, len(y)
    for chunk_y, chunk_p in zip(np.array_split(y, bins), np.array_split(p, bins)):
        if len(chunk_y):
            out += len(chunk_y) / n * abs(chunk_y.mean() - chunk_p.mean())
    return float(out)


def lift_table(y, p, ks) -> list[dict]:
    order = np.argsort(-p)
    y = y[order]
    n, tot = len(y), y.sum()
    rows = []
    for k in ks:
        m = max(int(round(n * k / 100)), 1)
        hit = y[:m].sum()
        rows.append({
            "top_k_pct": k, "n_targeted": m, "purchases_captured": int(hit),
            "precision": float(hit / m),
            "recall": float(hit / max(tot, 1)),
            "lift_vs_random": float((hit / m) / max(tot / n, 1e-12)),
        })
    return rows


def evaluate(y, p) -> dict:
    base = float(y.mean())
    return {
        "n": int(len(y)), "positives": int(y.sum()), "base_rate": base,
        "pr_auc": float(average_precision_score(y, p)),
        "pr_auc_over_base_rate": float(average_precision_score(y, p) / max(base, 1e-12)),
        "roc_auc": float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else float("nan"),
        "brier": float(brier_score_loss(y, np.clip(p, 0, 1))),
        "ece": ece(y, p),
        "mean_predicted": float(p.mean()),
    }


def main() -> None:
    banner("STAGE 21 — evaluation")
    ks = list(CFG["ml"]["target_top_k_pct"])
    preds = pd.read_parquet(p("results") / "predictions.parquet")
    te = preds[preds.split == "test"]

    rows = []
    for m, g in te.groupby("model"):
        r = evaluate(g.y.to_numpy(int), g.p.to_numpy(float))
        r["model"] = m
        nb = g[g.is_bf == 0]
        r["pr_auc_ex_blackfriday"] = float(
            average_precision_score(nb.y, nb.p)) if nb.y.sum() > 0 else np.nan
        r["base_rate_ex_blackfriday"] = float(nb.y.mean())
        rows.append(r)
    tbl = pd.DataFrame(rows).set_index("model")
    order = ["base_rate", "rule_has_cart", "logistic", "logistic_calibrated",
             "xgboost", "xgboost_calibrated", "xgb_no_cart_feature",
             "xgb_no_user_history", "xgb_in_session_only"]
    tbl = tbl.reindex([o for o in order if o in tbl.index])

    show = ["base_rate", "pr_auc", "pr_auc_over_base_rate", "roc_auc",
            "brier", "ece", "pr_auc_ex_blackfriday"]
    print("  TEST SET\n")
    print(tbl[show].to_string(float_format=lambda v: f"{v: .4f}"))

    head = tbl.loc[HEADLINE]
    rule = tbl.loc["rule_has_cart"]
    logi = tbl.loc["logistic"]
    print(f"\n  headline: PR-AUC {head.pr_auc:.4f} at a {head.base_rate:.3%} base rate "
          f"= {head.pr_auc_over_base_rate:.1f}x the base rate")
    print(f"  the one-rule heuristic already gets {rule.pr_auc:.4f}; "
          f"logistic {logi.pr_auc:.4f}; XGBoost adds "
          f"{(head.pr_auc/max(logi.pr_auc,1e-9)-1):+.1%} over logistic")

    # ---------- lift ----------
    g = te[te.model == CAL]
    lift = lift_table(g.y.to_numpy(int), g.p.to_numpy(float), ks)
    lt = pd.DataFrame(lift)
    print("\n  DECISION TABLE (calibrated model, test set)")
    print(lt.to_string(index=False, float_format=lambda v: f"{v: .4f}"))

    # ---------- calibration before/after ----------
    raw = te[te.model == HEADLINE]
    cal = te[te.model == CAL]
    print(f"\n  calibration  raw: Brier {tbl.loc[HEADLINE].brier:.5f} ECE {tbl.loc[HEADLINE].ece:.5f}"
          f"  ->  isotonic: Brier {tbl.loc[CAL].brier:.5f} ECE {tbl.loc[CAL].ece:.5f}")

    # ---------- ablation reading ----------
    ab = {}
    for tag, label in (("xgb_no_cart_feature", "drop f_has_cart"),
                       ("xgb_no_user_history", "drop prior-user history"),
                       ("xgb_in_session_only", "in-session signals only")):
        if tag in tbl.index:
            d = float(tbl.loc[tag].pr_auc / head.pr_auc - 1)
            ab[tag] = {"label": label, "pr_auc": float(tbl.loc[tag].pr_auc),
                       "pct_change_vs_full": d}
            print(f"  ablation · {label:<28} PR-AUC {tbl.loc[tag].pr_auc:.4f} ({d:+.1%})")

    bf_gap = float(head.pr_auc_ex_blackfriday - head.pr_auc)
    print(f"\n  Black Friday: PR-AUC {head.pr_auc:.4f} on the full test window vs "
          f"{head.pr_auc_ex_blackfriday:.4f} excluding it ({bf_gap:+.4f})")

    # ---------- figures ----------
    fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
    for m, c in (("rule_has_cart", "#999999"), ("logistic", "#4a6fa5"),
                 ("xgboost", "#2f6f62"), ("xgb_no_cart_feature", "#e0a44a")):
        if m not in te.model.values:
            continue
        gg = te[te.model == m]
        pr, rc, _ = precision_recall_curve(gg.y, gg.p)
        ax[0].plot(rc, pr, color=c, label=f"{m} ({average_precision_score(gg.y, gg.p):.3f})")
    ax[0].axhline(head.base_rate, color="k", ls=":", lw=1,
                  label=f"base rate ({head.base_rate:.2%})")
    ax[0].set_xlabel("recall"); ax[0].set_ylabel("precision")
    ax[0].set_title("Precision-recall (test)"); ax[0].legend(frameon=False, fontsize=7)

    for gg, lbl, c in ((raw, "raw XGBoost", "#c2452d"), (cal, "isotonic", "#2f6f62")):
        q = pd.qcut(gg.p.rank(method="first"), 10, labels=False)
        d = gg.assign(b=q).groupby("b").agg(pred=("p", "mean"), act=("y", "mean"))
        ax[1].plot(d.pred, d.act, "o-", color=c, label=lbl)
    lim = max(cal.p.max(), raw.p.max())
    ax[1].plot([0, lim], [0, lim], "k:", lw=1, label="perfect")
    ax[1].set_xlabel("mean predicted"); ax[1].set_ylabel("observed rate")
    ax[1].set_title("Calibration (decile bins)"); ax[1].legend(frameon=False, fontsize=8)

    ax[2].bar([f"{r['top_k_pct']}%" for r in lift], [r["lift_vs_random"] for r in lift],
              color="#2f6f62")
    for i, r in enumerate(lift):
        ax[2].text(i, r["lift_vs_random"], f"\n{r['recall']:.0%} of\npurchases",
                   ha="center", va="top", fontsize=7, color="white")
    ax[2].axhline(1, color="k", ls=":", lw=1)
    ax[2].set_xlabel("share of live sessions targeted")
    ax[2].set_ylabel("lift vs random targeting")
    ax[2].set_title("What the model is worth")
    fig.tight_layout()
    fig.savefig(p("figures") / "model_eval.png", dpi=130)
    plt.close(fig)

    # importance figure
    tr = read_result("s20_train")
    if tr.get("top_importance"):
        imp = pd.DataFrame(tr["top_importance"]).head(15).iloc[::-1]
        fig, axi = plt.subplots(figsize=(7, 5))
        axi.barh(imp.feature, imp.gain, color="#4a6fa5")
        axi.set_xlabel("XGBoost gain"); axi.set_title("Top features")
        fig.tight_layout(); fig.savefig(p("figures") / "feature_importance.png", dpi=130)
        plt.close(fig)

    save_result("s21_eval", {
        "headline_model": HEADLINE, "calibrated_model": CAL,
        "metrics": tbl.reset_index().to_dict("records"),
        "lift_table": lift,
        "ablations": ab,
        "blackfriday_pr_auc_gap": bf_gap,
    })

    # ---------- model card ----------
    _sp = tr.get("splits", {})
    splits_note = " -> ".join(
        f"{k} {_sp[k]['base_rate']:.2%}" for k in ("train", "valid", "test") if k in _sp)
    L = [
        "# Model card — early-session purchase propensity", "",
        "_Generated by `pipeline/s21_evaluate.py`. Every number below is from the "
        "held-out temporal test window._", "",
        "## What it predicts", "",
        f"Given only the first **{CFG['ml']['cutoff_max_events']} events or "
        f"{CFG['ml']['cutoff_max_minutes']} minutes** of a live session (whichever comes "
        "first), the probability that the session ends in a purchase **after** that "
        "cutoff.", "",
        "Sessions that had already purchased before the cutoff are excluded — there is "
        "nothing left to predict. Sessions with fewer than "
        f"{CFG['ml']['min_events_before_cutoff']} pre-cutoff events are excluded — there is "
        "no signal, only the prior.", "",
        "## Data and splits", "",
        "| split | n | positives | base rate | window |", "|---|---:|---:|---:|---|",
    ]
    for k, v in tr.get("splits", {}).items():
        L.append(f"| {k} | {v['n']:,} | {v['positives']:,} | {v['base_rate']:.3%} | "
                 f"{v['start'][:10]} → {v['end'][:10]} |")
    L += [
        "", "Split is **temporal, not random**. The test window deliberately contains the "
        "Black Friday period, so the headline number includes a genuine distribution "
        "shift.", "",
        "## Results (test)", "",
        "| model | PR-AUC | PR-AUC / base rate | ROC-AUC | Brier | ECE |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for m, r in tbl.iterrows():
        L.append(f"| `{m}` | {r.pr_auc:.4f} | {r.pr_auc_over_base_rate:.2f}x | "
                 f"{r.roc_auc:.4f} | {r.brier:.5f} | {r.ece:.5f} |")
    L += [
        "", "![evaluation](../results/figures/model_eval.png)", "",
        "## The decision table", "",
        "| target top | sessions | purchases captured | precision | recall | lift vs random |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for r in lift:
        L.append(f"| {r['top_k_pct']}% | {r['n_targeted']:,} | {r['purchases_captured']:,} | "
                 f"{r['precision']:.2%} | {r['recall']:.2%} | {r['lift_vs_random']:.2f}x |")
    L += [
        "", "## Ablations", "",
        "| variant | PR-AUC | vs full model |", "|---|---:|---:|",
        f"| full model | {head.pr_auc:.4f} | — |",
    ]
    for tag, d in ab.items():
        L.append(f"| {d['label']} | {d['pr_auc']:.4f} | {d['pct_change_vs_full']:+.1%} |")
    L += [
        "", "### Reading the ablations", "",
        "The `f_has_cart` ablation is the one worth rehearsing. The obvious criticism of "
        "any purchase-propensity model is *\"you built a cart detector\"* — and the "
        "measured answer here is that removing the cart flag entirely changes PR-AUC by "
        f"{ab.get('xgb_no_cart_feature', {}).get('pct_change_vs_full', 0):+.1%}, because "
        "the signal is redundant with the rest of the in-session behaviour. What the "
        "model actually depends on is prior user history: removing it costs "
        f"{ab.get('xgb_no_user_history', {}).get('pct_change_vs_full', 0):+.1%}. That is "
        "also the uncomfortable finding, because it means most of the performance comes "
        "from *who the user is* rather than *what they are doing right now* — useful for "
        "targeting, much weaker as a basis for real-time intervention.", "",
        "### Calibration: did it actually help?", "",
        (
            "Isotonic regression is a step function: it maps ranges of scores onto identical "
            "calibrated values, which creates ties and costs a little ranking resolution. That "
            "trade is worth making only if calibration error actually falls. Measured here:"
        ), "",
        f"| | ECE | Brier |", "|---|---:|---:|",
        f"| raw | {tbl.loc[HEADLINE].ece:.4f} | {tbl.loc[HEADLINE].brier:.5f} |",
        f"| isotonic | {tbl.loc[CAL].ece:.4f} | {tbl.loc[CAL].brier:.5f} |", "",
        (
            "Calibration improved as intended, so the calibrated model is the one to use "
            "wherever the output drives a threshold rather than a ranking."
            if tbl.loc[CAL].ece < tbl.loc[HEADLINE].ece else
            "**Calibration made things worse, and that is the finding.** ECE rose from "
            f"{tbl.loc[HEADLINE].ece:.4f} to {tbl.loc[CAL].ece:.4f}. The cause is visible in the "
            "split table above: the calibrator is fitted on the validation window and applied to "
            "the test window, and the positive rate is not stable between them "
            f"({splits_note}). Isotonic regression learns the mapping "
            "from score to probability *at the base rate it was fitted on*; move the base rate and "
            "that mapping is systematically wrong. The raw model was already well calibrated "
            "(ECE " f"{tbl.loc[HEADLINE].ece:.4f}" "), so the correct decision here is to ship the "
            "**uncalibrated** scores and re-fit the calibrator on a recent window at serve time. "
            "Calibration is only as stable as the base rate it was learned on — which is exactly "
            "why the calibrator is evaluated on held-out data instead of being assumed to work."
        ), "",
        "## Known limitations", "",
        "- Offline evaluation only. A ranking metric is not a business outcome; the "
        "online test this implies is designed in `docs/experiment_preregistration.md` "
        "and powered in `results/s11_power.json`.",
        "- The model is trained on observational data in which nobody was treated. "
        "It predicts who *will* buy, not who *would buy if nudged* — those are different "
        "quantities and only the second one justifies spending money on a coupon. "
        "Uplift modelling is the correct next step and is deliberately not claimed here.",
        (
            f"- PR-AUC falls by {abs(bf_gap):.4f} when the Black Friday week is included in the "
            "test window: a model trained on ordinary weeks degrades during a sale event, which "
            "is the retraining-cadence argument."
            if bf_gap > 0 else
            f"- Including the Black Friday week *raises* PR-AUC by {abs(bf_gap):.4f} "
            f"({head.pr_auc:.4f} with it, {head.pr_auc_ex_blackfriday:.4f} without). The intuitive "
            "story — sale traffic is anomalous, so the model should do worse — is not what the "
            "data says. The likely reason is that the sale lifts the positive rate, and ranking "
            "metrics on a richer positive class are easier to score well on. It is a caution "
            "against reading a single aggregate metric as 'the model got better': the population "
            "changed underneath it."
        ),
        "- No fairness or demographic analysis: the dataset contains no demographic "
        "attributes at all.",
    ]
    out = ROOT / "docs" / "model_card.md"
    write_utf8(out, "\n".join(L) + "\n")
    print(f"\n  -> wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
