# statistical-analysis — Reproducible Statistical Analysis Skill

An Agent Skill (v2.0.0) for research data analysis: clean messy data (missing values, sentinels, outliers, duplicate records, unclear units), check assumptions, choose and run the right test, report effect sizes with 95% confidence intervals, and deliver an auditable `result.json`, `result_summary.json`, and `report.md`. Chinese quickstart: [`README.md`](README.md).

## What it covers

- **Cleaning**: missing-value and numeric sentinel detection, IQR/MAD outlier flagging (flag-only by default), exact/primary-key duplicate detection, full `change_log`; task-driven dedup/sentinel conversion only when the task text explicitly asks for it. Requires `openpyxl` for Excel input (missing package is recorded and handled gracefully; CSV/TSV/SQLite unaffected).
- **Descriptives & dictionary**: n / mean / SD / median / quantiles / skewness / kurtosis / units; per-column data dictionary with `unit_confirmed`; `needs_unit_confirmation`.
- **Assumption checks**: Shapiro-Wilk (D'Agostino K² for n>5000), Levene/Bartlett, design structure, chi-square expected-frequency check; paired difference normality.
- **Tests**: Student/Welch t, paired t, Wilcoxon signed-rank, Mann-Whitney U, one-way ANOVA + Tukey HSD, Kruskal-Wallis + Dunn (Holm), Friedman, repeated-measures ANOVA, chi-square, Fisher exact, odds ratio + CI.
- **Regression**: OLS with coefficient CIs, standardized coefficients, R²/adjusted R², residual diagnostics (Shapiro, Durbin-Watson, Breusch-Pagan), VIF, HC3 robust SE, Cook's distance/leverage, condition number, interaction terms (`x1*x2`), one-hot categorical predictors.
- **Effect sizes & CIs**: Cohen's d, Hedges' g, d_z, η², ω² (bootstrap CI), ε², rank-biserial r, Cramér's V, OR; Fisher z, Wilson, mean/difference bootstrap CIs.
- **Correlation**: Pearson / Spearman / Kendall chosen by normality; multi-variable pairwise correlation (≤6 pairs).
- **Charts**: violin + jitter + mean 95% CI, distribution (histogram + KDE), scatter + fit, regression diagnostics, correlation heatmap, group counts, paired lines, paired differences, stacked contingency bars; CJK font fallback.
- **Audit & contract**: 18 consistency checks (`audit_result`, fail gates delivery), contract alias + token keyword mapping, `task.md` parsing (`case_id`, `output_contract`), 中/英 report rendering.
- **Reproducibility**: `raw_snapshot.csv` + sha256, `data_dictionary.md`, `environment.json`, `reproduce.py` (`--out`, `--check`), `run.log`, fixed seeds.

## Quick start

```bash
pip install -r requirements.txt

python references/run_case.py --case /input/case.json --input-dir /input --out /app/output

# explicit overrides
python references/run_case.py --case /input/case.json --analysis regression --y-col y --x-cols x1,x2 --interactions x1*x2 --out /app/output
python references/run_case.py --case /input/case.json --analysis group_comparison --paired --subject-col subject --group-col condition --target-col score --out /app/output
python references/run_case.py --case /input/case.json --analysis descriptive --out /app/output
python references/run_case.py --case /input/case.json --lang en --out /app/output

python references/audit_result.py /app/output/result.json   # fail -> exit code 1
python /app/output/reproduce.py --check                     # rerun and compare core numbers
```

Run the examples (synthetic toy data, marked illustrative):

```bash
python references/run_case.py --case examples/example_case.json --out out/
python references/run_case.py --case examples/regression_case.json --out out/
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
python references/run_case.py --case examples/paired_case.json --out out/
python references/run_case.py --case examples/chi_square_case.json --out out/
```

Run tests: `python -m unittest discover -s tests -v` (46 tests, synthetic data only). CI: `.github/workflows/tests.yml` (identical mirror at `ci/tests.yml` in the public repo; it activates when pushed with git).

## Outputs (`/app/output`)

`result.json`, `result_summary.json`, `report.md`, `cleaned_data.csv`, `raw_snapshot.csv`, `data_dictionary.md`, `environment.json`, `reproduce.py`, `*.png`, `run.log`. See `references/output-schema.md` for every field, `docs/statistical-methods.md` for formulas and assumptions, and `docs/pitfalls.md` for 20 common misuse patterns.

## Scope and limits

Covers two/multi-group comparisons, paired designs, correlation, OLS regression, contingency tables, and descriptive-only tasks for CSV/TSV/Excel/SQLite inputs in Chinese or English. Does not cover Bayesian models, mixed-effects models, survival analysis, multiple imputation, a priori power/sample-size calculation, or experimental design; does not replace field-specific minimal important difference (MCID) judgments.

## Repository layout

`SKILL.md` (entry), `SUBMISSION.md` (submission notes), `references/` (engine, runner, audit, renderer, schema), `examples/`, `docs/`, `benchmark/`, `tests/`, `CHANGELOG.md`, `LICENSE` (MIT), `GITHUB_URL.txt`.
