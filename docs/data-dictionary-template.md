# 数据字典模板

分析前先把数据字典补齐（可复制到 `/app/output/data_dictionary.md` 或 case.json 的 `units` 字段）。
单位、缺失编码与允许范围不明确时，结果里的数值不能直接用于结论。

## 表信息

| 项 | 内容 |
|-|-|
| 数据源 | CSV / TSV / Excel / SQLite（表名：______） |
| 采集时间 | ______ |
| 样本单位 | 患者 / 样本 / 批次 / 其他：______ |
| 主键列 | ______ |
| 行数 / 列数 | ______ / ______ |

## 字段定义

| 列名 | 含义 | 类型 | 单位 | 允许范围 / 取值集合 | 缺失编码 | 备注 |
|-|-|-|-|-|-|-|
| id | 样本编号 | 整数 | — | 唯一 | 无 | 主键 |
| group | 分组 | 分类 | — | control / treatment | 无 | 随机分组 |
| age | 年龄 | 连续 | 岁 | 0–120 | 无 | |
| biomarker | 生物标志物浓度 | 连续 | ng/mL | >0 | -999 表示未测 | 单位不可混用 |
| outcome | 结局指标 | 连续 | — | 实数 | NA | |

## 单位与量纲检查

- 同一列是否混用多个单位（如 μg/mL 与 mg/L）？如是，先统一换算并记录 `change_log`。
- 是否存在单位列（`unit`/`units`）？`run_case.py` 会检测并在 `decision_trace` 记录其取值。
- `run_case.py` 会从原始 JSON 的 `units`、列名括号（如 `strength (MPa)`）与任务文本推断单位，写入 `data_dictionary[col].unit` 与 `unit_confirmed`；推断不出的数值列列入 `result.json.needs_unit_confirmation`，不硬算。
- 数值列的 `-999/-9999/999/9999/99999` 是否为缺失编码？确认后通过
  `--numeric-sentinels -999` 显式转换；任务文本明确说明缺失编码时 `run_case.py` 会自动转换并记账（`data_quality.task_driven_cleaning`）。
- 百分比是否统一为 0–1 还是 0–100？在 dictionary 中写明口径。

## 缺失与重复约定

| 情形 | 约定 | 记录位置 |
|-|-|-|
| 缺失编码 | 字符串缺失词自动归一为 NaN；数值哨兵需显式确认，或任务文本明确要求时自动转换 | `data_quality.missing` / `task_driven_cleaning` |
| 重复行 | 无样本 ID 时不自动删除，仅报告；有 ID 时用 `--drop-duplicates-keys`；任务明确要求去重时自动删除（`drop_exact_duplicates`）并记账 | `change_log` |
| 异常值 | 默认只标记；处理需显式 `--outlier-action` | `change_log` |
| 插补 | 需显式 `--impute`，并写入 `change_log`；主结果另给敏感性分析 | `change_log` / `sensitivity_analysis` |
