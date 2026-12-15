# result.json 输出契约

每个案例最终产出 `/app/output/result.json`（UTF-8，严格 JSON：无 NaN/Infinity）。
除题面 `output_contract` 明确要求的字段外，统一采用以下结构。字段缺失、未做或失败的部分，
用 `null` + `status`/`uncertainty`/`warnings` 明确说明，**不要省略字段、不要伪造数值**。
若题面 `output_contract` 要求的字段无法产出，仍保留该键并置 `null`，在 `warnings` /
`needs_human_review` 中说明。

## 顶层字段

```json
{
  "case_id": "字符串，来自 /input/case.json",
  "status": "complete | partial | failed",
  "input": { "任务与数据来源摘要：data_file/data_sha256/data_bytes/raw_snapshot/raw_rows；SQLite 另含 table/tables/schema/sql|query" },
  "data_quality": { "missing/duplicates/outliers/change_log/cleaning_rules" },
  "descriptive": { "每个数值变量的描述统计" },
  "data_dictionary": { "每列 dtype/n_non_null/n_missing/n_unique/role/unit/范围或高频值/示例值" },
  "cleaning_rules": [ {"issue": "missing|outlier|duplicate", "policy": "...", "action": "...", "n_affected": 0, "recorded_in": [...]} ],
  "assumptions": { "正态性、方差齐性、设计结构结论" },
  "inference": { "选用的检验、统计量、df、p 值；多组含 posthoc；回归含系数表与诊断" },
  "effect_sizes": { "primary: {name, value, direction, ci_low, ci_high, interpretation}; all: {...}" },
  "confidence_intervals": { "primary: {target, alpha, low, high, meaning}; all: {...}；回归含 coefficients" },
  "interpretation": "一段结论文本（区分统计显著与实际意义）",
  "charts": [ "图片文件名列表" ],
  "charts_detail": [ {"file": "group_comparison.png", "chart_type": "...", "purpose": "...", "why_this_chart": "..."} ],
  "analysis_sample": { "n_total, n_used, n_excluded, reasons, by_group" },
  "sensitivity_analysis": { "variants: [...], robust: true|false|null, effect_range: [min,max], note" },
  "subanalyses": [ "多子问题（analyses 列表）时每个分析的 id/type/inference/effect_sizes/sensitivity_analysis 等" ],
  "reproducibility": { "seed、Python/包版本、脚本/清洗表/日志/报告路径" },
  "evidence": [ {"claim": "...", "source": "...", "location": "..."} ],
  "uncertainty": [ "剩余不确定性与假设" ],
  "warnings": [ "警告" ],
  "needs_human_review": [ "需要人工确认的项" ],
  "change_log": [ "清洗步骤明细" ],
  "decision_trace": [ "分析路径的决策记录（run_case.py 生成）" ],
  "contract_check": { "checked": true, "present": true, "missing": [] },
  "contract_alias_filled": [ "经别名/关键词映射填充的契约字段名" ],
  "consistency_checks": { "overall": "pass|warn|fail", "n_pass": 0, "n_warn": 0, "n_fail": 0, "checks": [...] },
  "generated_at": "ISO-8601 时间戳"
}
```

> `subanalyses` 在 `case.json` 给出 `analyses`（或 `analysis` 列表）时出现；任务文本要求组间比较并提到多个数值列（未指定 target）时也会生成（`id=target_<列>`）。顶层结构化字段取第一个分析。

## 输出目录（/app/output）

| 文件 | 说明 |
|-|-|
| `result.json` | 本契约定义的结构化结果 |
| `report.md` | 人类可读报告（由 `render_report_md` 渲染） |
| `cleaned_data.csv` | 清洗后数据 |
| `raw_snapshot.csv` | 清洗前原始快照（读取后立即写出，用于核对分析口径） |
| `data_dictionary.md` | 数据字典表（列/dtype/非空/缺失/唯一值/角色/单位/范围或高频值/示例值） |
| `environment.json` | Python/包版本、seed、α、入口与数据路径 |
| `reproduce.py` | 一键复现脚本（以相同参数调用 `run_case.py`） |
| `*.png` | 图（`charts_detail` 给出图型/用途/选择理由） |
| `run.log` | `decision_trace` 文本日志 |

## 字段语义

- `status`：全部完成 `complete`；部分完成 `partial`；失败 `failed`。诚实标注。
- `data_quality.missing`：`{n_records, n_missing_cells, by_column: {col: {n, pct}}, rows_with_any_missing, flags: {columns_over_30pct, rows_any_missing_pct, rows_any_missing_over_50pct, high_missing_warning}, numeric_sentinel_candidates}`。
- `data_quality.duplicates`：`{n_before, exact_duplicates, exact_duplicate_rows_extra, key_duplicates, note}`。
- `data_quality.change_log`：每一步 `{step, n_before, n_after, n_removed, rule/action}`；常见 step：`numeric_sentinel_to_missing`、`duplicates_reported_not_removed`、`drop_duplicates_keys`、`drop_exact_duplicates`、`drop_missing`、`impute`、`outlier_flag` / `outlier_winsorize` / `outlier_drop`、`summary`。
- `descriptive[col]`：`{n, missing, unit, mean, std, median, q1, q3, iqr, min, max, skewness, kurtosis}`。
- `assumptions.normality`：每组 `{method, statistic, p_value, conclusion}`（`conclusion`: normal / non_normal / n_too_small / test_unavailable）。
- `assumptions.variance_homogeneity`：`{levene/bartlett: {statistic, p_value, homogeneous, valid_only_if_normal}}`。
- `assumptions.design`：`{type, group, target, outcome_type, pairing, n_groups}` 或 `{type, x, y}` 或 `{type, y, x}`。
- `inference`（组间检验）：`{test, statistic, p_value, df/df_between/df_within, alpha, decision}`；多组加 `posthoc`：Tukey HSD `{method, alpha, pairs: [{group1, group2, mean_diff, p_adjusted, ci_low, ci_high, reject, effect_size}], table}` 或 Dunn/Holm `{method, pairs: [{pair, p_raw, p_adjusted}]}`。
- `inference`（回归）：`{test, dependent, predictors, n_records, n_used, n_dropped_missing, dummy_encoded, r2, adj_r2, f_statistic, f_p_value, decision, coefficients: [{term, coef, std_err, t, p_value, ci_low, ci_high}], residual_tests: {shapiro, durbin_watson, breusch_pagan}, vif: [{term, vif}], vif_note}`。
- `effect_sizes`：
  - `primary`：`{name, value, direction, ci_low, ci_high, interpretation}`（`interpretation`: negligible/small/medium/large 或 null）
  - `all`：完整数值（如 `cohens_d/hedges_g/cohens_d_ci_low/...`、`omega_squared/eta_squared`、`r/method`、`r2/adj_r2` 等）
  - 命名：两独立组 `cohens_d`；非参数 `rank_biserial_r`；ANOVA `omega_squared`；Kruskal `epsilon_squared`；相关 `pearson_r/spearman_rho`；回归 `r_squared`。
- `confidence_intervals`：
  - `primary`：`{target, alpha, low, high, meaning}`（含义：参数估计的区间，不是个体取值范围）
  - `all`：各检验的具体区间（`diff/ci_low/ci_high`、`group_mean_ci`、`median_bootstrap`、相关 `ci_low/ci_high` 等）
  - 回归：`{coefficients: [{term, ci_low, ci_high}], alpha, meaning}`
- `interpretation`：一段结论（区分统计显著与实际意义、指出限制与人工确认项）。
- `data_quality.outliers`：`{col: {method, n, pct, lower, upper}}`（IQR 仅标记，不修改数据）。
- `data_quality.cleaning_rules` / 顶层 `cleaning_rules`：每类问题（missing/outlier/duplicate）的默认策略、实际动作（如 `flag_only_report`/`report_only`/`drop`/`explicit_action`）、影响数量与记录位置。
- `data_dictionary`：`{col: {dtype, n_non_null, n_missing, n_unique, role, unit?, min?, max?, top_values?, sample_values}}`；`role` 为 `numeric | categorical_numeric | categorical | other`。
- `charts_detail`：与 `charts` 一一对应，`{file, chart_type, purpose, why_this_chart}`。
- `reproducibility`：`{seed, python, packages, missing_packages, script_path（输出目录内 reproduce.py）, skill_script（run_case.py 路径）, skill_dir, cleaned_data_path, log_path, report_path, environment_json, data_dictionary_path, raw_snapshot}`。
- `analysis_sample`：`{n_total, n_used, n_excluded, reasons: {missing_group, missing_target, nonnumeric_target, ...}, by_group}`；满足 `n_used + n_excluded = n_total`。
- `sensitivity_analysis`：`{variants: [{name, definition, n_used, statistic, p_value, effect_name, effect_value, significant}], robust, effect_range, note}`；分组比较变体为 `primary`/`drop_exact_duplicates`/`winsorize_target_1.5iqr`/`exclude_outliers_1.5iqr`；相关含 `alternate_method_*`；回归另含 `coefficient_signs_consistent`。
- `consistency_checks`：`audit_result()` 自审结果；检查项 id 见 `docs/statistical-methods.md` §8。`n_fail > 0` 时 `status` 降为 `partial` 并写入 `warnings`/`needs_human_review`。
- `input`：CSV/Excel 为 `source="table"` + `path` + `data_sha256` + `data_bytes` + `raw_snapshot` + `raw_rows`；SQLite 为 `source="sqlite"` + `table` + `tables`（全部表）+ `schema`（列/类型/主键/DDL/行数）+ `sql`（表读取时 `SELECT * FROM "<table>"`）；自定义 SQL 查询时 `query` 存在且 `table=null`。
- `evidence[i]`：`{claim, source, location}`（`run_case.py` 自动填充；例如"组间差异 p=…"→ `source=result.json, location=inference`；数据缺失 → `source=数据文件, location=detect_missing`）。
- `decision_trace`：`run_case.py` 的决策记录（数据读取、清洗步骤、分析样本、假设检验结论、所选方法、敏感性分析、契约映射）；自动推断的列/类型同时进入 `needs_human_review`。
- `contract_check`：`ensure_contract_fields()` 对题面 `output_contract` 的自检结果；缺失字段先尝试 `map_contract_aliases`（常见别名如 `test_used`/`p_value`/`effect_size`/`n_used`/`cleaning_log`，以及 token 级关键词如 `statistical_test_used`/`descriptive_statistics`/`missing_summary`/`chart_rationale`/`raw_snapshot_path`/`cleaned_data_path`/`practical_interpretation`），仍缺失则置 `null` 并写入 `warnings`；映射成功的字段记录在 `contract_alias_filled`。

## 示意输出（完整文件见 examples/）

- 分组比较：`examples/example_result.json`
- 回归：`examples/example_regression_result.json`
- SQLite：`examples/example_sqlite_result.json`

均由 `references/run_case.py` 在合成玩具数据上实际生成，文件内 `_note` 标明"示意，非正式案例结果"。

```json
{
  "case_id": "example-toy-biomarker",
  "status": "complete",
  "data_quality": {"missing": {"n_records": 37, "n_missing_cells": 1}, "duplicates": {"exact_duplicates": 3}, "change_log": ["..."]},
  "descriptive": {"biomarker_ng_ml": {"n": 36, "mean": 15.83, "std": 2.64}},
  "assumptions": {"normality": {"control": {"conclusion": "normal"}}, "variance_homogeneity": {"levene": {"homogeneous": true}}},
  "inference": {"test": "one-way ANOVA", "statistic": 202.68, "p_value": 2.92e-19, "posthoc": {"method": "Tukey HSD", "pairs": ["..."]}},
  "effect_sizes": {"primary": {"name": "omega_squared", "value": 0.9181, "interpretation": "large"}, "all": {"eta_squared": 0.9247, "omega_squared": 0.9181}},
  "confidence_intervals": {"all": {"group_mean_ci": {"control": {"mean": 12.76, "ci_low": 12.28, "ci_high": 13.23}}}},
  "interpretation": "在 α=0.05 下，3 组比较结果显示组间差异有统计学意义（one-way ANOVA, p=2.92e-19；omega_squared=0.918，效应量级别：large）…",
  "charts": ["group_comparison.png"],
  "evidence": [{"claim": "读取数据 37 行 × 2 列", "source": "examples/toy_groups.csv", "location": "全表"}],
  "reproducibility": {"seed": 0, "python": "3.12.14", "packages": {"scipy": "1.18.1"}},
  "warnings": ["存在完全重复行；无样本 ID 时可能是合法独立观测，未自动删除"],
  "needs_human_review": ["完全重复行是否为重复录入"],
  "contract_check": {"checked": true, "present": true, "missing": []}
}
```
