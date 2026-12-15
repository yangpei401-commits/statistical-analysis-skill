# statistical-analysis — 统计分析与结果解读 Skill

面向科研数据分析的 Agent Skill：把带缺失值、异常值、重复记录、单位口径不明的数据，按正确的统计假设与方法处理到"可以统计"的状态，产出**可复算、可读懂、带证据定位**的 `result.json` 与 `report.md`。

对应题目：Agentic Science Playground `challenge-c0e1e220`（统计分析与结果解读）。

## 目录结构

| 路径 | 内容 |
|-|-|
| `SKILL.md` | Skill 入口：触发条件、硬性规则、最短可执行路径、七类情形索引、13 步工作流（含第 13 步敏感性/自审）、方法决策表、异常处理矩阵、提交前自查清单 |
| `SUBMISSION.md` | 提交说明：好任务 / 好作品 / 好效果 / 最小调用示例（含自检证据） |
| `references/stats_toolkit.py` | 可 `import` 的统计引擎（读取/清洗/描述/数据字典/假设检验/推断/回归/效应量/CI/绘图/审计/契约别名与关键词映射/报告渲染） |
| `references/run_case.py` | 一键入口：读 `case.json` → 标准流程 → `result.json` + `report.md` + `raw_snapshot.csv` + `data_dictionary.md` + `environment.json` + `reproduce.py` + `cleaned_data.csv` + 图 + `run.log`（含 `analysis_sample`、`sensitivity_analysis`、`consistency_checks`、`evidence`、`decision_trace`、`data_dictionary`、`cleaning_rules`、`charts_detail`） |
| `references/audit_result.py` | 对已有 `result.json` 单独做一致性自审（fail 退出码 1） |
| `references/render_report.py` | 由 `result.json` 生成 Markdown 报告 |
| `references/output-schema.md` | `result.json` 字段定义与示意 |
| `examples/` | 最小调用示例（合成玩具数据 + 示意输出，**非正式案例结果**）：分组比较、回归、SQLite |
| `docs/` | `statistical-methods.md`（方法与假设口径）、`pitfalls.md`（18 条常见统计误用速查）、`data-dictionary-template.md`、`report-template.md`、`walkthrough.md` |
| `benchmark/` | `compare_baseline.py` + `example_comparison.md`：常见误用基线 vs Skill 流程对照演示（示意，非官方评分） |
| `tests/` | `test_stats_toolkit.py`（引擎单元测试）、`test_run_case_edges.py`（边界场景） |
| `GITHUB_URL.txt` | 本题要求的 GitHub 公开链接 |
| `CHANGELOG.md` / `LICENSE` | 版本记录 / MIT 许可 |

## 快速开始

依赖：Python ≥ 3.10，`numpy`、`scipy`、`pandas`、`statsmodels`、`matplotlib`。

```bash
# 作为库使用
import sys; sys.path.insert(0, "<this-dir>/references")
import stats_toolkit as st
env = st.record_environment(seed=0)
df = st.load_table("data.csv")
print(st.detect_missing(df)); print(st.describe(df))
print(st.audit_result(result))            # 交付前一致性自审

# 一键运行（分组比较 / 相关 / 回归 / 多子问题 / SQLite 均可）
python references/run_case.py --case /input/case.json --input-dir /input --out /app/output

# 单独复核 / 重新出报告
python references/audit_result.py out/result.json
python references/render_report.py out/result.json
```

示例：

```bash
python references/run_case.py --case examples/example_case.json --out out/
python references/run_case.py --case examples/regression_case.json --out out/
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
python benchmark/compare_baseline.py        # 误用基线 vs Skill 流程对照演示
```

单元测试：

```bash
python -m unittest discover -s tests -v
```

## 一致性自审（交付前门禁）

`run_case.py` 在写出 `result.json` 前自动运行 `audit_result()`，检查 14 项：case_id、严格 JSON、
检验报告、效应量、置信区间、p 与 95% CI 结论一致、多组多重比较校正、参数检验前假设检验、
检验与组数匹配、样本量核算、清洗记录、change_log 账目、敏感性分析、output_contract 字段。
`fail` 时结果降为 `partial` 并要求人工处理；也可单独运行 `audit_result.py`（fail 退出码 1）。

## 交付产物（/app/output）

| 文件 | 内容 |
|-|-|
| `result.json` | 结构化结果：`case_id`、输入标识与 `input.data_sha256`、主结果（检验/效应量/CI/假设/解释）、`data_quality`（缺失/重复/异常值/change_log/cleaning_rules）、`descriptive`、`data_dictionary`、`analysis_sample`、`sensitivity_analysis`、`consistency_checks`、`charts` + `charts_detail`、`evidence`、`decision_trace`、`contract_check`、`warnings`、`needs_human_review` |
| `report.md` | 人类可读报告（结论摘要、数据质量、样本账目、假设、主结果、敏感性、自审、产物） |
| `cleaned_data.csv` | 清洗后数据 |
| `raw_snapshot.csv` | 清洗前原始快照（与 `input.data_sha256` 一起用于核对分析口径） |
| `data_dictionary.md` | 列名、dtype、非空/缺失、唯一值、角色、单位、范围/高频值、示例值 |
| `environment.json` | Python/包版本、seed、α、入口与数据路径 |
| `reproduce.py` | 一键复现脚本（以相同参数调用 Skill 的 `run_case.py`） |
| `*.png` / `run.log` | 图（每图在 `charts_detail` 中说明图型/用途/选择理由）/ 决策日志 |

## 适用边界

- **适用**：连续/分类结果变量的两组/多组比较、配对/独立设计、相关、OLS 回归、列联表；CSV/TSV/Excel/SQLite（多表/SQL）数据源；单问题或多子问题。
- **不适用**：实验方案设计、样本量估算（a priori power）、论文写作本身、贝叶斯/混合效应/生存分析；不替代领域专家的最小重要差值（MCID）判断。
- 统计不显著不等于"证明无差异"；相关不等于因果；所有结论需结合假设检验、效应量与置信区间解读，并关注 `sensitivity_analysis` 的稳健性提示。

## 版本

当前版本 **1.4.0**，变更见 [`CHANGELOG.md`](CHANGELOG.md)。许可：MIT，见 [`LICENSE`](LICENSE)。
