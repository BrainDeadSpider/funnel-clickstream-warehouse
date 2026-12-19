"""Config + DB helpers. Every stage imports from here; nothing else reads config.yml."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import yaml

# Windows consoles default to cp1252 and turn the arrows, bullets and check marks
# in our progress output into mojibake (or crash on UnicodeEncodeError mid-run).
# The files on disk were always UTF-8; only the terminal rendering was broken.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: str | Path | None = None) -> dict:
    path = Path(path) if path else ROOT / "config.yml"
    with open(path, encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    cfg["_root"] = str(ROOT)
    return cfg


CFG = load_config()


def p(key: str) -> Path:
    """Resolve a path from config.paths against the repo root."""
    return ROOT / CFG["paths"][key]


def connect(read_only: bool = False, memory_limit: str | None = None, threads: int | None = None):
    """DuckDB connection with sane limits.

    memory_limit matters: on the real 110M-row files DuckDB will happily spill to
    disk, but only if you tell it how much RAM it may use. Left unset it can OOM
    a laptop mid-join. This is the 'why DuckDB and not Spark' answer in one line:
    single-node columnar with out-of-core spill is the right size here.
    """
    import duckdb

    # Same ceiling the dbt build uses; shell FUNNEL_MEM overrides config.yml.
    memory_limit = (memory_limit
                    or os.environ.get("FUNNEL_MEM")
                    or CFG.get("duckdb", {}).get("memory_limit", "8GB"))
    threads = threads or CFG.get("duckdb", {}).get("threads")
    db_path = p("db")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path), read_only=read_only)
    con.execute(f"SET memory_limit='{memory_limit}'")
    con.execute(f"SET preserve_insertion_order=false")
    if threads:
        con.execute(f"SET threads={threads}")
    # DuckDB refuses to move temp_directory once a spill has happened, and its
    # default (<database>.tmp) is already correct. Best-effort only.
    try:
        con.execute(f"SET temp_directory='{str(ROOT / 'data' / 'duckdb_tmp').replace(chr(92), '/')}'")
    except Exception:
        pass
    return con


def save_result(name: str, payload: dict) -> Path:
    """Every stage writes its numbers to results/*.json. The README and the memo
    are generated from these files — no number is ever typed by hand twice."""
    out = p("results")
    out.mkdir(parents=True, exist_ok=True)
    fp = out / f"{name}.json"
    with open(fp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, default=str)
    print(f"  -> wrote {fp.relative_to(ROOT)}")
    return fp


def read_result(name: str) -> dict:
    fp = p("results") / f"{name}.json"
    if not fp.exists():
        return {}
    with open(fp, encoding="utf-8") as fh:
        return json.load(fh)


def write_utf8(path, text: str):
    """Write text as UTF-8, always.

    Path.write_text() and open() default to the *locale* encoding, which is
    cp1252 on Windows. Our generated docs contain arrows, bullets and em dashes,
    so the default silently works on Linux and crashes with UnicodeEncodeError on
    Windows. Every file this project writes goes through here.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def banner(title: str) -> None:
    print("\n" + "=" * 74)
    print(f"  {title}")
    print("=" * 74)
