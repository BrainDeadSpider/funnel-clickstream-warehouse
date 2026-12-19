.PHONY: help setup synthetic all warehouse experiments model docs dbt-test dbt-docs clean status doctor

help:
	@echo "Windows users: use make.bat (same targets) or python -m pipeline.run_all"
	@echo "make setup       install dependencies"
	@echo "make synthetic   generate REES46-shaped test data (runs without Kaggle)"
	@echo "make all         run the entire pipeline end to end"
	@echo "make warehouse   load + dbt build + profile + funnel + BI export"
	@echo "make experiments A/A, power, CUPED, effect injection"
	@echo "make model       train + evaluate the propensity model"
	@echo "make docs        regenerate memo and RESULTS.md from results/*.json"
	@echo "make dbt-test    run dbt tests only"
	@echo "make dbt-docs    build and serve the dbt DAG docs"

setup:
	pip install -r requirements.txt

synthetic:
	python -m pipeline.s00_make_synthetic

all:
	python -m pipeline.run_all

warehouse:
	python -m pipeline.s01_load_raw
	python -m pipeline.s02_profile
	python -m pipeline.s03_dbt_build
	python -m pipeline.s04_sessionization
	python -m pipeline.s05_funnel_cohorts
	python -m pipeline.s06_export_bi

experiments:
	python -m pipeline.s10_aa_test
	python -m pipeline.s11_power_mde
	python -m pipeline.s12_cuped
	python -m pipeline.s13_effect_injection

model:
	python -m pipeline.s20_train_propensity
	python -m pipeline.s21_evaluate

docs:
	python -m pipeline.s99_report

dbt-test:
	python -c "from pipeline.s03_dbt_build import run_dbt; raise SystemExit(run_dbt('test'))"

dbt-docs:
	python -c "from pipeline.s03_dbt_build import run_dbt; run_dbt('docs', ['generate'])"
	cd dbt/funnel_dbt && dbt docs serve

status:
	python -m pipeline.tools status

doctor:
	python -m pipeline.tools doctor

# Python, not rm: identical behaviour on Windows, macOS and Linux.
clean:
	python -m pipeline.tools clean
