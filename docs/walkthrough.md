# 案例走查（示意数据）

下面用 `examples/` 的合成玩具数据走查两条典型路径。数据为合成，数值仅用于说明流程与字段，
**不是**任何正式案例的答案；实际数值以你运行时的 `result.json` 为准。

## 走查 A：三组比较（分组比较）

输入：`examples/toy_groups.csv`（3 组 × 约 12 行，含 1 个缺失与重复行）、`examples/example_case.json`。

```bash
python references/run_case.py --case examples/example_case.json --out out/
```

流程与输出（`out/result.json`）：

1. **读取** `toy_groups.csv`：`input` 记录数据文件与列名；`decision_trace` 记录读取行数。
2. **数据质量** `data_quality.missing`：缺失格数、含缺失行、高缺失阈值标记；`duplicates`：
   完全重复行数（默认只报告不删除）；`change_log` 记录检测与清洗步骤（含 `summary` 汇总）。
3. **描述统计** `descriptive`：每个数值变量的 n/均值/标准差/中位数/分位/偏度/峰度与单位。
4. **分析样本** `analysis_sample`：`n_total → n_used → n_excluded` 与 `by_group` 各组 n。
5. **假设检验** `assumptions.normality`（Shapiro 或 D'Agostino）与 `variance_homogeneity`
   （Levene；Bartlett 标注 `valid_only_if_normal`）。
6. **方法选择**：正态 + 方差齐 → one-way ANOVA；否则 Kruskal-Wallis。显著后给出
   `inference.posthoc`（Tukey HSD 结构化 `pairs`：mean_diff、p_adjusted、CI、reject、配对效应量；
   或 Dunn + Holm）。
7. **效应量/CI**：`effect_sizes.primary`（如 `omega_squared` 或 `epsilon_squared`，含方向与级别）
   与 `confidence_intervals`（组均值 95% CI 等）。
8. **敏感性分析** `sensitivity_analysis`：`primary` / `drop_exact_duplicates` /
   `winsorize_target_1.5iqr` / `exclude_outliers_1.5iqr` 四个变体的 n、统计量、p、效应量，
   `robust` 判断显著性与方向是否一致。
9. **图表**：`group_comparison.png`（小提琴 + 抖动散点 + 均值 95% CI）、`group_counts.png`。
10. **一致性自审** `consistency_checks`：14 项检查（p 与 CI 一致、多重校正、假设检验前置、
    样本核算、change_log 账目、契约字段等），`overall=pass/warn/fail`。
11. **报告** `report.md`：由 `result.json` 自动渲染，含结论摘要、数据质量、描述统计、假设检验、
    推断结果、效应量、敏感性、自审、证据定位、警告与人工确认项。

## 走查 B：多元回归（OLS）

输入：`examples/toy_regression.csv`（x1、x2 → y，30 行）、`examples/regression_case.json`。

```bash
python references/run_case.py --case examples/regression_case.json --out out/
```

要点：

- `inference`：`test="OLS multiple linear regression"`、`coefficients`（term/coef/std_err/t/p/CI）、
  `r2`、`adj_r2`、`f_statistic`、`f_p_value`、`residual_tests`（Shapiro、Durbin-Watson、
  Breusch-Pagan）、`vif`、`dummy_encoded`。
- `effect_sizes.primary`：`r_squared`；`confidence_intervals.coefficients`：各系数 95% CI。
- `analysis_sample`：`n_total`、`n_used`、`n_excluded`（列表删缺失）。
- `sensitivity_analysis`：去重 / y 缩尾 / 剔除 y 极端值后重算 R² 与系数符号一致性。
- 图：`regression_diagnostics.png`（残差 vs 拟合、Normal Q-Q）、`regression_scatter.png`、
  `correlation_matrix.png`。
- Breusch-Pagan p<α → `warnings` 提示异方差与 HC3；VIF>10 → `warnings` 与人工确认项。

## 走查 C：SQLite 表 + 多表选择

```bash
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
# 多表或自定义 SQL：
python references/run_case.py --case case.json --table measurements --out out/
python references/run_case.py --case case.json --sql "SELECT * FROM measurements" --out out/
```

`input` 会记录 `source="sqlite"`、`table`、`tables`（全部表）与 `schema`（列/类型/主键/行数/DDL）；
存在多个非空表且未指定时默认取第一个并在 `warnings` 中提示。

## 走查 D：多个子问题（`analyses` 列表）

`case.json` 可给多个分析：

```json
{"case_id": "multi", "data_file": "data.csv",
 "analyses": [
   {"id": "grp", "type": "group_comparison", "group_column": "group", "target_column": "y"},
   {"id": "reg", "type": "regression", "y": "y", "x_cols": ["x1", "x2"]}]}
```

顶层 `assumptions/inference/effect_sizes/...` 保留第一个分析；全部子分析写入 `subanalyses`
（每个含 id/type/inference/effect_sizes/sensitivity_analysis 等），图表文件名带 `<id>_` 前缀。
