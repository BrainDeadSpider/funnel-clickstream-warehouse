"""Run the whole pipeline in order. `python -m pipeline.run_all [--from s10]`."""
from __future__ import annotations

import argparse
import importlib
import time

from pipeline.config import CFG, ROOT, banner

STAGES = [
    ("s00_make_synthetic", "synthetic data (skipped in real mode)"),
    ("s01_load_raw", "load raw CSVs into DuckDB"),
    ("s02_profile", "profile the raw data"),
    ("s03_dbt_build", "dbt build: models + tests"),
    ("s04_sessionization", "sessionization threshold + validation"),
    ("s05_funnel_cohorts", "funnel, cohorts, insights"),
    ("s06_export_bi", "publish the BI layer"),
    ("s10_aa_test", "A/A validation"),
    ("s11_power_mde", "power / MDE"),
    ("s12_cuped", "CUPED variance reduction"),
    ("s13_effect_injection", "power validation by effect injection"),
    ("s20_train_propensity", "train propensity models"),
    ("s21_evaluate", "evaluate + model card"),
    ("s99_report", "memo + results appendix"),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", default=None, help="stage id to start from")
    ap.add_argument("--only", default=None, help="run a single stage")
    ap.add_argument("--regen", action="store_true",
                    help="rebuild synthetic data even if it exists")
    ap.add_argument("--skip-dbt", action="store_true",
                    help="skip stage 03 — use when the warehouse is already built "
                         "and you only want the analysis stages to re-run")
    args = ap.parse_args()

    stages = STAGES
    if CFG["data"]["mode"] != "synthetic":
        stages = [s for s in stages if s[0] != "s00_make_synthetic"]
    elif (ROOT / CFG["paths"]["raw_dir"] / "synthetic-events.csv").exists() and not args.regen:
        # Already generated. Regenerating costs a minute and produces identical
        # data (the seed is fixed), so skip it unless asked.
        stages = [s for s in stages if s[0] != "s00_make_synthetic"]
        print("  (synthetic data already present — skipping s00; "
              "use --regen to rebuild it)")
    if args.only:
        stages = [s for s in stages if s[0].startswith(args.only)]
    elif args.start:
        i = next((i for i, s in enumerate(stages) if s[0].startswith(args.start)), 0)
        stages = stages[i:]

    if args.skip_dbt:
        stages = [s for s in stages if s[0] != "s03_dbt_build"]
        print("  (skipping dbt build — using the warehouse already on disk)")

    t0 = time.time()
    timings = []
    for mod, desc in stages:
        t = time.time()
        importlib.import_module(f"pipeline.{mod}").main()
        timings.append((mod, time.time() - t))

    banner("PIPELINE COMPLETE")
    for mod, dt in timings:
        print(f"  {mod:<26} {dt:8.1f}s")
    print(f"  {'TOTAL':<26} {time.time() - t0:8.1f}s")
    print("\n  read:  RESULTS.md · docs/insight_memo.md · docs/model_card.md")


if __name__ == "__main__":
    main()
