"""Stage 03 — build and test the warehouse with dbt.

`dbt build` runs models and their tests interleaved, so a model whose test fails
blocks everything downstream of it instead of quietly poisoning the marts. That
is the reason to use `build` rather than `run` then `test`.

Every var is injected from config.yml. Nothing about the transformation logic is
configured in two places.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from pipeline.config import CFG, ROOT, banner, p, save_result

DBT_DIR = ROOT / "dbt" / "funnel_dbt"


def dbt_env_vars() -> dict:
    """config.yml -> environment variables that dbt_project.yml reads.

    Environment rather than `--vars '{...}'` on the command line: Windows
    re-parses quote characters in the command string, so inline JSON arrives at
    dbt with its quotes stripped. Environment variables cross the process
    boundary untouched on every platform.
    """
    c = CFG
    return {
        "FUNNEL_WINDOW_START": str(c["data"]["window_start"]),
        "FUNNEL_WINDOW_END": str(c["data"]["window_end"]),
        "FUNNEL_INACTIVITY_SECONDS": str(int(c["sessionization"]["inactivity_minutes"]) * 60),
        "FUNNEL_ML_CUTOFF_EVENTS": str(c["ml"]["cutoff_max_events"]),
        "FUNNEL_ML_CUTOFF_MINUTES": str(c["ml"]["cutoff_max_minutes"]),
        "FUNNEL_ML_MIN_EVENTS": str(c["ml"]["min_events_before_cutoff"]),
        "FUNNEL_ML_TRAIN_END": str(c["ml"]["train_end"]),
        "FUNNEL_ML_VALID_END": str(c["ml"]["valid_end"]),
        "FUNNEL_BF_START": str(c["experiment"]["blackfriday_start"]),
        "FUNNEL_BF_END": str(c["experiment"]["blackfriday_end"]),
        "FUNNEL_PRE_START": str(c["experiment"]["pre_period_start"]),
        "FUNNEL_PRE_END": str(c["experiment"]["pre_period_end"]),
        "FUNNEL_EXP_START": str(c["experiment"]["exp_period_start"]),
        "FUNNEL_EXP_END": str(c["experiment"]["exp_period_end"]),
        # engine tuning — see the duckdb: block in config.yml
        "FUNNEL_MEM": str(c.get("duckdb", {}).get("memory_limit", "8GB")),
        "FUNNEL_THREADS": str(c.get("duckdb", {}).get("threads", 4)),
        "FUNNEL_BUCKETS": str(c.get("duckdb", {}).get("sessionize_buckets", 1)),
        "FUNNEL_TMP": str((ROOT / "data" / "duckdb_tmp").resolve()).replace(chr(92), "/"),
    }


def run_dbt(command: str = "build", extra: list[str] | None = None) -> int:
    env = dict(os.environ)
    env.update(dbt_env_vars())
    # Forward slashes even on Windows. A backslash path inside profiles.yml is a
    # YAML escape sequence (C:\Users -> invalid \U escape) and dbt cannot parse
    # the profile at all. DuckDB accepts forward slashes on every platform.
    env["FUNNEL_DB"] = str(p("db").resolve()).replace(chr(92), "/")
    # An explicit FUNNEL_MEM in the shell wins over config.yml, so you can retry
    # a failed build with less memory without editing a file.
    if os.environ.get("FUNNEL_MEM"):
        env["FUNNEL_MEM"] = os.environ["FUNNEL_MEM"]
    env["DBT_PROFILES_DIR"] = str(DBT_DIR)
    cmd = ["dbt", command, "--project-dir", str(DBT_DIR)] + (extra or [])
    print("  $", " ".join(cmd), "  [config injected via environment]")
    return subprocess.call(cmd, env=env, cwd=str(ROOT))


def main(select: str | None = None) -> None:
    """select: a dbt node selector, e.g. 'agg_daily_metrics' or 'stg_events+'.

    Table materialisations rebuild unconditionally, so a full `dbt build` on the
    real dataset re-does hours of work even when one model changed. Passing a
    selector rebuilds just that model and the tests attached to it.
    """
    banner("STAGE 03 — dbt build (models + tests)")
    ev = dbt_env_vars()
    print(f"  engine: memory_limit={os.environ.get('FUNNEL_MEM', ev['FUNNEL_MEM'])} · "
          f"threads={ev['FUNNEL_THREADS']} · sessionize_buckets={ev['FUNNEL_BUCKETS']}")
    (ROOT / "data" / "duckdb_tmp").mkdir(parents=True, exist_ok=True)
    extra = ["--select", select] if select else []
    if select:
        print(f"  selector: {select}  (rebuilding only this, not the whole DAG)")
    rc = run_dbt("build", extra)
    if rc != 0:
        print("\n  dbt build FAILED. The marts are not trustworthy; stop here and fix.")
        sys.exit(rc)

    # capture the test roster so the README can state how many tests guard the build
    import duckdb
    con = duckdb.connect(str(p("db")), read_only=True)
    tables = [r[0] for r in con.execute(
        "select table_name from information_schema.tables order by 1").fetchall()]
    counts = {}
    for t in tables:
        if t.startswith(("fct_", "dim_", "agg_", "mart_", "audit_", "int_")):
            counts[t] = con.execute(f'select count(*) from "{t}"').fetchone()[0]
    con.close()

    n_tests = 0
    manifest = DBT_DIR / "target" / "manifest.json"
    if manifest.exists():
        with open(manifest, encoding="utf-8") as fh:
            m = json.load(fh)
        n_tests = sum(1 for k in m.get("nodes", {}) if k.startswith("test."))

    print(f"\n  models built: {len(counts)}   dbt tests passed: {n_tests}")
    for t, c in sorted(counts.items()):
        print(f"    {t:<34} {c:>12,}")
    save_result("s03_dbt", {"row_counts": counts, "n_dbt_tests": n_tests})


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--select", default=None,
                    help="dbt selector, e.g. agg_daily_metrics or stg_events+")
    main(ap.parse_args().select)
