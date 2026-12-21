# 统计方法说明（方法与假设）

本文档说明 Skill 内 `references/stats_toolkit.py` 所选方法的适用条件、计算口径与对应函数，
供复核与审稿时查阅。标准方法学依据：Shapiro & Wilk (1965)、Welch (1947)、Holm (1979)、
Benjamini & Hochberg (1995)、Durbin & Watson (1951)、Breusch & Pagan (1979)、
Cohen (1988)、Tukey (1949)、Dunn (1964) 等教科书级文献。

## 1. 方法选择决策表

| 设计 | 假设成立 | 方法 | 效应量 | 函数 |
|-|-|-|-|-|
| 两独立组，连续 | 正态 + 方差齐 | Student t | Cohen's d（Hedges g） | `student_ttest` / `cohens_d` |
| 两独立组，连续 | 正态，方差齐未知/不齐 | Welch t（默认推荐） | Cohen's d | `welch_ttest` |
| 两独立组，连续 | 非正态 / 小样本有离群 | Mann-Whitney U | 秩双列相关 r | `mannwhitney` / `rank_biserial` |
| 两配对组，连续 | 差值正态 | 配对 t | Cohen's d_z | `paired_ttest` / `cohens_dz_paired` |
| 两配对组，连续 | 差值非正态 | Wilcoxon 符号秩 | 秩双列相关 | `wilcoxon` |
| 多组独立，连续 | 正态 + 方差齐 | 单因素 ANOVA + Tukey HSD | ω²（主）/ η² | `oneway_anova` / `posthoc_tukey` / `omega_squared` |
| 多组独立，连续 | 非正态 / 方差不齐 | Kruskal-Wallis + Dunn(Holm) | ε²（主）/ ω²（参考） | `kruskal_wallis` / `posthoc_dunn` / `epsilon_squared` |
| 多组重复测量 | 球形性满足 | 重复测量 ANOVA + Greenhouse-Geisser | η² | `repeated_measures_anova` |
| 多组重复测量 | 非正态/球形性不满足 | Friedman | — | `friedman_test` |
| 多组重复测量（长表，2 条件 + subject） | 差值正态 | 配对 t（按 subject 配对） | d_z | `paired_ttest` / `cohens_dz_paired` |
| 多组重复测量（长表，2 条件 + subject） | 差值非正态 | Wilcoxon 符号秩 | 秩效应量（近似） | `wilcoxon` / `rank_biserial` |
| 仅描述/数据质量 | — | 不做推断检验 | — | `descriptive` |
| 连续-连续 | 双变量近似正态 | Pearson r（Fisher z CI） | r | `correlation(method="auto")` |
| 连续/有序 | 非正态 | Spearman ρ / Kendall τ | ρ/τ | `correlation` |
| 分类-分类 | 期望频数 ≥5（或非 2×2） | 卡方 + Cramér's V | Cramér's V | `chi_square` / `cramers_v` |
| 分类-分类 | 2×2 且任一期望频数 <5 | Fisher 精确 + OR CI（附卡方对照） | OR / Cramér's V | `fisher_exact` / `odds_ratio_with_ci` |
| 连续结果 + 多预测 | 线性/独立/同方差 | OLS 多元回归 | R²/调整 R² | `linear_regression` |

## 2. 假设检验（前置检查）

- **正态性**：n<3 → `n_too_small`（不检验）；3≤n≤5000 → Shapiro-Wilk；
  n>5000 → D'Agostino K²（Shapiro 在大样本对微小偏离过于敏感）。同时报告偏度/峰度。
- **方差齐性**：Levene（默认，稳健）；Bartlett 仅在正态性成立时有意义，结果带
  `valid_only_if_normal` 标记。
- **零方差组**：参数检验/标准化效应量无定义；效应量返回 `null` 并附 `note`，
  结果标 `partial`，不产生 NaN JSON。
- 小样本（某组 n<5）：结果标 `partial` 并提示仅作描述参考。

## 3. 多重比较校正

- Bonferroni（FWER，最保守）、Holm（FWER，逐步改进）、Benjamini-Hochberg（FDR）。
- 多组（k≥3）显著后：Tukey HSD（参数）或 Dunn（非参数，Holm 校正）。
  后验 `pairs` 同时给 `p_raw` 与 `p_adjusted`，不"换方法凑显著"。
- 审计项 `multiple_comparison_correction`：k>2 时若后验无校正方法则 fail。

## 4. 效应量口径

| 效应量 | 定义 | 分级（小/中/大） |
|-|-|-|
| Cohen's d | (m1−m2)/s_pooled，s_pooled=√[(n1−1)s1²+(n2−1)s2²]/(n1+n2−2) | 0.2 / 0.5 / 0.8 |
| Hedges' g | d × J，J≈1−3/(4(n1+n2)−9)（小样本校正） | 同上 |
| d_z | 配对差值均值 / 差值标准差 | 同上 |
| η² | SSB/SST | 0.01 / 0.06 / 0.14 |
| ω² | (SSB−(k−1)MSW)/(SST+MSW)（偏差小，推荐） | 同上 |
| ε² | 秩检验效应量（Kruskal-Wallis），(H−k+1)/(n−k) | 0.01 / 0.06 / 0.14（近似参考） |
| 秩双列相关 r | 2U/(n1·n2)−1；正值表示 a 组倾向更大 | 0.1 / 0.3 / 0.5 |
| Cramér's V | √(χ²/(n·min(r−1,c−1))) | 依自由度参考 |

效应量必须带**方向**与**95% CI**（两独立组 Cohen's d 用 bootstrap 百分位区间；
ANOVA ω² 用 bootstrap；回归用系数 t 区间）。零方差时返回 `null` + `note`。

## 5. 置信区间

- 均值：t 区间；均值差：Welch t 区间；配对差值：配对 t 区间；
  相关：Fisher z 变换（Spearman/Kendall 近似）；比例：Wilson；
  bootstrap 百分位（中位数、Cohen's d、ω²，固定 seed）。
- 解释：区间是**参数估计**的区间（重复抽样下约 95% 覆盖真实参数），不是个体取值范围。

## 6. 回归（OLS）

- 列表删缺失（报告 `n_records`/`n_used`/`n_dropped_missing`），分类预测变量 one-hot（drop_first）。
- 输出：系数/SE/t/p/95% CI、标准化系数 `std_coef`（= coef × SD_x / SD_y）、R²、调整 R²、整体 F 检验、`vif`、`residual_tests`。
- 残差诊断：Shapiro（残差正态）、Durbin-Watson（≈2 无自相关；<1 或 >3 警示）、
  Breusch-Pagan（p<α 提示异方差 → 参考 HC3 稳健标准误）。
- 稳健推断：`robust_hc3`（HC3 异方差一致标准误、t、p 与 95% CI；异方差或异常值存在时优先参考）；`influence`（最大 Cook D、阈值 4/n、高影响点数、Top5 含杠杆与学生化残差）；`condition_number`（设计矩阵条件数，>30 提示共线性/量纲问题）；交互项 `interactions=["x1*x2"]` 生成 `x1:x2` 乘积项。
- VIF >10 严重共线性，>5 需关注。
- 诊断图：`regression_diagnostics.png`（残差 vs 拟合、Normal Q-Q）。

## 6b. 配对设计与分类关联

- **配对设计**（同受试者两条件/前后测）：提供 `subject` 列时按受试者做宽表配对，只保留两个条件都有的完整配对（`analysis_sample.n_pairs`）；未提供 ID 时按两组原始顺序配对并在 `warnings`/`needs_human_review` 说明配对关系为假定。先对配对差值做 Shapiro-Wilk：正态 → 配对 t + d_z + 配对差值均值 CI；否则 Wilcoxon 符号秩 + 秩效应量近似 + 差值中位数 bootstrap CI。绘图为配对连线图 + 差值分布图。
- **分类关联**：先看列联表与期望频数（`assumptions.expected_frequencies`）。非 2×2 或期望频数 ≥5 → 卡方检验 + Cramér's V；2×2 且任一期望频数 <5 → Fisher 精确检验 + OR 及 95% CI（附卡方对照）。Cramér's V = √(χ²/(n·min(r−1,c−1)))，0 无关联、1 完全关联；OR 的方向由 2×2 表行列顺序决定，解释时需对照 `input`/schema。卡方/Fisher 只说明关联，不说明方向或因果。
- **仅描述统计**（`descriptive`）：用于"描述数据/检查质量/清洗"类任务，输出数据质量、描述统计与频数/分布图，`inference.test="descriptive statistics (no inferential test)"`，不强行做检验；自审对效应量/CI/校正/敏感性项给 `na`。

## 7. 敏感性分析

主分析口径之外，对常见数据处置重算并报告是否稳健：

- 分组比较：删除完全重复行；按组 1.5×IQR 缩尾；按组剔除 1.5×IQR 外极端值。
- 配对：删除完全相同的配对；配对差值 1.5×IQR 缩尾；剔除差值 1.5×IQR 外配对。
- 卡方：删除完全重复行后重算；2×2 表以 Fisher 精确检验作对照。
- 相关：删除完全重复行；两变量各自缩尾；改用另一种相关方法（Pearson↔Spearman）。
- 回归：删除完全重复行；y 缩尾；剔除 y 的极端值。
- 仅描述统计：不做敏感性分析（`sensitivity_analysis={}`）。
- 输出 `sensitivity_analysis.variants`（每个变体的 n、统计量、p、效应量、显著性）、
  `robust`（显著性与方向是否一致）与 `effect_range`。
- 结论：`robust=false` 时写入 `warnings` 与 `needs_human_review`，提示谨慎报告。

## 8. 一致性自审（`audit_result`）

`result.json` 交付前自动运行，结果写入 `consistency_checks`：

| 检查 id | 内容 | 级别 |
|-|-|-|
| `case_id_present` | 含 case_id | fail |
| `json_finite` | 无 NaN/Infinity | fail |
| `test_reported` | 报告了检验方法 | warn |
| `effect_size_reported` | 报告主效应量 | warn |
| `confidence_interval_reported` | 报告置信区间 | warn |
| `p_ci_consistency` | p<α 与 (1−α) CI 不含 0 一致（t 检验/相关） | warn |
| `multiple_comparison_correction` | k>2 时后验做了多重校正 | fail |
| `assumptions_checked` | 参数检验前报告正态性/方差齐性 | fail |
| `test_design_match` | 未用两样本 t 检验比较 >2 组 | fail |
| `sample_accounting` | n_used + n_excluded = n_total | fail |
| `cleaning_logged` | 缺失/重复/异常有记录 | warn |
| `change_log_accounting` | n_before − n_after = n_removed_total | fail |
| `sensitivity_checked` | 做了敏感性分析 | warn/na |
| `contract_fields` | output_contract 字段齐全 | fail |
| `effect_size_range` | 效应量取值域：r/R²/ω²/η²/ε²/Cramér's V ∈ [0,1]；相关系数/秩双列相关 ∈ [−1,1] | fail |
| `regression_ci_consistency` | 回归系数落在 95% CI 内，且 p<α 与 CI 不含 0 一致 | warn |
| `posthoc_p_consistent` | 后验校正后 p 不小于原始 p（校正不制造显著性） | warn |
| `interpretation_present` | 含结果解读文本 | warn |

设计豁免：`descriptive` 不要求效应量、CI、多重校正、敏感性；`chi_square` 不要求多重校正/参数假设检查（但要求期望频数记录在 `assumptions.expected_frequencies`）。`n_fail>0` 时 `run_case.py` 把 `status` 降为 `partial`。

命令行：`python references/audit_result.py out/result.json`（fail 时退出码 1）。

## 9. 本 Skill 不覆盖的方法

贝叶斯模型、混合效应/多层模型、生存分析（Cox/Kaplan-Meier）、倾向得分匹配、
缺失值多重插补（MICE）、测量一致性（ICC/Bland-Altman）、功效分析与样本量估算。
遇到这些需求应明确说明超出范围并请求领域统计学家。
