# 常见统计误用速查表

题目强调"能否帮助其他科研人员避免同类误用"。本表列出科研数据分析里高频的错误做法、
本 Skill 的纠正方式，以及对应的工具函数或自审项（`consistency_checks`）。

| # | 常见误用 | 后果 | 本 Skill 的纠正 | 对应工具 / 审计项 |
|-|-|-|-|-|
| 1 | 缺失值当 0 参与计算 | 均值/方差被拉低或抬高 | 缺失检测（含 `-999/999` 等数值哨兵候选）→ 显式策略 → `change_log` | `detect_missing` / `clean_table` / `cleaning_logged` |
| 2 | 静默删行或静默插补 | n 与结果不可复算 | 排除/插补逐条记账，`analysis_sample` 给 n_total→n_used→n_excluded | `analysis_sample` / `sample_accounting` |
| 3 | 重复记录虚增 n | 显著性被高估 | 完全重复/主键重复检测；区分"重复录入/独立观测"；默认只报告，敏感性分析给去重后结果 | `detect_duplicates` / `sensitivity_analysis` |
| 4 | 异常值直接进入均值/t 检验 | 均值与方差被极端值主导 | IQR/MAD 稳健识别，默认只标记；敏感性分析对比缩尾/剔除 | `detect_outliers` / `sensitivity_analysis` |
| 5 | 三组数据做两样本 t 检验 | 族错误率膨胀、结论错误 | 决策表强制 ANOVA / Kruskal-Wallis + 校正后验 | `test_design_match` / `multiple_comparison_correction` |
| 6 | 不做正态性/方差齐性直接上参数检验 | 假设不成立时 p 失真 | 先 Shapiro（n≤5000）/D'Agostino（n>5000）与 Levene，写入 `assumptions` | `assumptions_checked` |
| 7 | 只报 p 值、不报效应量与 CI | 无法判断实际意义与精度 | 强制 `effect_sizes.primary`（含方向/解释）+ `confidence_intervals` | `effect_size_reported` / `confidence_interval_reported` |
| 8 | p=0.04 写成"证明有效" | 把统计显著等同于实际意义 | 解释模板区分统计显著与临床/实际意义，提示 MCID | `interpretation` 模板 |
| 9 | 统计不显著写成"证明无差异" | 把"未检出"当"不存在" | 写明"不排除真实差异（样本量/区间宽度）" | `interpretation` / `uncertainty` |
| 10 | 多重比较不校正 | 假阳性膨胀 | Bonferroni/Holm/BH-FDR；后验报告校正后 p | `adjust_pvalues` / `multiple_comparison_correction` |
| 11 | 反复换检验方法"凑显著" | 选择偏倚 | 方法选择先于检验、写入 `decision_trace`；敏感性分析用另一方法作对照而非替换主结论 | `decision_trace` / `sensitivity_analysis` |
| 12 | 回归只报 R² 与系数符号 | 忽略共线性/异方差/残差结构 | 系数 CI、R²/调整 R²、F、Shapiro/Durbin-Watson/Breusch-Pagan、VIF | `linear_regression` |
| 13 | 相关当因果 | 结论越界 | 相关解释固定写明"相关不等于因果" | `interpretation` |
| 14 | 零方差/极小样本仍套公式 | 除零、NaN、无意义检验 | 零方差效应量 `null`+note，n<5 标 `partial` 警告 | `cohens_d` / `warnings` |
| 15 | 95% CI 说成"95% 个体范围" | 误解区间含义 | `confidence_intervals.meaning` 写明参数估计区间 | `_ci_block` |
| 16 | p 值舍入成 0.0 / 输出 NaN JSON | 数值失真、解析失败 | 极小 p 用科学计数法；严格 JSON（NaN/inf→null） | `json_finite` / `write_result` |
| 17 | 单位/口径不明（μg vs mg、ng/mL） | 数值差 1000 倍 | 数据字典 + 单位列检测；`descriptive.unit` | `descriptive` / `input` |
| 18 | SQLite 多表取错表 / 忽略 NULL 语义 | 分析对象错误 | `PRAGMA table_info`、多表清单、任务词汇自动选表 + 警告、`table`/`sql` 显式指定（SQL 只读校验） | `sqlite_schema` / `run_case --table/--sql` |
| 19 | 2×2 表期望频数 <5 仍用卡方近似 / 卡方差值百分比当效应量 | p 值失真、关联大小无量化 | 2×2 且期望频数 <5 改 Fisher 精确 + OR 及 95% CI；其余卡方 + Cramér's V；记录 `expected_frequencies` | `chi_square` / `fisher_exact` / `odds_ratio_with_ci` |
| 20 | 配对数据当独立组 / 回归只报普通 SE 忽略异方差与影响点 | 检验效能与 p 值偏差、结论被个别点主导 | 按受试者配对 → 差值正态用配对 t（d_z + 差值 CI），否则 Wilcoxon；回归报告 HC3 稳健 SE、Cook 距离、条件数与标准化系数 | `paired` 分支 / `robust_hc3` / `influence` / `condition_number` |

## 使用建议

- 把本表作为**检查清单**：报告里每出现一种做法，确认对应纠正是已执行还是明确说明不适用。
- `result.json` 的 `consistency_checks` 自动检查其中可机检的 18 项（见
  `docs/statistical-methods.md` §8），`fail` 时结果降为 `partial` 并要求人工处理。
