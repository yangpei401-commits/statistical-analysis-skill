# 最小调用示例（示意，非正式案例结果）

本目录是 **示意示例**：数据为合成的玩具数据，仅用于演示接口与完整流程，
**不是**任何正式案例的答案或金标准。

| 文件 | 说明 |
|-|-|
| `toy_groups.csv` | 合成玩具数据：3 组（control/low_dose/high_dose）× 约 12 行，含 1 个缺失值与重复行 |
| `example_case.json` | 示例 `case.json`：`case_id`、`task`、`data_file`、`analysis`（分组列/结果列）、`output_contract` |
| `example_result.json` | 由 `run_case.py` 实际运行生成的示意 `result.json`（含 `_note` 标注） |

## 调用方式

```bash
python references/run_case.py --case examples/example_case.json --out out/
```

或显式指定列（不使用 case.json 的 analysis 配置）：

```bash
python references/run_case.py --case examples/example_case.json \
  --group-col group --target-col biomarker_ng_ml --out out/
```

## 示意输出包含

`result.json`（`status`、`data_quality`+`change_log`、`descriptive`、`assumptions`、
`inference`+后验、`effect_sizes`、`confidence_intervals`、`interpretation`、`charts`、
`reproducibility`、`warnings`、`needs_human_review`、`decision_trace`、`contract_check`）、
`cleaned_data.csv`、`group_comparison.png`、`run.log`。

> `example_result.json` 中的 `reproducibility.packages` 与路径来自生成时的本机环境，
> 仅用于说明字段结构；换环境运行时以实际版本为准（由 `record_environment()` 记录）。
