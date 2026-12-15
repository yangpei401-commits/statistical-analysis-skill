# 对照演示：常见误用基线 vs Skill 流程（合成示意数据）

> **示例说明**：数据由 `benchmark/compare_baseline.py` 用固定种子合成（3 组 × 36 行 + 注入缺失/重复/极端值），用于演示方法差异；naive baseline 是常见误用的示例实现，**不是**真实 Agent 输出；本文件为示意演示，**非**正式案例结果或官方评分。

- 数据规模：112 行 × 3 列；分组 A/B/C，真实均值约 10.0 / 10.6 / 13.5（SD≈1.5）
- 注入问题：缺失 9 格、完全重复 8 行、极端值 3 个（IQR 规则）

## 1. 两种做法的关键差异

| 维度 | naive baseline（常见误用） | Skill 流程 |
|-|-|-|
| 缺失值 | 缺失当 0 填充（9 格） | 先检测并报告（9 格），分析时成对排除并记入 analysis_sample（n_used=103） |
| 重复行 | 未检查（n=112，虚增） | 检测到 8 行完全重复（额外 4 行），默认仅报告；敏感性分析给出删除重复后 p=3.46e-10 |
| 异常值 | 未检查，直接进入均值/t 检验 | 逐组 IQR 识别 3 个极端值，默认只标记并写入 change_log/敏感性分析 |
| 假设检验 | 不做正态性/方差齐性 | Shapiro/Levene 结论：正态=False，方差齐=True |
| 方法选择 | 3 次两两 t 检验（未校正） | Kruskal-Wallis H（按假设自动选择）+ 后验（Dunn (via Mann-Whitney + Holm)） |
| 多重比较 | 无校正 | 后验校正后 p（Tukey/Dunn-Holm） |
| 效应量/CI | 无 | epsilon_squared=0.4392；组均值 95% CI 见 result |
| 质量门禁/证据 | 无 | consistency_checks: pass（pass=11, warn=0, fail=0）；change_log/evidence/decision_trace |

## 2. naive baseline 的两两 t 检验（未校正）

| 组对 | 原始 p | 未校正即称显著 |
|-|-|-|
| A vs B | 0.335 | False |
| A vs C | 0.001902 | True |
| B vs C | 0.01492 | True |

## 3. Skill 流程：总体检验与校正后验

- 方法：Kruskal-Wallis H；统计量=44.8；p=1.87e-10；效应量 epsilon_squared=0.4392

| 后验（Dunn (via Mann-Whitney + Holm)） | p_raw | p_adjusted | 显著（p<0.05） |
|-|-|-|-|
| A vs B | 0.2277 | 0.2277 | False |
| A vs C | 3.77e-09 | 1.13e-08 | True |
| B vs C | 2.65e-08 | 5.3e-08 | True |

## 4. 复现

```bash
python benchmark/compare_baseline.py            # 重新生成本文件
python references/run_case.py --case <case.json> --out out/   # 完整 result.json + report.md
```

真实流程的完整输出示例见 `examples/`（合成玩具数据）与 `references/output-schema.md`。