---
name: statistical-analysis
description: 科研数据统计分析与结果解读。当任务需要对科研数据做清洗（缺失值、异常值、重复记录）、描述统计、推断统计（假设检验、t 检验、Welch 检验、Mann-Whitney、方差分析 ANOVA、Kruskal-Wallis、非参数检验、多重比较校正）、效应量、置信区间、图表选择、结果解释，或从 CSV/Excel/SQLite 数据库读取字段并产出可复核的 result.json 时使用。覆盖统计假设检验、方法选择、单位与字段口径、代码执行与可复现性。Use when the task involves statistical analysis, hypothesis testing, effect size, confidence interval, data cleaning (missing values, outliers, duplicates), or interpretation of research data results.
---

# 统计分析与结果解读

版本：2.0.0（变更见 `CHANGELOG.md`）

## 最短可执行路径（先看这里）

1. 读 `/input/case.json` 与 `/input/task.md`（有的话），取 `case_id`、数据文件、`output_contract`。任务文本会被自动解析（分析类型、列名、配对设计、语言、契约字段、去重/缺失编码要求）。
2. 运行一键入口（`<SKILL_DIR>` = 本文件所在目录，通常 `/skills/weekly-skill`）：

   ```bash
   python <SKILL_DIR>/references/run_case.py --case /input/case.json --input-dir /input --out /app/output
   ```

   可选：`--table/--sql`（SQLite 多表自动选表失败时）、`--analysis`（`group_comparison|correlation|regression|chi_square|descriptive`）、`--group-col/--target-col/--x-col/--y-col/--x-cols`、`--paired/--subject-col`、`--interactions x1*x2`、`--lang auto|zh|en`。
3. 读 `/app/output/result_summary.json` 与 `result.json`：处理 `consistency_checks`（`fail` 必须修正或说明）、`warnings`、`needs_human_review`；核对 `analysis_sample`、`sensitivity_analysis` 与 `needs_unit_confirmation`。
4. 需要单独复核时：`python <SKILL_DIR>/references/audit_result.py out/result.json`（fail 退出码 1）；`python <SKILL_DIR>/references/render_report.py out/result.json`（重渲染 `report.md`）；`python out/reproduce.py --check`（复跑并比对核心数值）。
5. **最终回复必须自包含**：写明 case_id、数据与清洗概况（n_total→n_used、缺失/重复/异常处理）、主检验（方法、统计量、df、p）、效应量 + 95% CI、是否拒绝原假设、敏感性是否稳健、关键限制与人工确认项，以及 `/app/output/` 产物清单。语言跟随任务（英文任务用英文）。

## 支持的分析类型

| 类型 | 触发 | 输出要点 |
|-|-|-|
| `group_comparison` | 两组/多组比较、前后测（`paired=true` 或任务含 paired/配对） | Welch/Student t、Mann-Whitney、配对 t/Wilcoxon、ANOVA/Kruskal-Wallis + 后验校正；效应量 + CI |
| `correlation` | 连续-连续关联、多变量相关（≥3 数值列时逐对分析） | Pearson/Spearman/Kendall 自动选择、r/ρ + CI；相关不等于因果 |
| `regression` | 连续结果 + 多预测变量 | OLS 系数/CI/标准化系数、R²、调整 R²、残差诊断、VIF、HC3 稳健 SE、Cook 距离、条件数、交互项 |
| `chi_square` | 分类-分类列联表 | 卡方（期望频数<5 且 2×2 时 Fisher）+ Cramér's V / OR + CI |
| `descriptive` | 仅数据质量/描述统计 | 不做推断检验；数据质量与分布图 |

未给 `analysis` 字段时：先从 `task.md/task` 文本解析（列名匹配支持去单位/下划线/同义词/复数，如 `strength (MPa)`↔`strength`、`cultivar`↔`class`）；再退回列类型启发式（标 `partial` 并在 `needs_human_review` 提示核对）。多子问题（`analyses` 列表或多数值列）会自动写入 `subanalyses` 并给出跨分析 Holm 校正 p。

## 硬性规则

1. **缺失值绝不当作 0**，也不静默删行：报告删了多少、为什么、剩多少；数值哨兵（-999 等）先报告，任务明确或人工确认后才转换。
2. **异常值默认只标记不修改**；动作与个数写入 `change_log`。
3. **重复记录区分重复录入与独立观测**：无样本 ID 默认只报告；任务明确要求去重或已确认后才删，并报告前后样本量。
4. **先检验假设，再选方法**：正态性（Shapiro，n>5000 D'Agostino K²）、方差齐性（Levene）、配对/独立、两组/多组。
5. **多组不得塞进两样本 t 检验**；多组用 ANOVA/Kruskal-Wallis + 多重比较校正（Tukey/Dunn/Holm/BH）。
6. **必须报告效应量 + 方向 + 95% CI**，不能只有 p 值；区分统计显著与实际意义。
7. **回归报告**系数 CI、R²、调整 R²、残差诊断（Shapiro/Durbin-Watson/Breusch-Pagan）、VIF、HC3 稳健 SE、影响点；分类预测变量自动 one-hot；不要把相关写成因果。
8. **代码可复现**：种子、包版本、脚本（`reproduce.py`）、环境（`environment.json`）、清洗表、原始快照（`raw_snapshot.csv` + sha256）与日志全部落盘。
9. **数据库/字段交代单位与类型**；单位不明时写入 `needs_unit_confirmation`，不硬算。
10. **交付前自审**：`consistency_checks.overall = fail` 不得直接交付；`warn` 在 `warnings`/`needs_human_review` 交代；部分完成标 `status=partial`。

## 七类情形处置索引

| 情形 | 处置 | 函数 / 字段 |
|-|-|-|
| 缺失值 | 字符串/数值哨兵归一与计数、三选一处理、change_log | `detect_missing` / `clean_table` / `analysis_sample` |
| 异常值 | IQR/MAD 稳健识别，默认 flag-only；动作显式记录 | `detect_outliers` / `data_quality.outliers` |
| 重复记录 | 完全重复 + 主键重复；默认报告，显式去重 | `detect_duplicates` / `clean_table` |
| 统计假设 | Shapiro/D'Agostino、Levene/Bartlett、设计结构；卡方查期望频数 | `normality` / `variance_homogeneity` / `assumptions` |
| 图表选择 | 分布/比较/关系/残差/列联表图；误差棒 95% CI；小样本画散点；`charts_detail` 写选择理由 | `save_*` / `charts_detail` |
| 代码运行 | 种子、包版本、reproduce.py（支持 `--check`）、environment.json、日志 | `reproducibility` / `environment.json` |
| 数据库字段 | PRAGMA、DDL、类型/单位/NULL、只读 SQL、多表自动选表与警告 | `sqlite_schema` / `input.table/schema/sql` |

## 方法决策表（速查）

| 数据情形 | 用 | 备注 |
|-|-|-|
| 两组独立，正态+方差齐 | Student t | 报告 t、df、p、Cohen's d + CI |
| 两组独立，正态（方差不齐/不确定） | **Welch t（默认推荐）** | 不需方差齐 |
| 两组独立，非正态/小样本离群 | Mann-Whitney U | 秩双列相关 r |
| 配对（前后测/同一受试） | 差值正态 → 配对 t；否则 Wilcoxon 符号秩 | d_z / 秩效应量 + 配对差值 CI |
| 多组独立，正态+方差齐 | 单因素 ANOVA + Tukey HSD | ω²（含 bootstrap CI） |
| 多组独立，非正态/方差不齐 | Kruskal-Wallis + Dunn（Holm） | ε² |
| 连续-连续 | Pearson（双变量正态）或 Spearman/Kendall | r/ρ + Fisher z CI |
| 分类-分类 | 卡方（期望频数≥5）或 Fisher（2×2 且期望<5） | Cramér's V / OR + CI |
| 连续结果 + 多预测 | OLS 多元回归（可加交互项） | 系数 CI、R²、残差诊断、VIF、HC3、Cook D |
| 仅描述/数据质量 | `descriptive` | 不强行做推断检验 |
| 多子分析 | `analyses` 列表或多数值列（≤6） | `subanalyses` + Holm 跨分析校正 |

方法细节、效应量公式、CI 口径、审计 14+ 项与不覆盖方法见 `references/statistical-methods.md`；常见误用见 `docs/pitfalls.md`。

## 输出（`/app/output/`）

| 文件 | 内容 |
|-|-|
| `result.json` | 完整结构化结果（`case_id`、契约字段、`status`、`language`、`input`、`data_quality`、`descriptive`、`data_dictionary`、`cleaning_rules`、`assumptions`、`inference`、`effect_sizes`、`confidence_intervals`、`analysis_sample`、`sensitivity_analysis`、`subanalyses`、`multiplicity_across_analyses`、`charts`、`charts_detail`、`evidence`、`decision_trace`、`contract_check`、`consistency_checks`、`warnings`、`needs_human_review`、`uncertainty`） |
| `result_summary.json` | 精简摘要（主结果、效应量/CI、稳健性、自审、产物清单） |
| `report.md` | 人类可读报告（按任务语言中/英渲染；含图表选择理由、自审、证据、限制） |
| `cleaned_data.csv` / `raw_snapshot.csv` | 清洗后数据 / 清洗前快照（与 `input.data_sha256`、`input.raw_snapshot_sha256` 核对） |
| `data_dictionary.md` / `environment.json` / `reproduce.py` | 数据字典（含需确认单位列）/ 环境 / 一键复现（`--out`、`--check`） |
| `*.png` / `run.log` | 图（小提琴+散点+CI、分布、散点、相关矩阵、回归诊断、配对连线、列联表）/ 决策日志 |

- 契约字段：`run_case.py` 先按别名再按 token 级关键词（如 `statistical_test_used`、`descriptive_statistics`、`missing_summary`、`chart_rationale`、`raw_snapshot_path`、`practical_interpretation`）从结果填充，映射记录在 `contract_alias_filled` 与 `decision_trace`；无法映射才置 `null` 并标 `partial`。契约写在 `task.md` 正文时也会自动解析（`contract_check.source = "task.md"`）。
- 证据定位：`evidence` 每条为 `{claim, source, location}`；手工分析时按同结构补全。

## 异常处理速查

| 情况 | 处置 |
|-|-|
| 每组 n<5 / 配对数<3 / 组内方差为 0 | 部分结果标 `partial`，说明原因，不伪造统计量 |
| 缺列/缺分析类型 | `needs_human_review` 明示，按文本/启发式兜底；必要时重跑并显式指定列/类型 |
| 正态性/方差齐不满足 | 自动换非参数/稳健方法，`assumptions` 记录原因 |
| 缺失过高/单位不明 | 阈值标记、`needs_unit_confirmation`，不静默插补/硬算 |
| 多表 SQLite / 表不存在 | 按任务词汇自动选表并警告；`--table/--sql` 显式指定；SQL 仅允许只读 |
| 文本解析错配 | 核对 `needs_human_review` 与 `decision_trace`，用 CLI 列参数重跑 |
| 敏感性不稳健 | 在解释中明示对去重/异常值处理敏感，给出各口径结果 |
| 自审 fail | 按 fail 项修正（补校正、换匹配检验、补假设/CI）或说明不适用理由；结果标 `partial` |
| 缺依赖/读写失败 | 捕获异常并写入 `status=partial/failed` 的 result.json，不崩溃 |

## 提交前自查清单

- [ ] 已读 `case.json` + `task.md`；`case_id`、单位、列类型确认
- [ ] 缺失/异常/重复有计数 + 规则（`cleaning_rules`）+ `change_log`
- [ ] 假设检验在推断之前完成（卡方查期望频数；配对看差值正态）
- [ ] 方法匹配设计；多组/多检验有校正（posthoc 及跨分析）
- [ ] 效应量 + 方向 + 95% CI 已报告；回归有 R²/残差诊断/VIF/HC3
- [ ] 图有标题/单位、PNG 已存，`charts_detail` 说明选择理由
- [ ] `analysis_sample` 自洽；`sensitivity_analysis` 已检查；`needs_unit_confirmation` 已交代
- [ ] `consistency_checks` 无 fail；`warnings`/`needs_human_review` 已交代
- [ ] `result.json` 含 case_id + 题面契约全部字段 + `status` + `uncertainty` + `evidence`
- [ ] 交付物齐全：`result_summary.json`、`report.md`、`cleaned_data.csv`、`raw_snapshot.csv`、`data_dictionary.md`、`environment.json`、`reproduce.py`、图、`run.log`
- [ ] 最终回复自包含，语言与任务一致；区分显著 vs 实际意义

## 资源与命令

- `references/stats_toolkit.py`：统计引擎（清洗、描述、数据字典/异常值汇总、假设检验、t/Welch/配对/Mann-Whitney/Wilcoxon/ANOVA/Kruskal-Wallis/Friedman/重复测量/卡方/Fisher/OR、Holm/BH、相关、OLS 回归（HC3/Cook/VIF/交互项）、效应量/CI、后验、绘图（含 CJK 字体回退）、`audit_result`、`map_contract_aliases`、`render_report_md` 中/英）。
- `references/run_case.py`：一键入口（类型解析、语言自适应、任务文本/`task.md` 契约、自动清洗与选表、多子分析、跨分析校正、全部交付物）。
- `references/audit_result.py` / `references/render_report.py` / `references/output-schema.md`。
- `examples/`：分组、回归、SQLite、配对、卡方示例（合成数据 + 示意结果，非正式案例答案）。
- `docs/`：`statistical-methods.md`、`pitfalls.md`、`data-dictionary-template.md`、`report-template.md`、`walkthrough.md`；`benchmark/` 基线对照；`tests/` 单元/边界测试。

```bash
python <SKILL_DIR>/references/run_case.py --case /input/case.json --input-dir /input --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --analysis regression --y-col y --x-cols x1,x2 --interactions x1*x2 --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --analysis group_comparison --paired --subject-col subject --group-col condition --target-col score --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --analysis descriptive --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --table measurements --out /app/output
python <SKILL_DIR>/references/audit_result.py /app/output/result.json
python /app/output/reproduce.py --check
```

最小代码骨架（`references/` 不可用时）：读取数据 → 检查缺失/重复 → 组间 Shapiro/Levene → 按正态/方差齐选择 Welch t、Mann-Whitney、ANOVA 或 Kruskal-Wallis → 计算效应量与 95% CI → 写入 `result.json`（含 `case_id`、契约字段、`status`、`uncertainty`、`evidence`）。
