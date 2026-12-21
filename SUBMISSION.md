# 统计分析与结果解读：科研数据分析 Skill

版本：2.0.0 · 代码仓库：https://github.com/yangpei401-commits/statistical-analysis-skill

## 好任务

科研人员拿到手的通常不是干净表格，而是带缺失值、异常值、重复记录、单位口径不明的实验记录、临床随访表、组学结果、问卷导出或数据库查询结果。真实问题很具体：两组有没有差异、差异多大、结论多确定、能不能写进报告。

现有 Agent 或统计工具几分钟就能算出一串数字，问题出在数字之外：缺失值被当 0 参与计算；异常值未经识别就进入均值；重复记录不去重使样本量虚增；三组数据被塞进两样本 t 检验；正态性与方差齐性从不检验；报告只有 p 值、没有效应量与置信区间；p=0.04 被写成"证明有效"；多重比较不校正；代码换环境就因包版本不同报错；数据库字段单位是 μg 还是 mg、是字符串还是数值全程没人交代。结果是边界不清、过程不可复核、关键证据缺失，数字很难真正进入科研流程。

本 Skill 聚焦描述统计、推断统计、效应量、置信区间与结果解释，把一个真实、高频、可检查的科研数据分析任务，做成 Agent 可复跑的规范流程：明确输入、输出、完成标准、适用边界与不适用情况。

## 好作品

**入口**：`SKILL.md`（YAML frontmatter 声明 `name` 与 `description`，描述含中英文触发词；v2.0 压缩为约 12 KB 的最短可执行路径：5 步入口、支持类型表、10 条硬性规则、七类情形索引、方法决策表、输出清单、异常处理速查、提交前自查清单、命令示例；详细口径下沉到 `references/` 与 `docs/`）。

**依赖资源**：
- `references/stats_toolkit.py` —— 可直接 `import` 的 Python 统计引擎：
  - 读取：CSV/TSV/Excel/SQLite/case.json；`sqlite_schema` / `query_sqlite`（PRAGMA、DDL、失败记录）
  - 清洗：缺失哨兵（字符串 + 数值列候选 `-999/-9999/999/9999/99999`、高缺失阈值标记）、异常值（IQR/MAD/z，默认 flag-only，可选 winsorize/drop/keep）、重复记录（区分"重复录入/独立观测"，默认只报告）、完整 `change_log`
  - 描述统计（n/缺失/均值/标准差/中位数/Q1/Q3/IQR/极值/偏度/峰度/单位）+ `data_dictionary`（列类型/角色/单位/示例值）+ `outlier_summary`（逐列 IQR 计数/比例/上下界）
  - 假设检验：Shapiro-Wilk（n>5000 用 D'Agostino K²）、Levene、Bartlett
  - 推断检验：Student t、Welch t、配对 t、Mann-Whitney U、Wilcoxon 符号秩、单因素 ANOVA、Kruskal-Wallis、Friedman、重复测量 ANOVA、卡方、Fisher 精确、OR+CI
  - 回归：OLS 多元线性回归（系数/SE/t/p/95% CI、标准化系数、R²、调整 R²、F 检验、Shapiro/Durbin-Watson/Breusch-Pagan 残差诊断、VIF、分类变量 one-hot、HC3 稳健标准误、Cook 距离/杠杆影响点、条件数、交互项 `x1*x2`）
  - 多重比较校正：Bonferroni / Holm / BH-FDR（与 statsmodels 对拍一致）
  - 相关：按正态性自动选 Pearson / Spearman / Kendall（含 Fisher z CI）
  - 效应量：Cohen's d / Hedges' g / d_z / η² / ω²（含 bootstrap CI）/ epsilon² / 秩双列相关 / Cramér's V；`interpret_effect_size` 分级
  - 置信区间：均值、均值差（Welch）、配对差值、Cohen's d bootstrap、Fisher z、Wilson、通用 bootstrap
  - 后验：Tukey HSD（结构化 pairs：mean_diff、p_adjusted、CI、配对效应量）、Dunn（Holm 校正，无 scikit-posthocs 时用 MW+Holm 兜底）
  - 绘图：小提琴+抖动散点+均值 95% CI、直方图+KDE、散点+回归线、回归诊断（残差 vs 拟合 + QQ）、相关矩阵热图、分组频数条形图、配对连线图、配对差值分布图、列联表堆叠条形图（PNG 150 dpi）；统一 `_configure_matplotlib()` 自动回退 CJK 字体（中文列名不缺字）
  - 自审/契约/报告：`audit_result`（18 项一致性自审，fail 即门禁；含效应量取值域、回归系数-CI 一致、后验 p 单调、解释文本存在、描述/卡方分设计豁免）、`map_contract_aliases`（常见契约字段别名 + token 级关键词映射）、`render_report_md`（按 `language` 自动渲染中文/英文 Markdown 报告）
  - 组装/校验：`load_case`、`ensure_contract_fields`、`build_result`、`write_result`（严格 JSON：NaN/inf→null，numpy 标量→原生类型）
  - 依赖 numpy/scipy/pandas/statsmodels/matplotlib；缺包时错误会被记录（不伪造结果）
- `references/run_case.py` —— 一键入口：读 `case.json`（并读 `/input/task.md`）→ 自动识别任务语言（zh/en）→ 清洗（默认轻干预，清洗动作由 `--numeric-sentinels/--drop-duplicates-keys/--drop-exact-duplicates/--outlier-columns/--outlier-action/--drop-missing-how/--impute` 显式触发；任务文本明确要求去重/缺失编码时自动启用并记账）→ 描述 → 假设检验 → 方法选择（分组比较含配对 / 相关含多变量两两相关 / 回归含交互项 / 卡方-Fisher / 仅描述统计）→ 效应量/CI → 敏感性分析 → 图 → `result.json` + `result_summary.json` + `report.md`（随语言中/英）+ `raw_snapshot.csv`（清洗前快照 + sha256）+ `data_dictionary.md` + `environment.json` + `reproduce.py`（`--out`/`--check` 一键复现并比对）+ `cleaned_data.csv` + 图 + `run.log`；自动填入 `language`、`analysis_sample`、`sensitivity_analysis`、`evidence`、`decision_trace`、`contract_check`、`consistency_checks`、`data_dictionary`、`cleaning_rules`、`charts_detail`、`contract_alias_filled`、`input.data_sha256`、`needs_unit_confirmation`；列名匹配支持去单位/别名/复数/词边界与 ID 列过滤；`task.md` 中的 `case_id` 与 `output_contract` 可自动解析；支持 `analyses` 多子问题（`subanalyses` + `multiplicity_across_analyses` 跨分析 Holm 校正）、多数值列逐列组间比较、SQLite 多表按任务词汇自动选表（失败可 `--table/--sql`，SQL 只读校验）；分析异常被捕获并写入 `status=partial`；`output_contract` 缺失字段先别名/关键词映射、仍缺则 `null` 占位并注明。
- `references/audit_result.py` / `references/render_report.py` —— 对已有 `result.json` 单独做一致性自审（fail 退出码 1）与重新渲染 `report.md`。
- `references/output-schema.md` —— `result.json` 完整字段定义与示意（v2.0）。
- `examples/` —— 最小调用示例：分组比较（`toy_groups.csv`、`example_case.json`、`example_result.json`）、回归（`toy_regression.csv`、`regression_case.json`、`example_regression_result.json`）、SQLite（`make_sqlite_example.py`、`sqlite_case.json`、`example_sqlite_result.json`）、配对（`toy_paired.csv`、`paired_case.json`、`example_paired_result.json`）、卡方（`toy_chisq.csv`、`chi_square_case.json`、`example_chisq_result.json`）；全部标明"示意，非正式案例结果"。
- `docs/` —— `statistical-methods.md`（方法与假设口径）、`pitfalls.md`（20 条常见统计误用速查）、`data-dictionary-template.md`、`report-template.md`、`walkthrough.md`。
- `benchmark/compare_baseline.py` + `example_comparison.md` —— 同一合成数据上"常见误用基线 vs Skill 流程"对照演示（示意，非官方评分）。
- `tests/test_stats_toolkit.py` + `tests/test_run_case_edges.py` —— 自包含单元测试与边界场景测试（仅合成数据，共 49 项）。
- `README.md`（中文）/ `README.en.md`（英文快速上手）/ `requirements.txt` / `CHANGELOG.md` / `LICENSE` / `.gitignore` / `.github/workflows/tests.yml`（GitHub Actions 自动跑测试）。

**关键流程**（详见 SKILL.md）：
1. 读 `/input/case.json` 与 `task.md`，取 `case_id` 与 `output_contract`；
2. 数据字典与字段语义（类型、单位、缺失编码、主键）；
3. 清洗：缺失/异常/重复，每步写 `change_log`，绝不静默；
4. 描述统计（n、中心、离散、分位、分布形态，注明口径与单位）；
5. 研究设计与假设检验（独立/配对、两组/多组、正态性、方差齐性）；
6. 按决策表选方法（默认 Welch t；多组用 ANOVA/Kruskal-Wallis + 后验；多预测用 OLS 回归）；
7. 多重比较校正（Bonferroni/Holm/BH-FDR）；
8. 效应量 + 方向 + 95% CI；
9. 图表（分布/比较/关系，误差棒用 95% CI 而非 SE，小样本画散点）；
10. 结果解释（区分统计显著与实际意义，写限制与人工确认项）；
11. 可复现性（种子、包版本、脚本、日志、中间产物）；
12. 数据库字段（`PRAGMA table_info`、类型/单位/NULL/确切 SQL；多表时 `table`/`sql` 显式指定）；
13. 敏感性分析（去重/缩尾/剔除极端值后显著性、方向、效应量是否一致）与交付前一致性自审（`consistency_checks`）；
14. 输出 `/app/output/result.json` + `report.md` + `cleaned_data.csv` + `raw_snapshot.csv` + `data_dictionary.md` + `environment.json` + `reproduce.py` + 图 + `run.log`（含 `case_id` + 契约字段 + `status` + `uncertainty` + `evidence` + `analysis_sample` + `change_log` + `data_dictionary` + `cleaning_rules` + `charts_detail`）。

**适用条件**：连续或分类结果变量、两组/多组/配对/相关/OLS 回归/列联表的科研数据分析；CSV/TSV/Excel/SQLite 数据源。

**不适用**：实验方案设计、样本量估算（a priori power）、论文写作本身——这些不重复计入本课题；本 Skill 也不替代领域专家的最小重要差值（MCID）判断；不覆盖贝叶斯/混合效应/生存分析等高级模型。

**异常处理**：样本量不足（某组 n<5 标记 partial）、组内方差为零（效应量返回 null + note，不产生 NaN JSON）、缺失比例过高（阈值标记）、假设不成立（换非参数/稳健方法并记录）、字段单位不明、数据库连接失败/多表未指定、依赖包缺失、一致性自审 fail、敏感性不稳健等情况均有明确处置，见 SKILL.md「异常处理矩阵」。

## 好效果

**方法增益**（相对"裸 Agent/通用脚本"的常见失败模式）：

| 常见失败 | 本 Skill 的纠正 |
|-|-|
| 缺失值当 0 / 静默删行 | 先归一化、逐列计数（含数值哨兵候选）、三选一处理 + `change_log` |
| 异常值直接进均值 | IQR/MAD 稳健识别，默认只标记不修改；动作显式记录 |
| 重复记录虚增 n（或误删合法重复） | 完全重复 + 主键重复检测；区分"重复录入/独立观测"，无 ID 只报告不删 |
| 三组塞进 t 检验 | 决策表强制 ANOVA/Kruskal-Wallis + 后验校正 |
| 不检验正态性/方差齐性 | 先 Shapiro/Levene，证据写进 `assumptions` |
| 只有 p 值 | 强制效应量 + 方向 + 95% CI（`effect_sizes.primary`） |
| p=0.04 写成"证明有效" | 解释模板区分显著 vs 意义 |
| 多重比较不校正 | Bonferroni/Holm/BH-FDR + 报告校正后 p |
| 回归只报系数 | 强制 R²/调整 R² + 系数 CI + 标准化系数 + 残差诊断 + VIF + HC3 稳健 SE + Cook 距离/条件数；支持交互项 |
| 换环境报错 / 非法 JSON | 种子 + 包版本 + 脚本 + 日志落盘；严格 JSON（NaN→null）；结果列异常/零方差/缺包均有异常保护与 partial 结果 |
| 无证据定位 | 自动填充 `evidence`（claim/source/location） |
| 只报主分析、不检验稳健性 | `sensitivity_analysis` 给出主分析 + 去重/缩尾/剔除极端值变体与 `robust` 判断 |
| 缺分析样本账目 | `analysis_sample`：n_total → n_used → n_excluded + 原因 + 各组 n（自审检查 `n_used+n_excluded=n_total`） |
| 误用没有门禁 | `consistency_checks` 18 项自动审计（p 与 CI 一致、多重校正、假设检验前置、检验与组数匹配、效应量取值域、回归系数-CI 一致、后验 p 单调、解释文本、契约齐全…），fail 即降为 partial |
| 交付不可读 / 不可共享 | 自动生成 `report.md`；`docs/` 方法说明 + 误用速查 + 模板 + 走查；`benchmark/` 基线对照演示 |
| 任务未给 analysis 字段 | `run_case.py` 从 task 文本解析类型与列（写入 needs_human_review 提示核对），再退回启发式并标 partial；文本提到多个数值列时逐列比较 |
| 输出只有数字，缺代码/快照/字典/图表理由 | 输出 `raw_snapshot.csv` + `input.data_sha256` + `data_dictionary.md` + `environment.json` + `reproduce.py` + `charts_detail` + `cleaning_rules`；`report.md` 引用产物路径 |
| 契约字段名与内部字段不一致 | 别名 + token 级关键词映射自动填充，映射记录在 `contract_alias_filled`/`decision_trace`；确实无对应才置 null |
| 英文任务却输出中文解释/报告 | 自动识别任务语言（zh/en），`interpretation`、`report.md` 与审计标签按语言渲染；`--lang` 可强制 |
| 只有 t 检验/ANOVA，缺配对与分类关联 | 新增配对 t / Wilcoxon + d_z / 秩效应量 + 配对连线图；卡方 / Fisher + Cramér's V / OR + CI + 列联图；仅描述统计模式不强行推断 |
| 多子问题不做校正 | 多分析/多列自动 `subanalyses`，并输出 `multiplicity_across_analyses`（Holm 校正 p） |
| 任务文本里的契约/去重/缺失编码被忽略 | 自动读 `/input/task.md`：解析 `case_id` 与 `output_contract`（`contract_check.source`）；任务明确要求去重/缺失编码时才自动清洗并写入 `data_quality.task_driven_cleaning`、`change_log` |
| 多表 SQLite 选错表、单位不明 | 按任务词汇给表/列打分自动选表并警告；`--table/--sql`（只读校验）；列名去单位/别名匹配；推断单位并列出 `needs_unit_confirmation` |

**自检证据**（本地核验，非正式案例答案）：在公开 UCI 数据上跑通完整流程——Iris 三组 ANOVA F=47.4, p<0.001, ω²=0.38（大效应），Tukey 后验全部显著；Wine 三组 ANOVA F=135.1, ω²=0.60；Concrete 多元回归 R²≈0.62、年龄系数 95% CI≈[0.104, 0.125]，与已知基准一致；合成脏数据（缺失/数值哨兵 -999/异常/重复）上，`detect_missing` 报数值哨兵候选与高缺失阈值标记、`detect_outliers` 对含缺失列不报错、`clean_table` 默认只标记/报告并完整写入 `change_log`；零方差输入下效应量返回 null 而不产生 NaN JSON；新增审计单元检验（构造"3 组用 t 检验、无多重校正、p 与 CI 矛盾、含 NaN、效应量越界、后验 p 变小"的结果 → `audit_result` 判定 fail/warn 并逐项指出；描述统计与卡方按设计豁免）；单元测试 49/49、引擎自检 37/37、run_case 自检 22/22 全部通过（详见 `tests/` 与检查脚本输出）。v2.0 新功能本地核验：英文任务自动输出英文解释与英文 `report.md`（`language=en`）；`descriptive` 模式仅做描述与数据质量；配对设计（subject/condition/score）产出 `paired t`、`n_pairs=12`、`cohens_dz`、`paired_lines.png` 与 3 个敏感性变体；卡方产出 `chi-square test of independence`、Cramér's V=0.375、`expected_frequencies`、`contingency_bar.png`；三变量相关任务自动 3 对子分析 + Holm 跨分析校正；`task.md` 中 `case_id`/`output_contract` 自动解析（`contract_check.source=task.md`）；任务文本要求去重时自动 `drop_exact_duplicates` 并记账；多表 SQLite 按任务词汇自动选 `biomarkers` 表并警告；`reproduce.py --check` 复跑后核心数值字段 PASS。固定案例风格的本地模拟（Iris 150、Wine 178、Concrete 1030 与 Iris SQLite；英文 `task.md` + 16 字段宽契约，未给 `analysis` 字段）：4/4 `status=complete`、`contract_check.present=true`、`consistency=pass`，3–4 秒/例；Iris 多问题任务自动拆出「组间比较（Kruskal-Wallis）+ Pearson/Spearman 相关」两个子分析并做 Holm 跨分析校正，Wine 数值型分组列 `cultivar` 不被误当结果变量（单因素 ANOVA，ω²≈0.60），Concrete 回归自动识别 `(cement, slag, ...)` 括号内预测变量（R²≈0.62，RMSE≈10.35），`age` 与 `age_days` 共存时不重复纳入。此外 v1.4 起示例产出 `raw_snapshot.csv`、`data_dictionary.md`、`environment.json`、`reproduce.py`（可独立重跑并复现 result.json），`data_dictionary`/`cleaning_rules`/`charts_detail` 非空；关键词契约（`statistical_test_used`、`descriptive_statistics`、`missing_summary`、`chart_rationale`、`raw_snapshot_path`、`practical_interpretation`）全部映射成功；中文列名绘图不再缺字。

**增益可验证性**：平台以相同案例、相同任务、相同工具权限对照"不加载 Skill vs 加载 Skill"的原始输出；本 Skill 的所有结论都绑定到可定位的来源（`evidence`：文件/列/SQL/代码行），可直接复核。

## 评分维度对照（便于复核）

| 维度 | 对应证据（文件/字段/命令） |
|-|-|
| 任务完成度 | `run_case.py` 一键跑完清洗→描述→假设→检验→效应量/CI→敏感性→图→`result.json`；`status`（complete/partial/failed）；`contract_check` 与 `contract_alias_filled` 覆盖题面 `output_contract` |
| 结果正确性 | 方法决策表与假设检验（`assumptions`）；默认 Welch t / 非参数回退 / 配对 t-Wilcoxon / 卡方-Fisher / 多重比较校正；`effect_sizes.primary` + 95% CI；回归残差诊断/VIF/HC3/Cook/条件数；`audit_result` 18 项自审拦截 p 与 CI 矛盾、检验与组数不匹配、效应量越界等 |
| 结果完整性 | `result.json`（含 `data_quality`、`descriptive`、`data_dictionary`、`cleaning_rules`、`analysis_sample`、`sensitivity_analysis`、`charts_detail`、`evidence`、`uncertainty`、`needs_human_review`）+ `report.md` + 清洗表 + 原始快照 + 数据字典 + 环境 + 复现脚本 + 图 + 日志 |
| 可核验性 | `input.data_sha256`、`raw_snapshot.csv`、`evidence`（claim/source/location）、`reproducibility`（包版本/seed/脚本路径）、`reproduce.py`、`run.log` |
| 使用增益 | 「常见失败 vs 纠正」对照表；`benchmark/compare_baseline.py` 同数据对比（误用基线 vs Skill 流程）；自审门禁与敏感性分析是裸 Agent 通常缺失的环节 |
| 创新/方法亮点 | 统计方法决策表 + 假设驱动回退；18 项一致性自审门禁；敏感性分析（去重/缩尾/剔除）；契约别名+关键词映射；任务语言自适应（中/英报告）；`task.md` 契约与 `case_id` 解析；跨分析 Holm 校正；配对/卡方/描述模式；HC3/Cook/交互项；CJK 字体自动回退 |
| 生态贡献 | 公开仓库（MIT）：`docs/` 方法口径与 20 条误用速查、数据字典/报告模板、`examples/` 五类可运行示例、`tests/` 49 项、`benchmark/` 对照、`requirements.txt`、英文 README 与 GitHub Actions CI；全部仅合成数据 |

## 最小调用示例（示意输出，非正式案例结果）

`examples/` 提供五组可直接运行的示例（全部为合成玩具数据，文件内 `_note` 标明"示意"）：

- 分组比较：`toy_groups.csv` + `example_case.json` → `example_result.json`
- 回归：`toy_regression.csv` + `regression_case.json` → `example_regression_result.json`
- SQLite：`make_sqlite_example.py` + `sqlite_case.json` → `example_sqlite_result.json`
- 配对：`toy_paired.csv` + `paired_case.json` → `example_paired_result.json`
- 卡方：`toy_chisq.csv` + `chi_square_case.json` → `example_chisq_result.json`

```bash
python references/run_case.py --case examples/example_case.json --out out/
python references/run_case.py --case examples/regression_case.json --out out/
python examples/make_sqlite_example.py --out out/toy.sqlite
python references/run_case.py --case examples/sqlite_case.json --input-dir out --out out/
python references/audit_result.py out/result.json        # 一致性自审（fail 退出码 1）
python references/render_report.py out/result.json       # 重新渲染 report.md
python benchmark/compare_baseline.py                     # 误用基线 vs Skill 流程对照演示
```

Agent 在正式案例中加载本 Skill 后的等价流程：

```text
1. 读 case.json → case_id、output_contract
2. 读数据字典 → 单位/类型/缺失编码
3. 清洗 → detect_missing / detect_outliers / detect_duplicates + clean_table → change_log
4. 描述 → n/均值/标准差/中位数/分位/偏度/峰度
5. 假设 → Shapiro(D'Agostino K²) + Levene + 设计结构
6. 方法 → 按决策表选择（Welch t / 配对 t / Mann-Whitney / ANOVA / Kruskal-Wallis / 相关 / 回归 / 卡方…）
7. 效应量 + 方向 + 95% CI；≥3 组做多重比较校正；回归做残差诊断
8. 图 → 按图表选择表保存 PNG
9. 解释 → 区分统计显著与实际意义，写限制与人工确认项
10. 输出 → /app/output/result.json（case_id + 契约字段 + status + uncertainty + evidence + change_log）+ 脚本 + 图 + 日志
```
