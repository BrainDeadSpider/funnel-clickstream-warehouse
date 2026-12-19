"""Stage 01 — land the raw CSVs in DuckDB, untouched.

Design rule: raw is *immutable and unopinionated*. No dedupe, no filtering, no
casting beyond what the file format forces. Every cleaning decision happens in
dbt staging where it is visible, tested and reversible. If cleaning happens at
load time you can never answer "how many rows did you drop and why?".

Works identically for synthetic-events.csv and the real 2019-Oct.csv /
2019-Nov.csv — same glob, same schema, same downstream code.
"""
from __future__ import annotations

import time

from pipeline.config import CFG, ROOT, banner, connect, p, save_result

SYNTHETIC_NAME = "synthetic-events.csv"


def main() -> None:
    banner("STAGE 01 — load raw")
    raw_dir = p("raw_dir")
    mode = CFG["data"]["mode"]

    # The mode decides which files are eligible, so synthetic and real data can
    # never be loaded into the same table. Globbing every *.csv would silently
    # concatenate them the first time you drop the Kaggle files next to a
    # leftover synthetic one, and every downstream number would be a blend of
    # invented and real events with nothing to flag it.
    all_csv = sorted(f for f in raw_dir.glob("*.csv") if not f.name.startswith("_"))
    if mode == "synthetic":
        files = [f for f in all_csv if f.name == SYNTHETIC_NAME]
        ignored = [f for f in all_csv if f.name != SYNTHETIC_NAME]
    else:
        files = [f for f in all_csv if f.name != SYNTHETIC_NAME]
        ignored = [f for f in all_csv if f.name == SYNTHETIC_NAME]

    if not files:
        if mode == "synthetic":
            raise SystemExit(
                f"No {SYNTHETIC_NAME} in {raw_dir}.\n"
                f"Run:  python -m pipeline.s00_make_synthetic"
            )
        raise SystemExit(
            f"data.mode is 'real' but {raw_dir} has no real CSVs.\n"
            f"Put 2019-Oct.csv and 2019-Nov.csv there, then rerun.\n"
            f"Download: https://www.kaggle.com/datasets/mkechinov/"
            f"ecommerce-behavior-data-from-multi-category-store"
        )

    print(f"  mode  : {mode}")
    print("  files : " + ", ".join(f.name for f in files))
    if ignored:
        print("  ignored (wrong mode, left on disk): "
              + ", ".join(f.name for f in ignored))

    con = connect()
    t = time.time()
    # Explicit file list, not a glob — see the mode filter above.
    file_list = "[" + ", ".join("'" + str(f).replace(chr(92), "/") + "'" for f in files) + "]"
    con.execute("DROP TABLE IF EXISTS raw_events")
    # read_csv streams; it never loads the file into memory. This is the whole
    # reason 110M rows is a laptop job and not a cluster job.
    con.execute(f"""
        CREATE TABLE raw_events AS
        SELECT
            -- REES46 stamps ' UTC' onto the timestamp string; strip, don't guess.
            CAST(replace(event_time, ' UTC', '') AS TIMESTAMP) AS event_time,
            event_type::VARCHAR      AS event_type,
            product_id::BIGINT       AS product_id,
            category_id::HUGEINT     AS category_id,
            NULLIF(TRIM(category_code), '')::VARCHAR AS category_code,
            NULLIF(TRIM(brand), '')::VARCHAR         AS brand,
            price::DOUBLE            AS price,
            user_id::BIGINT          AS user_id,
            NULLIF(TRIM(user_session), '')::VARCHAR  AS user_session,
            regexp_extract(filename, '[^/\\\\]+$') AS source_file
        FROM read_csv({file_list}, header=true, filename=true, union_by_name=true,
                      types={{'event_time':'VARCHAR','category_id':'HUGEINT','product_id':'BIGINT','user_id':'BIGINT'}})
    """)
    n = con.execute("SELECT count(*) FROM raw_events").fetchone()[0]
    rng = con.execute("SELECT min(event_time), max(event_time) FROM raw_events").fetchone()
    types = con.execute(
        "SELECT event_type, count(*) c FROM raw_events GROUP BY 1 ORDER BY c DESC").fetchall()

    print(f"  rows loaded : {n:,}   in {time.time()-t:.1f}s")
    print(f"  window      : {rng[0]}  ..  {rng[1]}")
    for et, c in types:
        print(f"    {et:<18} {c:>12,}")

    save_result("s01_raw_load", {
        "mode": CFG["data"]["mode"],
        "files": [f.name for f in files],
        "raw_rows": int(n),
        "min_event_time": str(rng[0]), "max_event_time": str(rng[1]),
        "event_type_counts": {et: int(c) for et, c in types},
    })
    con.close()


if __name__ == "__main__":
    main()
