# 案例走查（示意数据）

下面用 `examples/` 的合成玩具数据走查典型路径。数据为合成，数值仅用于说明流程与字段，
**不是**任何正式案例的答案；实际数值以你运行时的 `result.json` 为准。

v2.0 通用要点：`run_case.py` 自动读取 `/input/task.md` 并识别任务语言（`result.json.language`；`interpretation` 与 `report.md` 随之中/英切换）；`task.md` 中的 `case_id` 与 `output_contract` 会自动解析（`contract_check.source`）；分析结束后运行 18 项自审并写出 `result_summary.json`；`reproduce.py` 支持 `--out` 与 `--check`（`--check` 重跑并比对核心数值字段）。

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
10. **一致性自审** `consistency_checks`：18 项检查（p 与 CI 一致、多重校正、假设检验前置、
    样本核算、change_log 账目、效应量取值域、回归系数-CI 一致、后验 p 单调、契约字段等），`overall=pass/warn/fail`。
11. **报告** `report.md`：由 `result.json` 自动渲染（中/英），含结论摘要、数据质量、描述统计、假设检验、
    推断结果、效应量、敏感性、图表理由、自审、多重性、证据定位、警告、人工确认项与可复现性。
12. **附加产物**：`result_summary.json`（精简摘要）、`raw_snapshot.csv`、`cleaned_data.csv`、
    `data_dictionary.md`、`environment.json`、`reproduce.py`（`python out/reproduce.py --check`）、`run.log`。

## 走查 B：多元回归（OLS）

输入：`examples/toy_regression.csv`（x1、x2 → y，30 行）、`examples/regression_case.json`。

```bash
python references/run_case.py --case examples/regression_case.json --out out/
```

要点：

- `inference`：`test="OLS multiple linear regression"`、`coefficients`（term/coef/std_coef/std_err/t/p/CI）、
  `r2`、`adj_r2`、`f_statistic`、`f_p_value`、`residual_tests`（Shapiro、Durbin-Watson、
  Breusch-Pagan）、`vif`、`dummy_encoded`、`robust_hc3`（HC3 稳健 SE/p/CI）、`influence`（Cook D/杠杆/Top5）、
  `condition_number`、`interaction_terms`（用 `--interactions x1*x2` 时）。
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
存在多个非空表且未指定时，按任务文本中的表名/列名打分自动选表（`input.table_selection`）并在 `warnings` 中提示；分数相同才回退第一个表。SQL 仅允许只读（SELECT/WITH/PRAGMA，禁止多语句，`PRAGMA query_only=ON`），失败会在 `warnings` 记录并给出原因。

## 走查 D：多个子问题（`analyses` 列表）

`case.json` 可给多个分析：

```json
{"case_id": "multi", "data_file": "data.csv",
 "analyses": [
   {"id": "grp", "type": "group_comparison", "group_column": "group", "target_column": "y"},
   {"id": "reg", "type": "regression", "y": "y", "x_cols": ["x1", "x2"]}]}
```

顶层 `assumptions/inference/effect_sizes/...` 保留第一个分析；全部子分析写入 `subanalyses`
（每个含 id/type/inference/effect_sizes/sensitivity_analysis 等），图表文件名带 `<id>_` 前缀；
≥2 个有 p 值的子分析时输出 `multiplicity_across_analyses`（Holm 校正 p）。
任务文本为多问题描述（如"Describe the data. Compare petal length across species. Examine the relationship between petal length and petal width."）且未给 `analysis` 字段时，`_parse_task_intents()` 按句拆出「组间比较 + 相关」两个子分析并合并；括号内的列名清单（如 `predicting y from (x1, x2, age_days)`）会被识别为预测变量。

## 走查 E：配对设计（`paired_case.json` + `toy_paired.csv`）

```bash
python references/run_case.py --case examples/paired_case.json --out out/
```

- 输入为长表：`subject`、`condition`（pre/post）、`score`；`analysis` 中 `paired: true` 与 `subject_column: "subject"`（或 CLI `--paired --subject-col subject`）。
- 按受试者透视成宽表，仅保留两个条件都完整的配对数（`analysis_sample.n_pairs`）；缺失 ID 时按组内行序配对并写入 `warnings`/`needs_human_review`。
- 对差值做正态性检验：正态 → `paired t` + `cohens_dz` + 配对差值均值 CI；否则 `Wilcoxon signed-rank` + 秩效应量近似 + 差值中位数 bootstrap CI。
- 图：`paired_lines.png`（每线一个配对单元）、`distribution_diff_score.png`；敏感性：`drop_exact_duplicate_pairs`、`winsorize_diff_1.5iqr`、`exclude_diff_outliers_1.5iqr`。

## 走查 F：分类关联（`chi_square_case.json` + `toy_chisq.csv`）

```bash
python references/run_case.py --case examples/chi_square_case.json --out out/
```

- 输入两分类列（如 `group`、`outcome`）；`analysis.type="chi_square"` 或 CLI `--analysis chi_square --group-col ... --target-col ...`。
- 输出 `assumptions.expected_frequencies`（最小期望频数、<5 格子数）、`inference`（卡方 + Cramér's V；2×2 期望频数 <5 时 Fisher + OR + 95% CI，并保留卡方对照）、`effect_sizes.primary.name="cramers_v"`、`contingency_bar.png` 与 `group_counts.png`；敏感性含去重与 Fisher 对照。

## 走查 G：仅描述统计与数据质量（`descriptive`）

```bash
python references/run_case.py --case case.json --analysis descriptive --out out/
```

- 不强行做推断检验：`inference.test="descriptive statistics (no inferential test)"`、`effect_sizes={}`、`confidence_intervals={}`、`sensitivity_analysis={}`；输出数据质量、描述统计、分类频数图与数值分布图；自审对效应量/CI/校正/敏感性项给 `na`，其余项正常检查并写入 `consistency_checks`。
