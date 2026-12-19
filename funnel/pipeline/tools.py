"""Housekeeping commands. Pure Python, so they behave identically on Windows,
macOS and Linux.

    python -m pipeline.tools status         what mode am I in, what data is present
    python -m pipeline.tools use-synthetic  switch config to synthetic mode
    python -m pipeline.tools use-real       switch config to real mode (checks files)
    python -m pipeline.tools clean          delete the database and all generated results
    python -m pipeline.tools clean-all      the above, plus the synthetic CSV
    python -m pipeline.tools doctor         check the environment before a long run

Written because `rm`, `mv` and `make` do not exist in Windows cmd, and because
telling someone to hand-delete a file is a worse fix than removing the need to.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config.yml"
RAW = ROOT / "data" / "raw"
SYNTHETIC = "synthetic-events.csv"


def _read_mode() -> str:
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        st = line.strip()
        if st.startswith("mode:"):
            return st.split(":", 1)[1].split("#")[0].strip()
    return "unknown"


def _set_mode(mode: str) -> None:
    lines = CONFIG.read_text(encoding="utf-8").splitlines(keepends=True)
    out, done = [], False
    for line in lines:
        if not done and line.strip().startswith("mode:"):
            indent = line[: len(line) - len(line.lstrip())]
            out.append(f"{indent}mode: {mode}\n")
            done = True
        else:
            out.append(line)
    CONFIG.write_text("".join(out), encoding="utf-8")
    if not done:
        sys.exit("Could not find a 'mode:' line in config.yml — edit it by hand.")


def _real_files() -> list[Path]:
    return sorted(f for f in RAW.glob("*.csv")
                  if f.name != SYNTHETIC and not f.name.startswith("_"))


def _synthetic_file() -> Path | None:
    f = RAW / SYNTHETIC
    return f if f.exists() else None


def _mb(path: Path) -> str:
    try:
        return f"{path.stat().st_size / 1e6:,.0f} MB"
    except OSError:
        return "?"


def cmd_status(_args) -> None:
    mode = _read_mode()
    print(f"\n  config.yml data.mode : {mode}")
    print(f"  raw data folder      : {RAW}")

    syn, real = _synthetic_file(), _real_files()
    print("\n  files present:")
    if syn:
        print(f"    [synthetic] {syn.name:<28} {_mb(syn)}")
    for f in real:
        print(f"    [real]      {f.name:<28} {_mb(f)}")
    if not syn and not real:
        print("    (none)")

    db = ROOT / "data" / "funnel.duckdb"
    print(f"\n  database             : "
          f"{'present, ' + _mb(db) if db.exists() else 'not built yet'}")

    n_results = len(list((ROOT / "results").glob("*.json")))
    print(f"  result files         : {n_results}")

    print("\n  what will load on the next run:")
    if mode == "synthetic":
        print(f"    {SYNTHETIC}" if syn else
              "    NOTHING — run: python -m pipeline.s00_make_synthetic")
        if real:
            print(f"    (ignoring {len(real)} real file(s) — you are in synthetic mode)")
            print("\n  You have real data. To use it:")
            print("    python -m pipeline.tools use-real")
    elif mode == "real":
        if real:
            for f in real:
                print(f"    {f.name}")
            if syn:
                print(f"    (ignoring {SYNTHETIC} — you are in real mode)")
        else:
            print("    NOTHING — put 2019-Oct.csv / 2019-Nov.csv in data/raw")
    print()


def cmd_use_synthetic(_args) -> None:
    _set_mode("synthetic")
    print("  data.mode -> synthetic")
    if not _synthetic_file():
        print("  next: python -m pipeline.s00_make_synthetic")
    else:
        print("  next: python -m pipeline.run_all")


def cmd_use_real(_args) -> None:
    real = _real_files()
    if not real:
        print(f"\n  No real CSVs found in {RAW}\n")
        print("  Expected 2019-Oct.csv and/or 2019-Nov.csv.")
        print("  Download: https://www.kaggle.com/datasets/mkechinov/"
              "ecommerce-behavior-data-from-multi-category-store")
        print("\n  Mode NOT changed.\n")
        sys.exit(1)
    _set_mode("real")
    print(f"  data.mode -> real")
    print("  will load: " + ", ".join(f.name for f in real))
    if _synthetic_file():
        print(f"  {SYNTHETIC} stays on disk but is ignored in real mode "
              f"(remove it with: python -m pipeline.tools clean-all)")
    print("\n  next: python -m pipeline.run_all")


def _rm(path: Path) -> bool:
    try:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()
        else:
            return False
        print(f"    removed {path.relative_to(ROOT)}")
        return True
    except OSError as e:
        print(f"    could not remove {path.name}: {e}")
        return False


def cmd_clean(args) -> None:
    print("\n  cleaning generated artefacts (source code is never touched)")
    targets = [
        ROOT / "data" / "funnel.duckdb",
        ROOT / "data" / "funnel.duckdb.wal",
        ROOT / "data" / "duckdb_tmp",
        ROOT / "dbt" / "funnel_dbt" / "target",
        ROOT / "dbt" / "funnel_dbt" / "logs",
        ROOT / "logs",
        ROOT / "results" / "predictions.parquet",
    ]
    targets += list((ROOT / "results").glob("*.json"))
    targets += list((ROOT / "results" / "figures").glob("*.png"))
    if getattr(args, "all", False):
        targets += [RAW / SYNTHETIC, RAW / "_synthetic_truth.parquet"]

    n = sum(_rm(t) for t in targets)
    print(f"  {n} item(s) removed\n")


def cmd_doctor(_args) -> None:
    """Check everything that could waste an hour of a long run."""
    print("\n  environment check\n")
    ok = True

    v = sys.version_info
    good = v >= (3, 10)
    ok &= good
    print(f"  [{'OK ' if good else 'BAD'}] Python {v.major}.{v.minor}.{v.micro}"
          f"{'' if good else '  -> need 3.10+'}")

    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    print(f"  [{'OK ' if in_venv else '!! '}] virtualenv "
          f"{'active: ' + Path(sys.prefix).name if in_venv else 'NOT active'}")

    for mod in ("duckdb", "pandas", "numpy", "scipy", "sklearn",
                "xgboost", "yaml", "matplotlib", "pyarrow"):
        try:
            __import__(mod)
            print(f"  [OK ] {mod}")
        except ImportError:
            ok = False
            print(f"  [BAD] {mod} missing -> pip install -r requirements.txt")

    try:
        import subprocess
        r = subprocess.run(["dbt", "--version"], capture_output=True, text=True,
                           timeout=90)
        found = "installed" in r.stdout or r.returncode == 0
        print(f"  [{'OK ' if found else 'BAD'}] dbt CLI"
              f"{'' if found else ' not on PATH -> pip install dbt-core dbt-duckdb'}")
        ok &= found
    except Exception:
        ok = False
        print("  [BAD] dbt CLI not found -> pip install dbt-core dbt-duckdb")

    free = shutil.disk_usage(ROOT).free / 1e9
    enough = free > 25
    print(f"  [{'OK ' if enough else '!! '}] disk free {free:,.0f} GB"
          f"{'' if enough else '  -> the real dataset needs ~15GB plus working space'}")

    print(f"\n  data.mode = {_read_mode()}")
    print(f"  FUNNEL_MEM = {os.environ.get('FUNNEL_MEM', 'not set (defaults to 6GB)')}")
    print(f"\n  {'ready to run' if ok else 'FIX THE [BAD] LINES FIRST'}\n")
    sys.exit(0 if ok else 1)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m pipeline.tools")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="show mode, data files and what will load").set_defaults(f=cmd_status)
    sub.add_parser("use-synthetic", help="switch to synthetic mode").set_defaults(f=cmd_use_synthetic)
    sub.add_parser("use-real", help="switch to real mode").set_defaults(f=cmd_use_real)
    c = sub.add_parser("clean", help="delete database + generated results")
    c.set_defaults(f=cmd_clean, all=False)
    ca = sub.add_parser("clean-all", help="clean, plus the synthetic CSV")
    ca.set_defaults(f=cmd_clean, all=True)
    sub.add_parser("doctor", help="check the environment before a long run").set_defaults(f=cmd_doctor)
    args = ap.parse_args()
    args.f(args)


if __name__ == "__main__":
    main()
