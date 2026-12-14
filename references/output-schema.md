# result.json 输出契约

每个案例最终产出 `/app/output/result.json`（UTF-8，`ensure_ascii=False`）。除题面
`output_contract` 明确要求的字段外，统一采用以下结构。字段缺失、未做或失败的部分，
用 `null` + `status`/`uncertainty`/`warnings` 明确说明，**不要省略字段、不要伪造数值**。

## 顶层字段

```json
{
  "case_id": "字符串，来自 /input/case.json",
  "status": "complete | partial | failed",
  "input": { "任务与数据来源摘要" },
  "data_quality": { "缺失/异常/重复处理摘要 + change_log" },
  "descriptive": { "每个数值变量的描述统计" },
  "assumptions": { "正态性、方差齐性、设计结构结论" },
  "inference": { "选用的检验、统计量、df、p 值（含校正）" },
  "effect_sizes": { "效应量、方向、解释、CI" },
  "confidence_intervals": { "关键估计的区间与含义" },
  "interpretation": { "翻译成科研人员可判断的表述" },
  "charts": [ "图片文件名列表" ],
  "reproducibility": { "seed、Python/包版本、脚本与日志路径" },
  "evidence": [ "每项主结果的来源定位：文件/列/SQL/代码行" ],
  "uncertainty": [ "剩余不确定性与假设" ],
  "warnings": [ "警告" ],
  "needs_human_review": [ "需要人工确认的项" ],
  "change_log": [ "清洗步骤明细" ],
  "decision_trace": [ "分析路径的决策记录（run_case.py 生成）" ],
  "contract_check": { "checked": true, "present": true, "missing": [] },
  "generated_at": "ISO-8601 时间戳"
}
```

## 字段语义

- `status`：全部完成 `complete`；部分完成 `partial`；失败 `failed`。诚实标注。
- `data_quality.missing`：`{n_records, n_missing_cells, by_column: {col: {n, pct}}, rows_with_any_missing, numeric_sentinel_candidates}`。
- `data_quality.duplicates`：`{n_before, exact_duplicates, exact_duplicate_rows_extra, key_duplicates, note}`。
- `data_quality.change_log`：每一步 `{step, n_before, n_after, n_removed, rule/action}`；常见 step：`numeric_sentinel_to_missing`、`duplicates_reported_not_removed`、`drop_duplicates_keys`、`drop_exact_duplicates`、`drop_missing`、`impute`、`outlier_flag` / `outlier_winsorize` / `outlier_drop`、`summary`。
- `descriptive[col]`：`{n, missing, unit, mean, std, median, q1, q3, iqr, min, max, skewness, kurtosis}`。
- `assumptions.normality`：每组 `{method, statistic, p_value, conclusion}`（`conclusion`: normal / non_normal / n_too_small / test_unavailable）。
- `assumptions.variance_homogeneity`：`{levene/bartlett: {statistic, p_value, homogeneous}}`。
- `assumptions.design`：`{type, group, target}` 或 `{type, x, y}` 或 `{outcome_type, pairing, n_groups}`。
- `inference`：`{test, statistic, p_value, df/df_between/df_within, alpha, decision}`；多组加 `posthoc`（Tukey HSD 或 Dunn/Holm 校正）。
- `effect_sizes`：`{cohens_d/hedges_g/cohens_dz/omega_squared/eta_squared/rank_biserial_r/cramers_v, ...}`，两独立组还含 bootstrap CI。
- `confidence_intervals`：`{alpha, ci_low, ci_high, ...}`（均值、均值差、配对差值、相关、Wilson、bootstrap 等）。
- `interpretation`：一段结论（区分统计显著与实际意义）+ 限制说明。
- `reproducibility`：`{seed, python, packages, missing_packages, script_path, cleaned_data_path, log_path}`。
- `evidence[i]`：`{claim, source, location}`（例如"组间差异 p=…"→"script analysis.py L45，列 strength 按 class 分组"）。
- `decision_trace`：`run_case.py` 的决策记录（数据读取、假设检验结论、所选方法）；自动推断的列/类型同时进入 `needs_human_review`。
- `contract_check`：`ensure_contract_fields()` 对题面 `output_contract` 的自检结果。

## 示意输出

完整示意输出见 `examples/example_result.json`：由 `references/run_case.py` 在合成玩具数据
（`examples/toy_groups.csv`）上实际生成，文件内 `_note` 标明"示意，非正式案例结果"。
字段结构也可参考 `references/stats_toolkit.py` 的 `build_result()`。

```json
{
  "case_id": "example-toy-biomarker",
  "status": "complete",
  "data_quality": {"missing": {"n_records": 37, "n_missing_cells": 1}, "duplicates": {"exact_duplicates": 3}, "change_log": ["..."]},
  "descriptive": {"biomarker_ng_ml": {"n": 36, "mean": 15.83, "std": 2.64}},
  "assumptions": {"normality": {"control": {"conclusion": "normal"}}, "variance_homogeneity": {"levene": {"homogeneous": true}}},
  "inference": {"test": "one-way ANOVA", "statistic": 202.68, "p_value": 2.92e-19, "posthoc": {"method": "Tukey HSD"}},
  "effect_sizes": {"eta_squared": 0.9247, "omega_squared": 0.9181},
  "confidence_intervals": {"group_mean_ci": {"control": {"mean": 12.76, "ci_low": 12.28, "ci_high": 13.23}}},
  "interpretation": "在 α=0.05 下，3 组比较结果显示组间差异有统计学意义（one-way ANOVA, p=2.92e-19；omega_squared=0.918）…",
  "charts": ["group_comparison.png"],
  "reproducibility": {"seed": 0, "python": "3.12.14", "packages": {"scipy": "1.18.1"}},
  "warnings": ["存在完全重复行；无样本 ID 时可能是合法独立观测，未自动删除"],
  "needs_human_review": ["完全重复行是否为重复录入"],
  "contract_check": {"checked": true, "present": true, "missing": []}
}
```
