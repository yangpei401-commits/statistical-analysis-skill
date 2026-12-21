# statistical-analysis — 统计分析与结果解读 Skill

面向科研数据分析的 Agent Skill（v2.0.0）：把带缺失值、异常值、重复记录、单位口径不明的数据，按正确的统计假设与方法处理到"可以统计"的状态，产出**可复算、可读懂、带证据定位**的 `result.json`、`result_summary.json` 与 `report.md`。

对应题目：Agentic Science Playground `challenge-c0e1e220`（统计分析与结果解读）。触发词与英文描述见 `SKILL.md` 的 frontmatter；英文快速上手见 [`README.en.md`](README.en.md)。

## 目录结构

| 路径 | 内容 |
|-|-|
| `SKILL.md` | Skill 入口（约 13 KB）：最短可执行路径、支持的分析类型、硬性规则、七类情形索引、方法决策表、输出与契约、异常处理速查、自查清单、命令示例 |
| `SUBMISSION.md` | 提交说明：好任务 / 好作品 / 好效果 / 评分维度对照 / 最小调用示例（含 v2.0 自检证据） |
| `references/stats_toolkit.py` | 可 `import` 的统计引擎：读取/清洗/描述/数据字典/异常值汇总/假设检验/推断/回归（HC3·Cook·交互项）/效应量/CI/绘图/18 项审计/契约映射/中英文报告渲染 |
| `references/run_case.py` | 一键入口：读 `case.json` 与 `task.md` → 语言自适应 → 清洗 → 分析（分组/配对/相关/回归/卡方/描述）→ 敏感性 → 自审 → 交付物 |
| `references/audit_result.py` | 对已有 `result.json` 单独做一致性自审（fail 退出码 1） |
| `references/render_report.py` | 由 `result.json` 重新渲染 `report.md`（自动中/英） |
| `references/output-schema.md` | `result.json` 字段定义与示意（v2.0） |
| `examples/` | 合成玩具数据 + 示意输出（**非正式案例结果**）：分组比较、回归、SQLite、配对、卡方 |
| `docs/` | `statistical-methods.md`、`pitfalls.md`（20 条常见误用）、`data-dictionary-template.md`、`report-template.md`、`walkthrough.md` |
| `benchmark/` | `compare_baseline.py` + `example_comparison.md`：误用基线 vs Skill 流程对照演示（示意，非官方评分） |
| `tests/` | `test_stats_toolkit.py` + `test_run_case_edges.py`（共 46 项，自包含合成数据） |
| `requirements.txt` / `.gitignore` / `.github/workflows/tests.yml` | 依赖清单 / Git 忽略规则 / GitHub Actions 自动测试（公开仓库镜像为 `ci/tests.yml`，内容相同；用 `git push` 时 `.github/workflows/tests.yml` 直接生效） |
| `GITHUB_URL.txt` / `CHANGELOG.md` / `LICENSE` | 仓库链接 / 版本记录 / MIT 许可 |

## 快速开始

依赖：Python ≥ 3.10，`numpy`、`scipy`、`pandas`、`statsmodels`、`matplotlib`（`pip install -r requirements.txt`；SciPy ≥ 1.8、statsmodels ≥ 0.14 提供所需统计函数；读取 Excel 需要 `openpyxl`，缺失时运行结果会记录缺包并走失败保护，不影响 CSV/TSV/SQLite）。

```bash
# 作为库使用
import sys; sys.path.insert(0, "<this-dir>/references")
import stats_toolkit as st
df = st.load_table("data.csv")
print(st.detect_missing(df)); print(st.describe(df))
print(st.audit_result(result))            # 18 项一致性自审

# 一键运行（分组/配对/相关/回归/卡方/仅描述；多子问题；SQLite 自动选表）
python references/run_case.py --case /input/case.json --input-dir /input --out /app/output

# 显式指定（示例）
python references/run_case.py --case /input/case.json --analysis regression --y-col y --x-cols x1,x2 --interactions x1*x2 --out /app/output
python references/run_case.py --case /input/case.json --analysis group_comparison --paired --subject-col subject --group-col condition --target-col score --out /app/output
python references/run_case.py --case /input/case.json --analysis descriptive --out /app/output
python references/run_case.py --case /input/case.json --table measurements --out /app/output

# 单独复核 / 重新出报告 / 复现检查
python references/audit_result.py out/result.json
python references/render_report.py out/result.json
python out/reproduce.py --check
```

示例（全部合成数据，`_note` 标明"示意"）：

```bash
python references/run_case.py --case examples/example_case.json --out out/
python references/run_case.py --case examples/regression_case.json --out out/
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
python references/run_case.py --case examples/paired_case.json --out out/
python references/run_case.py --case examples/chi_square_case.json --out out/
python benchmark/compare_baseline.py        # 误用基线 vs Skill 流程对照演示
```

测试：`python -m unittest discover -s tests -v`（46 项）。

## 支持的分析类型

| 类型 | 说明 |
|-|-|
| `group_comparison` | 两组/多组比较；`paired: true`（或任务含 paired/配对）走配对 t / Wilcoxon 符号秩；Welch t、Mann-Whitney、ANOVA、Kruskal-Wallis + 后验校正 |
| `correlation` | 正态性自动选 Pearson/Spearman/Kendall；任务提到 ≥3 个数值列时自动两两相关（≤6 对） |
| `regression` | OLS 多元回归：系数/CI/标准化系数、R²/调整 R²、残差诊断、VIF、HC3 稳健 SE、Cook 距离/杠杆、条件数、交互项、分类 one-hot |
| `chi_square` | 分类-分类列联表：卡方（期望频数 <5 且 2×2 时 Fisher 精确）+ Cramér's V / OR + CI |
| `descriptive` | 仅描述统计与数据质量，不做推断检验 |

任务文本解析：自动读取 `/input/task.md`，解析 `case_id` 与 `output_contract`（`contract_check.source`）；列名匹配支持去单位/下划线/同义词/复数与词边界，并过滤 ID 列；任务明确要求去重或说明缺失编码时自动清洗并记账。

## 语言自适应

`run_case.py` 自动识别任务语言（zh/en，或 `--lang zh|en` 强制）：`interpretation`、`report.md`、审计说明与 `result_summary.json` 文本随语言切换。示例：英文任务输出 `# Statistical Analysis Report` 与 `At alpha=0.05, ...`，中文任务输出 `# 统计分析报告`。

## 交付产物（/app/output）

| 文件 | 内容 |
|-|-|
| `result.json` | 完整结构化结果：`case_id`、`language`、契约字段、`status`、`input`（含 `data_sha256`/`raw_snapshot_sha256`/SQLite `table`/`schema`/`sql`）、`data_quality`（缺失/重复/异常/`change_log`/`cleaning_rules`/`task_driven_cleaning`）、`descriptive`、`data_dictionary`（含逐列 `unit_confirmed`）、`assumptions`（`design`/`expected_frequencies`/`normality`…）、`inference`、`effect_sizes`、`confidence_intervals`、`analysis_sample`、`sensitivity_analysis`、`subanalyses`、`multiplicity_across_analyses`、`charts` + `charts_detail`、`evidence`、`decision_trace`、`contract_check`、`consistency_checks`、`needs_unit_confirmation`、`warnings`、`needs_human_review`、`uncertainty` |
| `result_summary.json` | 精简摘要：主分析类型/检验/统计量/df/p/决策/效应量/CI、敏感性稳健性、自审、契约、警告、产物清单 |
| `report.md` | 人类可读报告（中/英）：结论摘要、数据质量与清洗、描述统计、假设、推断、效应量与 CI、敏感性、图表理由、自审、多重性、证据、复现、限制 |
| `cleaned_data.csv` / `raw_snapshot.csv` | 清洗后数据 / 清洗前快照（sha256 与 `input.data_sha256` 核对） |
| `data_dictionary.md` | 列名、dtype、非空/缺失、唯一值、角色、单位、范围/高频值、示例值；列出需确认单位的数值列 |
| `environment.json` | Python/OS/arch/平台、seed、alpha、argv、cwd、bootstrap 参数、包版本 |
| `reproduce.py` | 一键复现：原输出目录重跑、`--out DIR`、`--check`（写入 `<out>/_reproduced` 并比对核心数值字段）、`--run-case PATH`、Skill 路径回退搜索（`STAT_SKILL_DIR`） |
| `*.png` / `run.log` | 图与决策日志 |

## 一键复现与自审

`reproduce.py --check` 会用相同种子与参数重跑，并比对 `inference`、`effect_sizes`、`confidence_intervals`、`analysis_sample`、`sensitivity_analysis`、`descriptive`、`data_quality`、`consistency_checks`；输出 `PASS` 或差异字段列表（退出码 0/1）。

`consistency_checks`（`audit_result`，18 项）：`case_id_present`、`json_finite`、`test_reported`、`effect_size_reported`、`confidence_interval_reported`、`p_ci_consistency`、`multiple_comparison_correction`、`assumptions_checked`、`test_design_match`、`sample_accounting`、`cleaning_logged`、`change_log_accounting`、`sensitivity_checked`、`contract_fields`、`effect_size_range`、`regression_ci_consistency`、`posthoc_p_consistent`、`interpretation_present`。描述统计与卡方按设计豁免不适用项（`na`）；`fail` 时结果降为 `partial`。

## 适用边界

- 适用：连续/分类结果、两组/多组/配对/相关/OLS 回归/列联表；CSV/TSV/Excel/SQLite；中英文任务。
- 不覆盖：贝叶斯、混合效应、生存分析、缺失多重插补、样本量估算、实验设计；不替代领域最小重要差值（MCID）判断。
- 方法细节见 `docs/statistical-methods.md`，常见误用见 `docs/pitfalls.md`，端到端走查见 `docs/walkthrough.md`；版本变更见 `CHANGELOG.md`。
