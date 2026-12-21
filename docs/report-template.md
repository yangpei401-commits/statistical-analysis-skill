# 统计分析报告模板

> `run_case.py` 会自动由 `result.json` 生成 `report.md`（中文结构 1–11 与本模板对应；英文任务自动渲染为 `# Statistical Analysis Report: <case_id>`，章节同名英文）。
> 手工撰写或改写时复制以下模板，并把每个占位符替换为 `result.json` 中对应字段的真实内容；语言跟随任务（英文任务用英文）。

## 1. 结论摘要

在 α=______ 下，[因变量] 在 [组数] 组（______）间的差异有/无统计学意义
（[检验名], 统计量=______, df=______, p=______, [效应量名]=______, 95% CI [______, ______]）。
这一差异是否具有实际意义，需结合领域最小重要差值（MCID）判断。
（如做敏感性分析）结论对去重/异常值处理 [稳健/敏感]。

## 2. 数据与分析样本

- 数据文件：______；数据源：CSV/SQLite（表：______，行数：______）
- 清洗：缺失 ____ 格、完全重复 ____ 行、数值哨兵候选 ____、异常值 ____（动作：____）
- 分析样本：n_total=____，n_used=____，n_excluded=____（原因：______）
- 详见 `data_quality`、`change_log`、`analysis_sample`

## 3. 描述统计

| 变量 | n | 均值 | 标准差 | 中位数 | Q1 | Q3 | 最小值 | 最大值 | 单位 |
|-|-|-|-|-|-|-|-|-|-|
| | | | | | | | | | |

## 4. 假设检验

- 设计：独立/配对；组数 ____
- 正态性：Shapiro-Wilk / D'Agostino K²，各组 p=____ → 结论
- 方差齐性：Levene p=____（Bartlett p=____，仅在正态时参考）

## 5. 推断结果

- 检验：______；统计量：______；自由度：______；p=______
- 多重比较：______（校正后 p 见 `inference.posthoc.pairs`）
- 回归：R²=____，调整 R²=____，F=____（p=____）；残差诊断：Shapiro p=____，
  Durbin-Watson=____，Breusch-Pagan p=____；VIF：____

## 6. 效应量与置信区间

- 主效应量：______ = ______（方向：______；级别：小/中/大）
- 95% CI（参数估计区间，不是个体范围）：[______, ______]

## 7. 敏感性分析

| 变体 | n_used | 统计量 | p | 效应量 | 结论 |
|-|-|-|-|-|-|
| primary | | | | | |
| drop_exact_duplicates | | | | | |
| winsorize | | | | | |
| exclude_outliers | | | | | |

## 8. 图表与选择理由

| 文件 | 图型 | 用途 | 选择理由 |
|-|-|-|-|
| | | | |

## 9. 一致性自审

`consistency_checks.overall`=______（pass=__, warn=__, fail=__）；fail 项：______

## 10. 跨分析多重性

（多个子分析时）方法 ______，共 ____ 个检验；校正后 p 见 `multiplicity_across_analyses`。

## 11. 局限性

- 数据来源与抽样方式的限制：______
- 未纳入模型的混杂因素：______
- 缺失/重复/异常处理口径的假设：______
- 超出本 Skill 范围的部分（如因果推断、外部验证）：______

## 需要人工确认

- ______（`needs_human_review` 列表）
- ______（`warnings` 列表）
- ______（`needs_unit_confirmation` 缺单位的数值列）

## 复现

- 种子：____；Python 与包版本：见 `reproducibility.packages` / `environment.json`
- 脚本：`references/run_case.py`；复现入口：`reproduce.py`（`--check` 比对核心数值）；清洗后数据：`cleaned_data.csv`；原始快照：`raw_snapshot.csv`（`input.data_sha256`、`input.raw_snapshot_sha256`）；日志：`run.log`
- 报告与摘要：`report.md`、`result_summary.json`；数据字典：`data_dictionary.md`
- 证据定位：见 `evidence`（claim → source → location）
