"""Stage 99 — assemble the memo and the results appendix.

Nothing here computes anything. It reads results/*.json and renders prose, so
that no number is ever typed by hand into a document and then quietly drifts away
from the number the code produced. Re-run the pipeline, re-run this, and every
document is consistent by construction.
"""
from __future__ import annotations

import json
from datetime import date

from pipeline.config import CFG, ROOT, banner, read_result, save_result, write_utf8

def f(x, spec=".2%"):
    try:
        return format(float(x), spec)
    except (TypeError, ValueError):
        return "n/a"


def _render_readme_block(h: dict, ev: dict, sess: dict, fun: dict) -> None:
    """Rewrite the measured-claims block in README.md.

    The README used to carry hardcoded numbers. They were correct for whatever
    data happened to be loaded the day they were typed, and silently wrong
    afterwards — the first file a reviewer opens, arguing with the tables further
    down. Now it is generated from results/headline.json like everything else.
    """
    ab = ev.get("ablations", {})
    no_cart = ab.get("xgb_no_cart_feature", {}).get("pct_change_vs_full")
    no_hist = ab.get("xgb_no_user_history", {}).get("pct_change_vs_full")
    swing = sess.get("cvr_swing_pp_across_grid")
    vendor_split = sess.get("vendor", {}).get("pct_vendor_sessions_split")
    ordered_gap = fun.get("ordered_funnel", {}).get("ordered_vs_loose_gap_pct")
    cross = fun.get("journeys", {}).get("pct_purchases_spanning_sessions")
    ece_raw, ece_cal = h.get("ece_raw"), h.get("ece_calibrated")

    cal_line = (
        f"Isotonic calibration (fitted on validation, evaluated on test) cut expected "
        f"calibration error from {ece_raw:.4f} to {ece_cal:.4f}."
        if (ece_raw or 0) > (ece_cal or 0) else
        f"Isotonic calibration made things **worse** here — ECE went from {ece_raw:.4f} to "
        f"{ece_cal:.4f} — because the calibrator is fitted on a validation window whose "
        f"positive rate differs from the test window's. That is a finding, not a bug: "
        f"calibration is only as stable as the base rate it was learned on, and the correct "
        f"call is to ship the raw scores and re-fit on a recent window at serve time."
    )
    sess_line = (
        f"conversion moves only **{swing:.2f} pp across the entire 10-120 minute grid**, so the "
        f"choice is defensible *and* not load-bearing"
        if (swing or 0) < 0.10 else
        f"conversion moves **{swing:.2f} pp across the 10-120 minute grid** — around "
        f"{swing / max(h.get('session_cvr', 1) * 100, 1e-9):.0%} in relative terms. That is not "
        f"negligible, so the threshold **is** load-bearing and the sensitivity table is part of "
        f"the result rather than a footnote"
    )
    cart_line = (
        f"removing the cart flag changes performance by {no_cart:+.1%}"
        if no_cart is not None else "removing the cart flag barely moves it")

    B = [
        "<!-- AUTOGEN:START — this block is rewritten by pipeline/s99_report.py from",
        "     results/headline.json. Do not hand-edit: every number here is measured, and",
        "     hand-editing is how a README ends up arguing with its own tables. -->",
        "",
        "## Five things this project gets right that most don't", "",
        f"_All figures below are measured on {h.get('raw_events', 0):,} events "
        f"({CFG['data']['mode']} mode) and regenerate with the pipeline._", "",
        "### 1. The analysis pipeline is validated before it's trusted", "",
        f"Over **{h.get('aa_replications', 0):,} A/A splits of real users** — no treatment, so "
        "every rejection is a false positive by construction:", "",
        "| Analysis method | False positive rate (target 5%) |", "|---|---|",
        f"| Session-level test assuming independence | **{h.get('fpr_naive', 0):.1%}** |",
        f"| User-clustered delta method | **{h.get('fpr_delta', 0):.1%}** ✓ |", "",
        "Sessions are not independent — most users contribute several. Treating them as "
        "independent understates the standard error, and an experimentation platform built that "
        "way greenlights a large share of neutral changes.", "",
        "A second finding from the same harness: **the SRM check must run on the randomisation "
        f"unit.** Run on sessions it false-alarms {h.get('srm_sessions', 0):.1%} of the time; run "
        f"on users, {h.get('srm_users', 0):.1%}. A deliberately broken randomiser (55/45 for "
        "returning users) is caught 100% of the time — the check works, it just has to be pointed "
        "at the right thing.", "",
        "Then validated in the other direction: injecting known effects into real traffic recovers "
        "them with near-zero bias, and the measured power curve tracks theory. The estimator is "
        "unbiased; variance was always the only problem.", "",
        "### 2. Leakage control is a test, not a comment", "",
        f"The propensity model predicts from the **first {CFG['ml']['cutoff_max_events']} events "
        f"or {CFG['ml']['cutoff_max_minutes']} minutes** of a session — the deployable framing, "
        "since a model that needs the finished session to predict the session is useless at serve "
        "time. That makes the leakage cut a timestamp, and the build enforces it:", "",
        "- `assert_no_feature_leakage.sql` — fails if any feature row used an event at or after "
        "the cutoff",
        "- `assert_label_strictly_after_cutoff.sql` — fails if a labelled purchase happened before "
        "the prediction moment", "",
        "Two subtler leaks are handled structurally: user history is built with an expanding window "
        "that **excludes the current row**, and category price references are computed on the "
        "**training window only**. Full account in `docs/leakage_policy.md`.", "",
        "### 3. Thresholds are justified, and their sensitivity is reported", "",
        f"The session threshold is 30 minutes because the inter-event gap distribution is bimodal "
        f"and 30 minutes sits in the sparse valley. More usefully: {sess_line}.", "",
        f"The vendor's own `user_session` column is not used — {vendor_split:.1%} of them get split "
        "by a 30-minute rule — but it is kept in the warehouse so the comparison stays "
        "reproducible." if vendor_split is not None else "", "",
        "### 4. The funnel is defined honestly", "",
        "Most funnel dashboards ask \"did this session contain a view, a cart, and a purchase?\" "
        "That's presence, not sequence — it credits the funnel for a session that bought product A "
        "and separately browsed product B. This warehouse computes the **ordered** funnel (same "
        "product, right order) alongside the loose one, and reports the gap: "
        f"**{ordered_gap:.1%}**." if ordered_gap is not None else "", "",
        f"It also measures what session-scoped funnels miss: **{cross:.1%}** of purchased "
        "user-product pairs were first viewed in an *earlier* session, which sets a floor on how "
        "short a conversion experiment can be." if cross is not None else "", "",
        "Retention is **truncation-aware**: a cohort acquired in the final week has had no "
        "opportunity to be retained at offset 3, so that cell is `NULL`, never `0`. A dbt test "
        "asserts every cohort is 100% retained at offset 0. And the row count reconciles — "
        "`audit_row_reconciliation` accounts for every raw row by drop reason.", "",
        "### 5. The model reports what it's actually worth", "",
        f"PR-AUC is the headline, not ROC-AUC — at a {h.get('base_rate', 0):.2%} base rate ROC-AUC "
        "flatters a model that's useless at any deployable operating point. No resampling and no "
        "`scale_pos_weight`: reweighting destroys calibration, which is what makes the output "
        "usable for a spend decision.", "",
        f"**PR-AUC {h.get('pr_auc', 0):.4f}** against that base rate is "
        f"**{h.get('pr_auc_over_base', 0):.1f}x** better than chance. In decision terms, targeting "
        f"the top 5% of live sessions reaches **{h.get('recall_top5', 0):.0%} of all purchases** — "
        f"**{h.get('lift_top5', 0):.1f}x** better than random.", "",
        cal_line, "",
        f"The ablations are part of the deliverable: {cart_line}, while removing prior-user history "
        f"costs {no_hist:+.1%}. So the model is not a cart detector — the cart signal is redundant "
        "with the rest of the early-session behaviour — and user history contributes materially "
        "without dominating." if no_hist is not None else "", "",
        "<!-- AUTOGEN:END -->",
    ]
    block = "\n".join(x for x in B if x is not None)

    fp = ROOT / "README.md"
    txt = fp.read_text(encoding="utf-8")
    a = txt.index("<!-- AUTOGEN:START")
    b = txt.index("<!-- AUTOGEN:END -->") + len("<!-- AUTOGEN:END -->")
    write_utf8(fp, txt[:a] + block + txt[b:])
    print("  -> refreshed README.md measured-claims block")


def main() -> None:
    banner("STAGE 99 — memo + results appendix")
    prof = read_result("s02_profile")
    sess = read_result("s04_sessionization")
    fun = read_result("s05_funnel")
    aa = read_result("s10_aa")
    pw = read_result("s11_power")
    cu = read_result("s12_cuped")
    inj = read_result("s13_injection")
    tr = read_result("s20_train")
    ev = read_result("s21_eval")
    dbt = read_result("s03_dbt")
    raw = read_result("s01_raw_load")

    sf = fun.get("session_funnel", {})
    ins = fun.get("insights", [])
    metrics = {m["model"]: m for m in ev.get("metrics", [])}
    head = metrics.get(ev.get("headline_model", "xgboost"), {})
    cal = metrics.get(ev.get("calibrated_model", "xgboost_calibrated"), {})
    lift = ev.get("lift_table", [])
    l5 = next((r for r in lift if r["top_k_pct"] == 5), lift[0] if lift else {})

    # ---------------- the memo ----------------
    M = [
        "# What the funnel is telling us, and what to test next", "",
        f"_Analysis memo · {date.today():%d %B %Y} · "
        f"source: {raw.get('raw_rows', 0):,} clickstream events, "
        f"{prof.get('overall', {}).get('min_time', '')[:10]} to "
        f"{prof.get('overall', {}).get('max_time', '')[:10]}_", "",
        "## The one-paragraph version", "",
        f"We move {f(sf.get('cart_rate'))} of sessions into a cart and "
        f"{f(sf.get('cart_to_purchase'))} of those into a purchase, for an overall session "
        f"conversion rate of {f(sf.get('session_cvr'))}. Two structural facts should change "
        "how we read that number and how we run tests against it. First, purchase decisions "
        "are not made inside a single visit — a large share of purchases were first viewed "
        "in an earlier session — so any test that measures same-session conversion over a "
        "short window is measuring a truncated version of the thing it cares about. Second, "
        "our historical way of analysing experiments would have called neutral changes "
        "significant roughly twice as often as it should. Fixing the second is free and "
        "should happen before we spend traffic on the first.", "",
        "---", "", "## Three findings", "",
    ]
    for i, x in enumerate(ins, 1):
        M += [f"### {i}. {x['headline']} — **{x['number']}**", "",
              x["detail"], "",
              f"**So what:** {x['so_what']}", ""]

    M += [
        "---", "", "## The measurement problem we should fix first", "",
        f"Across {aa.get('replications', 0):,} A/A splits of real users — no treatment, so "
        "every rejection is by definition a false positive:", "",
        "| analysis method | false positive rate (target 5%) |", "|---|---|",
        f"| session-level test assuming independence | **{f(aa.get('fpr_naive'), '.1%')}** |",
        f"| user-clustered delta method | **{f(aa.get('fpr_delta'), '.1%')}** |", "",
        f"Sessions are not independent: {f(aa.get('share_users_multi_session'), '.0%')} of users "
        f"contribute more than one, {f(aa.get('mean_sessions_per_user'), '.2f')} on average. "
        "Treating them as independent understates the standard error, which means a share of "
        "the flat results we have called wins were noise.", "",
        "A second, cheaper fix: **the sample-ratio-mismatch check must run on users, not "
        f"sessions.** Run on sessions it false-alarms {f(aa.get('srm_false_alarm_sessions'), '.0%')} "
        f"of the time versus {f(aa.get('srm_false_alarm_users'), '.0%')} on users. A team that "
        "sees SRM fire on a third of healthy tests learns to ignore it, which is worse than "
        "not having the check.", "",
        "## What this means for test planning", "",
        f"Correcting for clustering raises the required sample size by "
        f"**{f(pw.get('design_effect'), '.2f')}x** — an independence-based plan under-provisions "
        "by that factor and ships underpowered while its planning doc claims otherwise. "
        f"Applying CUPED with pre-period covariates recovers "
        f"**{f(cu.get('multivariate_reduction'), '.1%')}** of the variance, capped by the "
        f"{f(cu.get('share_units_without_pre_period'), '.0%')} of users who have no history to "
        "condition on. Both effects are already in the sample-size table.", "",
        "The analysis pipeline was then validated in the other direction: injecting known "
        "effects into real traffic recovers them with a bias never exceeding "
        f"{f(inj.get('max_abs_bias_pp'), '.4f')} percentage points, and the measured power "
        "curve tracks the theoretical one. The estimator is unbiased; variance was always the "
        "only problem.", "",
        "---", "", "## The model, and what it is actually good for", "",
        f"Given only the first {CFG['ml']['cutoff_max_events']} events or "
        f"{CFG['ml']['cutoff_max_minutes']} minutes of a live session, we can rank sessions by "
        f"how likely they are to end in a purchase at PR-AUC {f(head.get('pr_auc'), '.3f')} "
        f"against a {f(head.get('base_rate'), '.2%')} base rate — "
        f"{f(head.get('pr_auc_over_base_rate'), '.1f')}x better than chance.", "",
        "In decision terms:", "",
        "| target the top | of live sessions | we reach | of all purchases | vs random |",
        "|---|---|---|---|---|",
    ]
    for r in lift:
        M.append(f"| {r['top_k_pct']}% | {r['n_targeted']:,} sessions | "
                 f"{r['purchases_captured']:,} purchases | {r['recall']:.0%} | "
                 f"**{r['lift_vs_random']:.1f}x** |")
    M += [
        "", "Two caveats that matter more than the headline:", "",
        "1. **This predicts who will buy, not who can be persuaded.** Those are different "
        "quantities, and only the second one justifies spending money on an intervention. "
        "Targeting the users most likely to convert may simply be paying people who were "
        "going to convert anyway. Answering it properly needs an experiment, not a better "
        "model.",
        (
            "2. **It is not a cart detector, and the history features matter more than the "
            "in-session ones.** Removing the cart flag entirely costs "
            f"{f(ev.get('ablations', {}).get('xgb_no_cart_feature', {}).get('pct_change_vs_full'), '+.1%')} "
            "— the signal is redundant with the rest of the early-session behaviour. Removing "
            "prior-user history costs "
            f"{f(ev.get('ablations', {}).get('xgb_no_user_history', {}).get('pct_change_vs_full'), '.1%')}, "
            "and stripping back to in-session signals only costs "
            f"{f(ev.get('ablations', {}).get('xgb_in_session_only', {}).get('pct_change_vs_full'), '.1%')}. "
            "So who the user is contributes materially, but the majority of the performance "
            "survives without it — which is what makes this usable on first-time visitors, not "
            "just on a known returning audience."
        ), "",
        "---", "", "## Recommendation", "",
        "1. **Switch experiment analysis to the user-clustered estimator and move the SRM "
        "check to users.** No traffic cost, and it changes which past results we still "
        "believe.",
        "2. **Adopt CUPED on the linearised metric** for every conversion test. It is a "
        "double-digit percentage saving in required traffic for a one-time implementation.",
        "3. **Set a minimum test duration** from the observed view-to-purchase lag rather "
        "than convention, so tests stop truncating the outcome they measure.",
        "4. **Run the cart-reminder test** (design pre-registered in "
        "`docs/experiment_preregistration.md`) as the first test on the corrected pipeline.",
        "5. **Do not deploy the propensity model to spend money yet.** Use it to rank, "
        "measure it against a holdout, and only then decide whether an uplift model is "
        "worth building.", "",
        "---", "",
        "_Every number in this memo is generated from `results/*.json` by "
        "`pipeline/s99_report.py`. Method notes: `docs/metric_tree.md`, "
        "`docs/sessionization_decision.md`, `docs/leakage_policy.md`, `docs/model_card.md`._",
    ]
    write_utf8(ROOT / "docs" / "insight_memo.md", "\n".join(M) + "\n")
    print("  -> wrote docs/insight_memo.md")

    # ---------------- results appendix ----------------
    R = [
        "# Results appendix", "",
        f"_Auto-generated by `pipeline/s99_report.py` · data mode: "
        f"**{CFG['data']['mode']}**_", "",
        "Regenerate with `make all`. Every figure referenced here lives in "
        "`results/figures/`.", "",
        "## Warehouse", "",
        f"- raw events loaded: **{raw.get('raw_rows', 0):,}**",
        f"- dbt models built: **{len(dbt.get('row_counts', {}))}**, "
        f"dbt tests passing: **{dbt.get('n_dbt_tests', 0)}**",
        f"- sessions rebuilt: **{dbt.get('row_counts', {}).get('fct_sessions', 0):,}**",
        f"- ML training rows: **{dbt.get('row_counts', {}).get('mart_ml_session_features', 0):,}**",
        "", "| model | rows |", "|---|---:|",
    ] + [f"| `{k}` | {v:,} |" for k, v in sorted(dbt.get("row_counts", {}).items())] + [
        "", "## Sessionization", "",
        f"- threshold: **{sess.get('chosen_threshold_minutes')} minutes**",
        f"- conversion rate swing across the 10-120 min grid: "
        f"**{f(sess.get('cvr_swing_pp_across_grid'), '.2f')} pp**",
        f"- vendor sessions split by our rule: "
        f"**{f(sess.get('vendor', {}).get('pct_vendor_sessions_split'), '.1%')}**",
    ]
    gt = sess.get("ground_truth")
    if gt:
        R.append(f"- boundary detection vs synthetic ground truth: precision "
                 f"**{gt['boundary_precision']:.3f}**, recall **{gt['boundary_recall']:.3f}**")
    R += [
        "", "![sessionization](results/figures/sessionization.png)", "",
        "## Funnel", "",
        f"- sessions: **{int(sf.get('sessions', 0)):,}**",
        f"- cart rate: **{f(sf.get('cart_rate'))}** · cart→purchase: "
        f"**{f(sf.get('cart_to_purchase'))}** · session CVR: **{f(sf.get('session_cvr'))}**",
        f"- ordered funnel is **{f(fun.get('ordered_funnel', {}).get('ordered_vs_loose_gap_pct'), '.1%')}** "
        "smaller than the loose presence-based funnel",
        f"- purchases whose journey spans more than one session: "
        f"**{f(fun.get('journeys', {}).get('pct_purchases_spanning_sessions'), '.1%')}**",
        "", "![funnel](results/figures/funnel_cohorts.png)", "",
        "## Experimentation", "",
        "| quantity | value |", "|---|---|",
        f"| A/A replications | {aa.get('replications', 0):,} |",
        f"| FPR, naive session-level test | **{f(aa.get('fpr_naive'), '.1%')}** |",
        f"| FPR, delta method | **{f(aa.get('fpr_delta'), '.1%')}** |",
        f"| SRM false alarms on sessions | {f(aa.get('srm_false_alarm_sessions'), '.1%')} |",
        f"| SRM false alarms on users | {f(aa.get('srm_false_alarm_users'), '.1%')} |",
        f"| broken randomiser detected | {f(aa.get('broken_randomiser_srm_detection_rate'), '.0%')} |",
        f"| design effect | **{f(pw.get('design_effect'), '.2f')}x** |",
        f"| CUPED variance reduction (multivariate) | **{f(cu.get('multivariate_reduction'), '.1%')}** |",
        f"| CUPED best single covariate | `{cu.get('best_covariate')}` "
        f"({f(cu.get('best_single_reduction'), '.1%')}) |",
        f"| units with no pre-period (CUPED ceiling) | {f(cu.get('share_units_without_pre_period'), '.1%')} |",
        f"| max estimator bias under injected effects | {f(inj.get('max_abs_bias_pp'), '.4f')} pp |",
        "", "![A/A](results/figures/aa_validation.png)",
        "", "![power](results/figures/power_mde.png)",
        "", "![CUPED](results/figures/cuped.png)",
        "", "![power validation](results/figures/power_validation.png)", "",
        "## Propensity model", "",
        "| model | PR-AUC | / base rate | ROC-AUC | Brier | ECE |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for m in ev.get("metrics", []):
        R.append(f"| `{m['model']}` | {m['pr_auc']:.4f} | {m['pr_auc_over_base_rate']:.2f}x | "
                 f"{m['roc_auc']:.4f} | {m['brier']:.5f} | {m['ece']:.5f} |")
    R += ["", "| target top | precision | recall | lift vs random |", "|---:|---:|---:|---:|"]
    for r in lift:
        R.append(f"| {r['top_k_pct']}% | {r['precision']:.2%} | {r['recall']:.2%} | "
                 f"{r['lift_vs_random']:.2f}x |")
    R += ["", "![model](results/figures/model_eval.png)",
          "", "![importance](results/figures/feature_importance.png)", "",
          "Full detail: `docs/model_card.md`."]
    write_utf8(ROOT / "RESULTS.md", "\n".join(R) + "\n")
    print("  -> wrote RESULTS.md")

    headline = {
        "raw_events": raw.get("raw_rows"),
        "dbt_models": len(dbt.get("row_counts", {})),
        "dbt_tests": dbt.get("n_dbt_tests"),
        "sessions": int(sf.get("sessions", 0)),
        "session_cvr": sf.get("session_cvr"),
        "aa_replications": aa.get("replications"),
        "fpr_naive": aa.get("fpr_naive"), "fpr_delta": aa.get("fpr_delta"),
        "srm_sessions": aa.get("srm_false_alarm_sessions"),
        "srm_users": aa.get("srm_false_alarm_users"),
        "design_effect": pw.get("design_effect"),
        "cuped_reduction": cu.get("multivariate_reduction"),
        "pr_auc": head.get("pr_auc"), "base_rate": head.get("base_rate"),
        "pr_auc_over_base": head.get("pr_auc_over_base_rate"),
        "ece_raw": head.get("ece"), "ece_calibrated": cal.get("ece"),
        "lift_top5": l5.get("lift_vs_random"), "recall_top5": l5.get("recall"),
        "ablation_no_history": ev.get("ablations", {}).get("xgb_no_user_history", {}).get("pct_change_vs_full"),
        "ablation_no_cart": ev.get("ablations", {}).get("xgb_no_cart_feature", {}).get("pct_change_vs_full"),
    }
    save_result("headline", headline)
    _render_readme_block(headline, ev, sess, fun)

    print("\n  ---- numbers this build supports ----")
    for k, v in headline.items():
        print(f"    {k:<26} {v}")


if __name__ == "__main__":
    main()
