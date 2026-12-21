# 最小调用示例（示意，非正式案例结果）

本目录是 **示意示例**：数据为合成的玩具数据，仅用于演示接口与完整流程，
**不是**任何正式案例的答案或金标准。所有结果文件均在 `_note` 字段标明"示意"。

| 文件 | 说明 |
|-|-|
| `toy_groups.csv` | 合成玩具数据：3 组（control/low_dose/high_dose）× 约 12 行，含 1 个缺失与重复行；用于分组比较示例 |
| `example_case.json` | 分组比较示例 `case.json`（`group_column=group`、`target_column=biomarker_ng_ml`） |
| `example_result.json` | 由 `run_case.py` 实际运行生成的分组比较示意 `result.json` |
| `toy_regression.csv` | 合成玩具回归数据（x1/x2 -> y，30 行） |
| `regression_case.json` | 回归示例 `case.json`（`type=regression`，`y=y`，`x=[x1,x2]`） |
| `example_regression_result.json` | 由 `run_case.py` 生成的回归示意 `result.json`（OLS 系数、R²、残差诊断、VIF） |
| `make_sqlite_example.py` | 由 `toy_groups.csv` 生成示例 SQLite 数据库 `toy.sqlite` 的脚本（二进制数据库不随提交包分发） |
| `sqlite_case.json` | SQLite 示例 `case.json`（表 `measurements`，字段 `group_name` / `biomarker_ng_ml`） |
| `example_sqlite_result.json` | 由 `run_case.py` 在示例 SQLite 上生成的示意 `result.json` |
| `toy_paired.csv` | 合成配对玩具数据：12 名受试者 × pre/post（长表：subject、condition、score） |
| `paired_case.json` | 配对设计示例 `case.json`（`paired=true`、`subject_column=subject`、`group_column=condition`、`target_column=score`；英文任务） |
| `example_paired_result.json` | 配对 t / Wilcoxon 示意 `result.json`（配对差值正态性、d_z、配对差值 CI、3 个敏感性变体） |
| `toy_chisq.csv` | 合成 2×2 列联表玩具数据（group=control/treatment × outcome=yes/no，80 行） |
| `chi_square_case.json` | 卡方示例 `case.json`（`type=chi_square`、`group_column=group`、`target_column=outcome`；英文任务） |
| `example_chisq_result.json` | 卡方 / Fisher 示意 `result.json`（期望频数、Cramér's V、OR + CI、列联图） |

## 调用方式

```bash
# 1) 分组比较（3 组）
python references/run_case.py --case examples/example_case.json --out out/

# 2) 回归（OLS）
python references/run_case.py --case examples/regression_case.json --out out/

# 3) SQLite：先生成示例数据库，再运行
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/

# 4) 配对设计（长表 + subject）
python references/run_case.py --case examples/paired_case.json --out out/

# 5) 卡方 / Fisher（2×2 列联表）
python references/run_case.py --case examples/chi_square_case.json --out out/
```

也可以显式覆盖列（不依赖 case.json 的 analysis 配置）：

```bash
python references/run_case.py --case examples/example_case.json \
  --group-col group --target-col biomarker_ng_ml --out out/
python references/run_case.py --case examples/regression_case.json \
  --y-col y --x-cols x1,x2 --interactions x1*x2 --out out/
python references/run_case.py --case examples/paired_case.json \
  --paired --subject-col subject --group-col condition --target-col score --out out/
python references/run_case.py --case examples/example_case.json --analysis descriptive --out out/
```

## 示意输出包含

`result.json`（`status`、`language`、`data_quality`+`change_log`、`descriptive`、`data_dictionary`、
`assumptions`、`inference`+后验/回归诊断/HC3/影响点、`effect_sizes.primary/all`、`confidence_intervals`、
`interpretation`、`analysis_sample`、`sensitivity_analysis`、`charts`+`charts_detail`、
`reproducibility`、`evidence`、`warnings`、`needs_human_review`、`needs_unit_confirmation`、
`decision_trace`、`contract_check`、`consistency_checks`）、`result_summary.json`、
`report.md`（按 `language` 渲染的中/英报告）、`cleaned_data.csv`、`raw_snapshot.csv`、
`data_dictionary.md`、`environment.json`、`reproduce.py`、PNG 图、`run.log`。

单独使用：

```bash
python references/audit_result.py out/result.json        # 18 项一致性自审（fail 退出码 1）
python references/render_report.py out/result.json       # 重新渲染 report.md（中/英）
python out/reproduce.py --check                          # 重跑并比对核心数值字段
python benchmark/compare_baseline.py                     # 误用基线 vs Skill 流程对照演示
```

> 示意结果中的 `reproducibility.packages` 与 `input.path` 来自生成时的本机环境，仅用于说明字段结构；
> 换环境运行时以实际版本与路径为准（由 `record_environment()` 记录）。PNG 图、`report.md` 与
> `.sqlite` 数据库属运行产物或二进制文件，未放入纯文本提交包，运行时按上述命令现生成。
