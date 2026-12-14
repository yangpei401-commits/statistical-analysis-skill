# 统计分析与结果解读：科研数据分析 Skill

## 好任务

科研人员拿到手的通常不是干净表格，而是带缺失值、异常值、重复记录、单位口径不明的实验记录、临床随访表、组学结果、问卷导出或数据库查询结果。真实问题很具体：两组有没有差异、差异多大、结论多确定、能不能写进报告。

现有 Agent 或统计工具几分钟就能算出一串数字，问题出在数字之外：缺失值被当 0 参与计算；异常值未经识别就进入均值；重复记录不去重使样本量虚增；三组数据被塞进两样本 t 检验；正态性与方差齐性从不检验；报告只有 p 值、没有效应量与置信区间；p=0.04 被写成"证明有效"；多重比较不校正；代码换环境就因包版本不同报错；数据库字段单位是 μg 还是 mg、是字符串还是数值全程没人交代。结果是边界不清、过程不可复核、关键证据缺失，数字很难真正进入科研流程。

本 Skill 聚焦描述统计、推断统计、效应量、置信区间与结果解释，把一个真实、高频、可检查的科研数据分析任务，做成 Agent 可复跑的规范流程：明确输入、输出、完成标准、适用边界与不适用情况。

## 好作品

**入口**：`SKILL.md`（YAML frontmatter 声明 `name` 与 `description`，描述含中英文触发词）。

**依赖资源**：
- `references/stats_toolkit.py` —— 可直接 `import` 的 Python 统计引擎：读取（CSV/TSV/Excel/SQLite/case.json）、清洗（缺失哨兵含数值列候选、异常值默认 flag-only、重复记录区分"重复录入/独立观测"并记账）、描述统计、假设检验（Shapiro / D'Agostino K² / Levene / Bartlett）、推断检验（Student t、Welch t、配对 t、Mann-Whitney U、Wilcoxon 符号秩、单因素 ANOVA、Kruskal-Wallis、Friedman、重复测量 ANOVA、卡方、Fisher 精确、OR+CI）、多重比较校正（Bonferroni / Holm / BH-FDR）、相关（按正态性自动选 Pearson/Spearman）、效应量（Cohen's d / Hedges' g / d_z / η² / ω² / 秩双列相关 / Cramér's V）、置信区间（均值、均值差、配对差值、Cohen's d bootstrap、Fisher z、Wilson、通用 bootstrap）、绘图（小提琴+散点+95% CI、直方图+KDE、散点+回归线）、`load_case` / `ensure_contract_fields` / `build_result`。依赖 numpy/scipy/pandas/statsmodels/matplotlib；缺包时对不可用方法返回 `{"error":...}` 并如实记录。
- `references/run_case.py` —— 一键入口：读 `case.json` → 清洗 → 描述 → 假设检验 → 方法选择 → 效应量/CI → 图 → `result.json`（自动推断的列/类型在 `decision_trace` 与 `needs_human_review` 标注）。
- `references/output-schema.md` —— `result.json` 完整字段定义与示意示例。
- `examples/` —— 最小调用示例（合成玩具数据 `toy_groups.csv`、`example_case.json`、示意输出 `example_result.json`、`README.md`），全部标明为示意，非正式案例结果。

**关键流程**（详见 SKILL.md）：
1. 读 `/input/case.json` 与 `task.md`，取 `case_id` 与 `output_contract`；
2. 数据字典与字段语义（类型、单位、缺失编码、主键）；
3. 清洗：缺失/异常/重复，每步写 `change_log`，绝不静默；
4. 描述统计（n、中心、离散、分位、分布形态，注明口径与单位）；
5. 研究设计与假设检验（独立/配对、两组/多组、正态性、方差齐性）；
6. 按决策表选方法（默认 Welch t；多组用 ANOVA/Kruskal-Wallis + 后验）；
7. 多重比较校正（Bonferroni/Holm/BH-FDR）；
8. 效应量 + 方向 + 95% CI；
9. 图表（分布/比较/关系，误差棒用 95% CI 而非 SE，小样本画散点）；
10. 结果解释（区分统计显著与实际意义，写限制与人工确认项）；
11. 可复现性（种子、包版本、脚本、日志、中间产物）；
12. 数据库字段（`PRAGMA table_info`、类型/单位/NULL/确切 SQL）；
13. 输出 `/app/output/result.json`（含 `case_id` + 契约全部字段 + `status` + `uncertainty` + `change_log`）。

**适用条件**：连续或分类结果变量、两组/多组/配对/相关/回归的科研数据分析；CSV/TSV/Excel/SQLite 数据源。

**不适用**：实验方案设计、样本量估算（a priori power）、论文写作本身——这些不重复计入本课题；本 Skill 也不替代领域专家的最小重要差值（MCID）判断。

**异常处理**：样本量不足、组内方差为零、缺失比例过高、假设不成立、字段单位不明、数据库连接失败等情况均有明确处置，见 SKILL.md「异常处理矩阵」。

## 好效果

**方法增益**（相对"裸 Agent/通用脚本"的常见失败模式）：

| 常见失败 | 本 Skill 的纠正 |
|-|-|
| 缺失值当 0 / 静默删行 | 先归一化、逐列计数（含数值哨兵候选）、三选一处理 + `change_log` |
| 异常值直接进均值 | IQR/MAD 稳健识别，默认只标记不修改；动作显式记录 |
| 重复记录虚增 n（或误删合法重复） | 完全重复 + 主键重复检测；区分"重复录入/独立观测"，无 ID 只报告不删 |
| 三组塞进 t 检验 | 决策表强制 ANOVA/Kruskal-Wallis + 后验校正 |
| 不检验正态性/方差齐性 | 先 Shapiro/Levene，证据写进 `assumptions` |
| 只有 p 值 | 强制效应量 + 方向 + 95% CI |
| p=0.04 写成"证明有效" | 解释模板区分显著 vs 意义 |
| 多重比较不校正 | Bonferroni/Holm/BH-FDR + 报告校正后 p |
| 换环境报错 | 种子 + 包版本 + 脚本 + 日志落盘 |

**自检证据**（本地核验，非正式案例答案）：在公开 UCI 数据上跑通完整流程——Iris 三组 ANOVA F=47.4, p<0.001, ω²=0.38（大效应），Tukey 后验全部显著；Wine 三组 ANOVA F=135.1, ω²=0.60；Concrete 多元回归 R²≈0.62、年龄系数 95% CI≈[0.104, 0.125]，与已知基准一致；合成脏数据（缺失/数值哨兵 -999/异常/重复）上，`detect_missing` 能报数值哨兵候选、`detect_outliers` 对含缺失列不报错、`clean_table` 默认只标记/报告并完整写入 `change_log`，显式 `outlier_action="winsorize"`/`drop_exact_duplicates=True` 时才修改；配对 t/Wilcoxon/卡方/Fisher/OR/Friedman/Holm/BH 校正均已用合成数据验证。

**增益可验证性**：平台以相同案例、相同任务、相同工具权限对照"不加载 Skill vs 加载 Skill"的原始输出；本 Skill 的所有结论都绑定到可定位的来源（文件/列/SQL/代码行），可直接复核。

## 最小调用示例（示意输出，非正式案例结果）

`examples/` 提供了一组可直接运行的示例：

- 输入：`examples/toy_groups.csv`（合成玩具数据，3 组 × 约 12 行，含 1 个缺失值与重复行）+ `examples/example_case.json`（指定 `case_id`、`group_column=group`、`target_column=biomarker_ng_ml` 与 `output_contract`）；
- 调用：

```bash
python references/run_case.py --case examples/example_case.json --out out/
```

- 示意输出：`examples/example_result.json`（由上述命令实际生成，文件内 `_note` 标明"示意/合成玩具数据，非正式案例结果"）：清洗报告 → 描述统计 → Shapiro 三组正态 + Levene 方差齐 → 单因素 ANOVA + Tukey HSD → ω²≈0.92 → 各组均值 95% CI → 小提琴+散点图 → `result.json`（含 `case_id`、`contract_check: present=true`、`decision_trace`）。

Agent 在正式案例中加载本 Skill 后的等价流程：

```text
1. 读 case.json → case_id、output_contract
2. 读数据字典 → 单位/类型/缺失编码
3. 清洗 → detect_missing / detect_outliers / detect_duplicates + clean_table → change_log
4. 描述 → n/均值/标准差/中位数/分位/偏度/峰度
5. 假设 → Shapiro(D'Agostino K²) + Levene + 设计结构
6. 方法 → 按决策表选择（Welch t / 配对 t / Mann-Whitney / ANOVA / Kruskal-Wallis / 相关 / 卡方…）
7. 效应量 + 方向 + 95% CI；≥3 组做多重比较校正
8. 图 → 按图表选择表保存 PNG
9. 解释 → 区分统计显著与实际意义，写限制与人工确认项
10. 输出 → /app/output/result.json（case_id + 契约字段 + status + uncertainty + change_log）+ 脚本 + 图 + 日志
```
