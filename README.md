# statistical-analysis — 统计分析与结果解读 Skill

面向科研数据分析的 Agent Skill：把带缺失值、异常值、重复记录、单位口径不明的数据，按正确的统计假设与方法处理到"可以统计"的状态，产出**可复算、可读懂**的 `result.json`。

对应题目：Agentic Science Playground `challenge-c0e1e220`（统计分析与结果解读）。

## 目录结构

| 路径 | 内容 |
|-|-|
| `SKILL.md` | Skill 入口：触发条件、硬性规则、七类情形索引、13 步标准工作流、方法决策表、异常处理矩阵、提交前自查清单 |
| `SUBMISSION.md` | 提交说明：好任务 / 好作品 / 好效果 + 最小调用示例 |
| `references/stats_toolkit.py` | 可 `import` 的统计引擎（读取/清洗/描述/假设检验/推断/回归/效应量/CI/绘图/契约校验） |
| `references/run_case.py` | 一键入口：读 `case.json` → 标准流程 → `result.json`（含 evidence、decision_trace） |
| `references/output-schema.md` | `result.json` 字段定义与示意 |
| `examples/` | 最小调用示例（合成玩具数据 + 示意输出，**非正式案例结果**）：分组比较、回归、SQLite |
| `tests/test_stats_toolkit.py` | 自包含单元测试（仅合成数据） |
| `GITHUB_URL.txt` | 本题要求的 GitHub 公开链接（提交目录根路径） |
| `CHANGELOG.md` | 版本与变更记录 |
| `LICENSE` | MIT |

## 快速开始

依赖：Python ≥ 3.10，`numpy`、`scipy`、`pandas`、`statsmodels`、`matplotlib`。

```bash
# 作为库使用
import sys; sys.path.insert(0, "<this-dir>/references")
import stats_toolkit as st
env = st.record_environment(seed=0)
df = st.load_table("data.csv")
print(st.detect_missing(df)); print(st.describe(df))

# 一键运行（分组比较 / 相关 / 回归 / SQLite 均可）
python references/run_case.py --case /input/case.json --input-dir /input --out /app/output
```

示例：

```bash
python references/run_case.py --case examples/example_case.json --out out/
python references/run_case.py --case examples/regression_case.json --out out/
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
```

单元测试：

```bash
python -m unittest discover -s tests -v
```

## 适用边界

- **适用**：连续/分类结果变量的两组/多组比较、配对/独立设计、相关、OLS 回归、列联表、SQLite/CSV/TSV/Excel 数据源。
- **不适用**：实验方案设计、样本量估算（a priori power）、论文写作本身；本 Skill 不替代领域专家的最小重要差值（MCID）判断。
- 统计不显著不等于"证明无差异"；相关不等于因果；所有结论需结合假设检验与效应量/置信区间解读。

## 版本

当前版本 **1.2.0**，变更见 [`CHANGELOG.md`](CHANGELOG.md)。许可：MIT，见 [`LICENSE`](LICENSE)。
