"""Stage 20 — train the early-session purchase-propensity model.

Design decisions that are all interview questions in disguise:

* SPLIT IS TEMPORAL, NEVER RANDOM. Train / valid / test are consecutive date
  ranges. A random split lets the model see next week's behaviour of the same
  users and reports a number you can never reproduce in production. The test
  window deliberately CONTAINS Black Friday, so the reported number includes a
  real distribution shift rather than being quietly measured on a calm week.

* NO RESAMPLING, NO scale_pos_weight. The imbalance is real and the deployment
  needs probabilities, not a balanced fantasy. Reweighting inflates predicted
  probabilities and destroys calibration, which is the one property that makes
  the model usable for a targeting decision. Imbalance is handled by (a) ranking
  metrics that respect the base rate — PR-AUC — and (b) explicit calibration on
  a held-out slice.

* CALIBRATION IS FITTED ON VALID, EVALUATED ON TEST. Fitting the calibrator on
  the same data used to judge it is a subtle leak that makes every reliability
  diagram look perfect.

* ABLATIONS ARE PART OF THE DELIVERABLE. `f_has_cart` is expected to dominate.
  If the model is 95% "did they add to cart", that is worth knowing and saying,
  so the ablation runs by default rather than being an optional extra.

Baselines exist so the "what was your baseline?" question has three answers
before it is asked: the base rate, a one-rule heuristic, and a linear model.
"""
from __future__ import annotations

import json
import time

import numpy as np
import pandas as pd

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.isotonic import IsotonicRegression
from xgboost import XGBClassifier

LABEL = "label_purchase_after_cutoff"
DROP = ["session_key", "user_id", "session_start", "cutoff_at",
        "max_feature_event_time", "first_purchase_at", LABEL,
        "n_purchases_after_cutoff", "n_purchases_before_cutoff",
        "gmv_after_cutoff", "split"]


def load() -> pd.DataFrame:
    con = connect(read_only=True)
    df = con.execute("select * from mart_ml_session_features").fetchdf()
    con.close()
    for c in df.columns:
        if df[c].dtype == "bool":
            df[c] = df[c].astype("int8")
        elif str(df[c].dtype) in ("uint64", "int128", "object") and c not in ("session_key", "split", "f_first_category_l1"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def make_preprocessor(X: pd.DataFrame) -> ColumnTransformer:
    cat = list(X.select_dtypes(include=["object", "string", "category"]).columns)
    num = [c for c in X.columns if c not in cat]
    return ColumnTransformer([
        ("num", Pipeline([("imp", SimpleImputer(strategy="median")),
                          ("sc", StandardScaler())]), num),
        ("cat", Pipeline([("imp", SimpleImputer(strategy="constant", fill_value="__missing__")),
                          ("oh", OneHotEncoder(handle_unknown="ignore", min_frequency=50,
                                               sparse_output=False))]), cat),
    ])


def main() -> None:
    banner("STAGE 20 — train purchase-propensity models")
    df = load()
    feats = [c for c in df.columns if c not in DROP]
    cat_cols = list(df[feats].select_dtypes(include=["object", "string", "category"]).columns)

    tr = df[df.split == "train"]
    va = df[df.split == "valid"]
    te = df[df.split == "test"]
    y = {k: v[LABEL].to_numpy(int) for k, v in (("train", tr), ("valid", va), ("test", te))}

    print(f"  features: {len(feats)} ({len(cat_cols)} categorical)")
    for k, v in (("train", tr), ("valid", va), ("test", te)):
        print(f"    {k:<6} n={len(v):>9,}  positives={y[k].sum():>8,}  "
              f"base rate={y[k].mean():.3%}  "
              f"[{v.session_start.min()} .. {v.session_start.max()}]")
    if min(y['train'].sum(), y['valid'].sum(), y['test'].sum()) < 30:
        print("  WARNING: very few positives in a split — numbers will be noisy.")

    Xtr, Xva, Xte = tr[feats], va[feats], te[feats]
    preds: dict[str, dict[str, np.ndarray]] = {}
    meta: dict[str, dict] = {}

    # ---------- baseline 0: the base rate ----------
    base = y["train"].mean()
    preds["base_rate"] = {"valid": np.full(len(va), base), "test": np.full(len(te), base)}
    meta["base_rate"] = {"kind": "constant prior", "train_seconds": 0.0}

    # ---------- baseline 1: one rule ----------
    # "predict purchase iff the session added something to the cart before the cutoff"
    # Scored as a probability so it lands on the same PR curve as the models: the
    # empirical conversion rate of each side of the rule, measured on TRAIN only.
    r1 = tr.groupby("f_has_cart")[LABEL].mean()
    hi, lo = float(r1.get(1, base)), float(r1.get(0, base))
    preds["rule_has_cart"] = {
        "valid": np.where(Xva.f_has_cart == 1, hi, lo),
        "test": np.where(Xte.f_has_cart == 1, hi, lo)}
    meta["rule_has_cart"] = {"kind": "single-rule heuristic",
                             "p_if_cart": hi, "p_if_no_cart": lo, "train_seconds": 0.0}
    print(f"\n  heuristic: P(buy | cart before cutoff) = {hi:.3%}  vs  "
          f"P(buy | no cart) = {lo:.3%}   ({hi/max(lo,1e-9):.1f}x)")

    # ---------- model 1: logistic regression ----------
    t0 = time.time()
    lr = Pipeline([("prep", make_preprocessor(Xtr)),
                   ("clf", LogisticRegression(max_iter=2000, C=1.0))])
    lr.fit(Xtr, y["train"])
    preds["logistic"] = {"valid": lr.predict_proba(Xva)[:, 1],
                         "test": lr.predict_proba(Xte)[:, 1]}
    meta["logistic"] = {"kind": "L2 logistic regression", "train_seconds": time.time() - t0}
    print(f"  logistic regression trained in {meta['logistic']['train_seconds']:.1f}s")

    # ---------- model 2: XGBoost ----------
    def fit_xgb(cols, tag):
        t = time.time()
        Xt = tr[cols].copy(); Xv = va[cols].copy(); Xs = te[cols].copy()
        for c in cols:
            if c in cat_cols:
                cats = pd.CategoricalDtype(sorted(set(Xt[c].dropna())))
                Xt[c] = Xt[c].astype(cats); Xv[c] = Xv[c].astype(cats); Xs[c] = Xs[c].astype(cats)
        m = XGBClassifier(
            n_estimators=600, learning_rate=0.05, max_depth=6,
            subsample=0.8, colsample_bytree=0.8, min_child_weight=5,
            reg_lambda=1.0, eval_metric="aucpr", early_stopping_rounds=50,
            enable_categorical=True, tree_method="hist", n_jobs=-1, random_state=7)
        m.fit(Xt, y["train"], eval_set=[(Xv, y["valid"])], verbose=False)
        return m, {"valid": m.predict_proba(Xv)[:, 1], "test": m.predict_proba(Xs)[:, 1]}, \
            {"kind": "XGBoost", "best_iteration": int(m.best_iteration),
             "train_seconds": time.time() - t, "n_features": len(cols)}

    xgb, pr, mt = fit_xgb(feats, "xgboost")
    preds["xgboost"], meta["xgboost"] = pr, mt
    print(f"  xgboost trained in {mt['train_seconds']:.1f}s "
          f"(best iteration {mt['best_iteration']})")

    # ---------- calibration: fit on VALID, apply to TEST ----------
    for name in ("logistic", "xgboost"):
        iso = IsotonicRegression(out_of_bounds="clip")
        iso.fit(preds[name]["valid"], y["valid"])
        preds[name + "_calibrated"] = {
            "valid": iso.predict(preds[name]["valid"]),
            "test": iso.predict(preds[name]["test"])}
        meta[name + "_calibrated"] = {"kind": f"{name} + isotonic (fitted on valid)",
                                      "train_seconds": 0.0}

    # ---------- ablations ----------
    ab = {
        "xgb_no_cart_feature": [c for c in feats if c != "f_has_cart"],
        "xgb_no_user_history": [c for c in feats if not c.startswith("f_prior")
                                and c != "f_is_first_session"],
        "xgb_in_session_only": [c for c in feats if not c.startswith("f_prior")
                                and c not in ("f_is_first_session",
                                              "f_seconds_since_prev_session")],
    }
    for tag, cols in ab.items():
        _, pr_, mt_ = fit_xgb(cols, tag)
        preds[tag], meta[tag] = pr_, mt_
        print(f"  ablation {tag}: {len(cols)} features")

    # ---------- persist ----------
    out = p("results")
    frames = []
    for name, d in preds.items():
        for split, arr in d.items():
            idx = va if split == "valid" else te
            frames.append(pd.DataFrame({
                "model": name, "split": split,
                "session_key": idx.session_key.to_numpy(),
                "session_start": idx.session_start.to_numpy(),
                "y": idx[LABEL].to_numpy(int),
                "p": arr,
                "is_bf": idx.f_is_blackfriday_window.to_numpy(int),
            }))
    allp = pd.concat(frames, ignore_index=True)
    allp.to_parquet(out / "predictions.parquet", index=False)
    print(f"\n  -> wrote {(out / 'predictions.parquet').relative_to(ROOT)} "
          f"({len(allp):,} rows, {allp.model.nunique()} models)")

    gain = xgb.get_booster().get_score(importance_type="gain")
    importance = (pd.Series(gain).sort_values(ascending=False)
                  .head(25).rename("gain").reset_index()
                  .rename(columns={"index": "feature"}))

    save_result("s20_train", {
        "n_features": len(feats), "categorical": cat_cols,
        "splits": {k: {"n": int(len(v)), "positives": int(y[k].sum()),
                       "base_rate": float(y[k].mean()),
                       "start": str(v.session_start.min()), "end": str(v.session_start.max())}
                   for k, v in (("train", tr), ("valid", va), ("test", te))},
        "heuristic": {"p_if_cart": hi, "p_if_no_cart": lo},
        "models": meta,
        "top_importance": importance.to_dict("records"),
    })


if __name__ == "__main__":
    main()
