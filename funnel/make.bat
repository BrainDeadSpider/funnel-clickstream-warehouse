@echo off
REM Windows shim: `make` is not shipped with Windows, so this file makes the
REM targets in the README work unchanged in cmd. Every target is just a thin
REM wrapper around `python -m pipeline.*`, which is what actually runs.
REM
REM You can always ignore this file and call the python commands directly.

setlocal
if "%~1"=="" goto help
if "%~1"=="help" goto help
if "%~1"=="setup" goto setup
if "%~1"=="synthetic" goto synthetic
if "%~1"=="all" goto all
if "%~1"=="warehouse" goto warehouse
if "%~1"=="experiments" goto experiments
if "%~1"=="model" goto model
if "%~1"=="docs" goto docs
if "%~1"=="status" goto status
if "%~1"=="doctor" goto doctor
if "%~1"=="clean" goto clean
if "%~1"=="dbt-test" goto dbttest
if "%~1"=="dbt-docs" goto dbtdocs
echo Unknown target: %~1
goto help

:help
echo.
echo   make setup        install dependencies
echo   make doctor       check the environment before a long run
echo   make status       show data mode and which files will load
echo   make synthetic    generate test data (no Kaggle download needed)
echo   make all          run the entire pipeline end to end
echo   make warehouse    load + dbt build + profile + funnel + BI export
echo   make experiments  A/A, power, CUPED, effect injection
echo   make model        train + evaluate the propensity model
echo   make docs         regenerate the memo and RESULTS.md
echo   make dbt-test     run dbt tests only
echo   make clean        delete database and generated results
echo.
goto end

:setup
python -m pip install -r requirements.txt
goto end

:synthetic
python -m pipeline.s00_make_synthetic
goto end

:all
python -m pipeline.run_all
goto end

:warehouse
python -m pipeline.s01_load_raw || goto end
python -m pipeline.s02_profile || goto end
python -m pipeline.s03_dbt_build || goto end
python -m pipeline.s04_sessionization || goto end
python -m pipeline.s05_funnel_cohorts || goto end
python -m pipeline.s06_export_bi
goto end

:experiments
python -m pipeline.s10_aa_test || goto end
python -m pipeline.s11_power_mde || goto end
python -m pipeline.s12_cuped || goto end
python -m pipeline.s13_effect_injection
goto end

:model
python -m pipeline.s20_train_propensity || goto end
python -m pipeline.s21_evaluate
goto end

:docs
python -m pipeline.s99_report
goto end

:status
python -m pipeline.tools status
goto end

:doctor
python -m pipeline.tools doctor
goto end

:clean
python -m pipeline.tools clean
goto end

:dbttest
python -c "from pipeline.s03_dbt_build import run_dbt; raise SystemExit(run_dbt('test'))"
goto end

:dbtdocs
python -c "from pipeline.s03_dbt_build import run_dbt; run_dbt('docs', ['generate'])"
cd dbt\funnel_dbt && dbt docs serve
goto end

:end
endlocal
