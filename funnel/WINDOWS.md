# WINDOWS QUICKSTART (cmd)

Every command below is copy-pasteable into `cmd`. No `make`, no `rm`, no `mv`,
no WSL. If a command in another doc uses `make X`, the equivalent here is
`python -m pipeline.X` — or just run `make.bat X`, which ships in the repo root.

**Unix → Windows cheat sheet** for the commands in the other docs:

| Other docs say | On Windows, use |
|---|---|
| `make all` | `python -m pipeline.run_all` |
| `make synthetic` | `python -m pipeline.s00_make_synthetic` |
| `make warehouse` | `python -m pipeline.s01_load_raw` then `s02_profile`, `s03_dbt_build`, … |
| `make clean` | `python -m pipeline.tools clean` |
| `rm data/raw/synthetic-events.csv` | `python -m pipeline.tools clean-all` |
| `mv file.csv data\raw\` | `move file.csv data\raw\` |
| `export FUNNEL_MEM=6GB` | `set FUNNEL_MEM=6GB` |
| `source .venv2/bin/activate` | `.venv2\Scripts\activate` |

---

## Part 1 — Get it running on synthetic data (10 minutes, no download)

### Step 1 — open cmd inside the repo folder

Open the `funnel` folder in File Explorer → click the address bar → type `cmd` →
Enter.

Confirm you are in the right place:

```
dir
```

**You must see:** `pipeline`, `dbt`, `config.yml`, `requirements.txt`,
`README.md`, `make.bat`. If you don't, you are one folder up or down. Fix that
before anything else.

### Step 2 — activate your environment

You already made `.venv2`, so:

```
.venv2\Scripts\activate
```

**You'll know it worked** when your prompt starts with `(.venv2)`. Every command
from here needs that prefix showing. If you close the window, re-run this line.

> If `.venv2` is not inside the `funnel` folder, give the full path, e.g.
> `C:\Users\Hardik\.venv2\Scripts\activate`

### Step 3 — install dependencies

```
pip install -r requirements.txt
```

Two to four minutes. `xgboost` and `dbt-core` are the slow ones.

### Step 4 — ✅ checkpoint: check the environment

```
python -m pipeline.tools doctor
```

**Expected:** every line `[OK ]`, ending with `ready to run`.

This catches the things that would otherwise waste an hour: wrong Python
version, a missing package, `dbt` not on PATH, not enough disk space. If any line
says `[BAD]`, fix it before continuing. `[!! ]` is a warning you can proceed
past.

> If it says `virtualenv NOT active`, your `.venv2` isn't activated — go back to
> step 2.

### Step 5 — ✅ checkpoint: full pipeline on synthetic data

```
python -m pipeline.s00_make_synthetic
python -m pipeline.run_all
```

> `run_all` skips regenerating synthetic data if it already exists (the seed is
> fixed, so it would be identical). Force a rebuild with `--regen`.

**Expected:** roughly a minute of output ending in `PIPELINE COMPLETE` and a
timing table. Along the way you should see `Done. PASS=65 ... ERROR=0` from dbt.

This is the most important checkpoint. It proves the warehouse, all 50 tests, the
experiment harness and the model all work **before** 15 GB of real data is
involved. If something breaks later, you'll know it's the data, not the code.

If it fails here, stop and send me the error.

### Step 6 — look at what it produced

```
type RESULTS.md
```

Or just open `RESULTS.md`, `docs\insight_memo.md` and `docs\model_card.md` in
Notepad or VS Code. Same shape as your real run — different numbers.

**These numbers are invented. They do not go on your CV.**

---

## Part 2 — The real data

### Step 7 — download it

<https://www.kaggle.com/datasets/mkechinov/ecommerce-behavior-data-from-multi-category-store>

Sign in to Kaggle (free), hit **Download**. It's ~5 GB zipped, ~15 GB unzipped.
Start this early; it takes a while.

Or with the CLI (needs an API token from Kaggle → Account → Create New API Token,
saved to `C:\Users\<you>\.kaggle\kaggle.json`):

```
pip install kaggle
kaggle datasets download -d mkechinov/ecommerce-behavior-data-from-multi-category-store
```

### Step 8 — put the CSVs in the right folder

Unzip, then move `2019-Oct.csv` and `2019-Nov.csv` into `funnel\data\raw\`.
Drag-and-drop in Explorer is fine, or:

```
move C:\Users\Hardik\Downloads\2019-Oct.csv data\raw\
move C:\Users\Hardik\Downloads\2019-Nov.csv data\raw\
```

Verify:

```
dir data\raw
```

You should see both files, each a few GB.

> **Start with just `2019-Oct.csv`** if you want a faster first pass. October
> alone is ~42M events and everything works. Add November afterwards.

### Step 9 — switch to real mode

```
python -m pipeline.tools use-real
python -m pipeline.tools status
```

`use-real` refuses to switch if the CSVs aren't actually there, so you can't end
up in real mode with no real data. `status` then prints exactly which files will
load.

**You do not need to delete the synthetic file.** The loader filters by mode, so
`synthetic-events.csv` is ignored in real mode and reported as ignored. (If you
want it gone anyway: `python -m pipeline.tools clean-all`.)

### Step 10 — set the memory ceiling and run

```
set FUNNEL_MEM=6GB
python -m pipeline.run_all
```

Raise `FUNNEL_MEM` if you have the RAM — `8GB` or `12GB` on a 16 GB machine.
DuckDB spills to disk beyond the ceiling rather than crashing, so a lower value
is slower but safe. The `set` only lasts for this cmd window.

**Expect this to take a while** — the load and dbt build are the long parts.
Leave it running.

### Step 11 — read the real output

```
RESULTS.md
docs\insight_memo.md
docs\model_card.md
docs\data_profile.md
```

**Expect some dbt tests to fail on real data.** That is a finding, not a
problem — real data has quirks synthetic doesn't. Send me the failure and we'll
decide whether to fix the model or relax the test with a comment explaining why.

Also expect: a lower base rate (~1% not ~3%), a higher design effect, and a
messier gap distribution. Those are the real numbers. **Memorise these, never the
synthetic ones.**

---

## Part 3 — Dashboard (optional, needs Docker Desktop)

```
cd dashboards
docker compose up -d
cd ..
set BI_POSTGRES_URL=postgresql+psycopg2://funnel:funnel@localhost:5433/funnel
pip install sqlalchemy psycopg2-binary
python -m pipeline.s06_export_bi
```

Then open <http://localhost:3000> and follow `dashboards\metabase_setup.md`.

No Docker? Every table is already in `dashboards\exports\*.csv`. Metabase,
Tableau Public and Google Sheets all import those directly and the numbers are
identical.

---

## Troubleshooting

| What you see | Fix |
|---|---|
| `'make' is not recognized` | Use `python -m pipeline.run_all`, or `make.bat all` |
| `'rm'` / `'mv' is not recognized` | `python -m pipeline.tools clean` / `move` |
| `'python' is not recognized` | Python isn't on PATH. Reinstall from python.org with **"Add Python to PATH"** ticked |
| `'dbt' is not recognized` | `.venv2` isn't activated, or `pip install dbt-core dbt-duckdb` |
| Prompt has no `(.venv2)` | Re-run `.venv2\Scripts\activate` |
| `ModuleNotFoundError: pipeline` | You're not in the `funnel` folder. `dir` should show `pipeline` |
| Weird symbols like `Ã¢â€ â€™` | Already fixed (UTF-8 is forced). If it persists, run `chcp 65001` first |
| `UnicodeEncodeError: 'charmap' codec` | Fixed — all file writes are explicitly UTF-8. If you see it, you're on an older copy; re-extract |
| `Could not find profile named 'funnel'` | Run via `python -m pipeline.s03_dbt_build`, not bare `dbt` — the runner sets the profile directory |
| dbt error mentioning `\U` or an escape sequence | You're on an old copy. This build writes the DB path with forward slashes; re-extract the repo |
| `Out of Memory Error: could not allocate...` | See **Memory tuning** below |
| A dbt test FAILs on real data | Expected, and a finding. Diagnose with `python -m pipeline.diagnose_rates`, fix, then rebuild only that model — see above |
| Build very slow on the real data | Normal. The first real build is tens of minutes; `stg_events` and `int_events_sessionized` are the long ones |
| Out of disk mid-run | Need ~25 GB free: 15 GB CSVs + the DuckDB file + temp spill |
| Run died halfway | Resume instead of restarting: `python -m pipeline.run_all --from s10` |
| Want one stage only | `python -m pipeline.run_all --only s20` |

---

## A model or test failed — do I rebuild everything?

**No.** Table models rebuild unconditionally, so a plain `run_all` on the real
data re-does hours of work. Rebuild only what changed:

```
python -m pipeline.s03_dbt_build --select agg_daily_metrics
```

Selector syntax: `model_name` for one model, `model_name+` for it and everything
downstream, `+model_name` for it and everything upstream.

Then run the analysis stages against the warehouse already on disk:

```
python -m pipeline.run_all --from s04 --skip-dbt
```

`--skip-dbt` is the important flag: it leaves the warehouse alone entirely.

## Memory tuning (real data only)

The 110M-row build is the only part of this project that can exhaust a laptop.
Three knobs, in `config.yml` under `duckdb:`:

```yaml
duckdb:
  memory_limit: '8GB'      # 16GB machine -> 8GB. 32GB -> 16GB.
  threads: 4               # each thread holds its own sort buffers
  sessionize_buckets: 4    # splits the biggest sort into N passes over users
```

DuckDB **spills to disk** once it hits the ceiling, so a lower limit is slower
but safe. A limit that is too *high* is what kills the process: it lets DuckDB
allocate past what the OS can actually give it.

If a model still dies, change one thing at a time, in this order:

1. `sessionize_buckets: 8` — bounds the peak working set of the biggest sort.
   Cheapest fix, barely affects runtime.
2. `threads: 2` — halves concurrent sort buffers. Slower, very effective.
3. `memory_limit: '6GB'` — more spilling, more disk I/O, still correct.

To retry without editing the file, the shell wins:

```
set FUNNEL_MEM=6GB
python -m pipeline.run_all --from s03
```

Close Chrome first. DuckDB's default is a share of *free* RAM, so a browser
holding 4GB directly shrinks what the build can use.

## The commands you'll actually use

```
.venv2\Scripts\activate                    activate (every new cmd window)
python -m pipeline.tools doctor            check environment
python -m pipeline.tools status            what mode, what data, what loads
python -m pipeline.run_all                 everything
python -m pipeline.run_all --from s10      resume from a stage
python -m pipeline.run_all --only s21      one stage
python -m pipeline.tools clean             wipe database + results, keep code
set FUNNEL_MEM=6GB                         override the memory ceiling for one run
```
