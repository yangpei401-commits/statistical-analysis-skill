# Changelog

## 1.2.0 (2026-12-14)

- 新增 OLS 多元线性回归 `linear_regression()`：系数/SE/t/p/95% CI、R²、调整 R²、F 检验、残差诊断（Shapiro、Durbin-Watson、Breusch-Pagan）、VIF；分类预测变量自动 one-hot。
- `run_case.py` 新增 `regression` 分析分支与回归图；支持 `--y-col/--x-cols`。
- 数值健壮性：`write_result()` 严格 JSON（NaN/inf→null，numpy 标量→原生类型，`allow_nan=False`）；零方差时 `cohens_d`/`d_z` 返回 null + note，检验 decision 使用 `undefined`。
- `run_case.py` 分析段加异常保护：任何异常写入 `status=partial` 的 `result.json`，不崩溃、不伪造。
- `result.json` 自动填充 `evidence`（每条主结论的 claim/source/location）；`output_contract` 缺失字段置 null 并标注。
- 结构化后验：`posthoc_tukey()` 返回 `pairs`（mean_diff、p_adjusted、CI、reject、配对效应量）；`posthoc_dunn()` 含 Holm 校正。
- 效应量/置信区间结构统一为 `primary`（name/value/direction/ci/interpretation）+ `all`；新增 `interpret_effect_size()`、`omega_squared_ci()`、`eta_squared_ci()`、`epsilon_squared()`。
- 修正 `rank_biserial()` 符号约定（正值表示 a 组倾向更大）；`detect_missing()` 新增高缺失阈值标记（单列>30%、含缺失行>50%）。
- `run_case.py` 新增清洗参数：`--numeric-sentinels`、`--drop-duplicates-keys`、`--drop-exact-duplicates`、`--outlier-columns/--outlier-action`、`--drop-missing-how`、`--impute`、`--alpha`。
- 新增 `tests/test_stats_toolkit.py`、回归/SQLite 示例、`README.md`、`LICENSE`、`CHANGELOG.md`；明确缺包时的行为说明。

## 1.1.0 (2026-12-14)

- 修复 `detect_outliers` 含缺失列时的索引长度错误；`detect_missing` 报告数值列缺失哨兵候选（`-999/-9999/999/9999/99999`），`clean_table(numeric_sentinels=...)` 显式转换并记账。
- 补齐配对 t、Wilcoxon、卡方、Fisher、OR+CI、Cramér's V、Friedman、重复测量 ANOVA、Holm/BH-FDR 校正。
- `normality`：n<3 标 `n_too_small`；n>5000 用 D'Agostino K²。`correlation(method="auto")` 按正态性自动选 Pearson/Spearman。
- 默认"轻干预"：异常值默认只标记（flag-only），完全重复默认只报告不删除（区分重复录入与独立观测）。
- `code-templates.py` 更名为可 `import` 的 `stats_toolkit.py`；新增 `run_case.py`、`load_case()`、`ensure_contract_fields()`、`examples/`；SKILL.md 增加七类情形索引与降级代码骨架。
- 极小 p 值不再被 round 成 0.0（科学计数法保留有效数字）。

## 1.0.0 (2026-12-14)

- 初始版本：SKILL.md（方法决策表、13 步工作流、异常处理矩阵）、Python 统计模板、输出契约、提交说明。
