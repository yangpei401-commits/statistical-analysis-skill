---
name: statistical-analysis
description: 科研数据统计分析与结果解读。当任务需要对科研数据做清洗（缺失值、异常值、重复记录）、描述统计、推断统计（假设检验、t 检验、Welch 检验、Mann-Whitney、方差分析 ANOVA、Kruskal-Wallis、非参数检验、多重比较校正）、效应量、置信区间、图表选择、结果解释，或从 CSV/Excel/SQLite 数据库读取字段并产出可复核的 result.json 时使用。覆盖统计假设检验、方法选择、单位与字段口径、代码执行与可复现性。Use when the task involves statistical analysis, hypothesis testing, effect size, confidence interval, data cleaning (missing values, outliers, duplicates), or interpretation of research data results.
---

# 统计分析与结果解读

版本：1.4.0（变更见 `CHANGELOG.md`）

把一份"不干净"的科研数据（实验记录、临床随访、组学结果、问卷导出、数据库查询结果）处理到"可以统计"的状态，按正确的假设与方法完成描述统计、推断统计、效应量、置信区间，并交付**能被他人复算、能读懂**的结果。

## 最短可执行路径（先看这里）

1. 读 `/input/case.json` 与 `task.md`，取 `case_id`、数据文件、`output_contract`（有 `analyses` 列表时逐个分析，结果写入 `subanalyses`）。
2. 运行一键入口（路径以本 SKILL.md 所在目录为基准）：
   `python <SKILL_DIR>/references/run_case.py --case /input/case.json --input-dir /input --out /app/output`
   （可加 `--table/--sql` 指定 SQLite 表或查询；`--analysis/--group-col/--target-col/--x-col/--y-col/--x-cols` 显式指定分析）。
3. 读 `/app/output/result.json`：处理 `consistency_checks`（`fail` 必须修正或说明）、`warnings`、`needs_human_review`；核对 `analysis_sample` 与 `sensitivity_analysis`（结论是否稳健）。
4. 需要单独复核时：`python references/audit_result.py out/result.json`（一致性自审，fail 退出码 1）、
   `python references/render_report.py out/result.json`（重新渲染 `report.md`）。
5. 交付 `/app/output/` 全部产物：`result.json` + `report.md` + `cleaned_data.csv` + `raw_snapshot.csv`（清洗前快照）+ `data_dictionary.md` + `environment.json` + `reproduce.py`（一键复现）+ 图 + `run.log`；`result.json` 同时带 `data_dictionary`、`cleaning_rules`（规则表）、`charts_detail`（图表选择理由）、`input.data_sha256`。分析异常时 `run_case.py` 已写出 `status=partial` 的结果（不崩溃、不伪造）；手工分析时按本文档步骤补齐同名字段。

## 何时触发

任务描述出现以下任一关键词/意图时，按本 Skill 执行：

- 数据清洗：缺失值、异常值、重复记录、去重、单位换算、字段类型
- 描述统计：均值、标准差、中位数、分位数、样本量、分布形态
- 推断统计：两组/多组比较、t 检验、方差分析(ANOVA)、非参数检验、相关、回归、卡方
- 效应量：Cohen's d、Hedges' g、η²/ω²、r、Cramér's V、比值比
- 置信区间、假设检验、正态性、方差齐性、多重比较
- 结果解读、统计显著 vs 实际意义、p 值、显著性

## 硬性规则（先记住，再动手）

1. **缺失值绝不当作 0**，也不静默整行删除；必须报告"删了多少、为什么、剩多少"。数值列里的 `-999/999` 等哨兵先报告、经确认后再按缺失处理。
2. **异常值先识别、先说明，默认只标记不修改**；只有确认是录入错误才更正/缩尾/删除，并记录决策理由与个数。
3. **重复记录要区分"重复录入"与"独立观测"**：有样本 ID 时按 ID 去重；没有 ID 的完全重复行（例如不同试件恰好相同配比）只报告、不擅自删除，结合上下文/人工确认后再决定。去重必须报告前后样本量。
4. **先做假设检验，再选方法**：正态性、方差齐性、独立/配对、两组/多组，都检查完再定检验。
5. **绝不把三组数据塞进两样本 t 检验**；多组比较必须用 ANOVA/Kruskal-Wallis + 多重比较校正。
6. **报告里必须有效应量 + 方向 + 置信区间**，不能只有 p 值；p=0.04 不等于"证明有效"。
7. **多重比较必须校正**（Bonferroni/Holm/BH-FDR），并说明用哪种。
8. **代码必须可复现**：显式设随机种子、记录包版本、保存脚本与日志、中间产物落盘。
9. **数据库/表格字段必须交代单位与类型**（μg 还是 mg、字符串还是数值、NULL 语义）。
10. **区分统计显著与实际意义**；标注适用边界、剩余不确定性和需要人工确认的环节。

## 七类情形的处置索引（题面必覆盖）

| 情形 | 本 Skill 的处置 | 工具函数 / 章节 |
|-|-|-|
| 缺失值 | 字符串哨兵归一 + 数值哨兵候选报告 + 三选一处理 + change_log | `detect_missing` / `clean_table`（第 1、2 步） |
| 异常值 | IQR/MAD 稳健识别；默认只标记不修改；动作显式记录 | `detect_outliers` / `clean_table(outlier_action=...)`（第 2 步） |
| 重复记录 | 区分重复录入与独立观测；有 ID 才按 ID 去重；默认只报告 | `detect_duplicates` / `clean_table`（第 2 步） |
| 统计假设 | Shapiro-Wilk（n>5000 用 D'Agostino K²）/ Levene / Bartlett，先检验后选方法 | `normality` / `variance_homogeneity`（第 4–5 步） |
| 图表选择 | 分布/比较/关系选择表；误差棒用 95% CI；小样本画散点 | `save_group_comparison` / `save_distribution` / `save_scatter`（第 9 步） |
| 代码运行 | 种子、包版本、脚本、日志、清洗表落盘；result.json 引用路径 | `record_environment` / reproducibility（第 11 步） |
| 数据库字段 | PRAGMA table_info、DDL、类型/单位/NULL、确切 SQL 与失败记录 | `sqlite_schema` / `query_sqlite`（第 12 步） |

## 标准工作流

### 第 0 步：读取输入与输出契约

- 读 `/input/case.json` 与 `task.md`（若任务在 `/app/work` 下则读对应路径）。它们是**事实依据**，不依据标签补造数据。可用 `stats_toolkit.load_case("/input/case.json")` 规范化读取 `case_id`、`task`、`data_files`、`output_contract`。
- 从 `case.json` 取出 `case_id`、任务要求、数据文件路径、数据字典、以及 `output_contract`（若存在）。
- `analysis` 字段可给单个分析（`type`: `group_comparison` | `correlation` | `regression`）；`analyses`（或 `analysis` 列表）可一次给多个子问题。未给 `analysis` 时 `run_case.py` 先从 `task/question` 文本解析分析类型与列名（写入 `needs_human_review` 提示核对），再退回列类型启发式（标 `partial`）。若任务文本要求组间比较且提到多个数值列、又未指定 target，会逐列各做一次比较（最多 6 个，写入 `subanalyses`）。
- 若题面给了 `output_contract` 字段清单，最终 `result.json` 必须**逐字段包含**这些字段，外加下方统一 schema；写出前用 `stats_toolkit.ensure_contract_fields(result, contract)` 自检，缺字段则补或在 `status=partial` + `warnings` 说明。
- 工作目录用 `/app/work`，最终结果与可编辑产物写到 `/app/output`。

### 第 1 步：数据字典与字段语义

- 先读数据字典/README/表头，确认每列：**含义、类型（数值/分类/日期）、单位、缺失编码、主键/去重键**。
- 缺失值可能被编码为 `NA`、空串、`-999`、`999`、`unknown`、`Inf` 等——先用 `detect_missing()` 归一化字符串哨兵并查看 `numeric_sentinel_candidates`（数值列中的 `-999/-9999/999/9999/99999` 候选）；确认是缺失编码后，用 `clean_table(numeric_sentinels=[...])` 显式转换并记账。
- 单位不明时**不要硬算**：若确需数值比较，明确假设并在 `uncertainty` 中记录"单位未在数据字典中说明，按 X 解释"；能追问则先追问。
- SQLite/数据库：用 `PRAGMA table_info(t)` 与 `.schema` 读列名/类型/主键/外键（见 `references/stats_toolkit.py` 的 `sqlite_schema` / `query_sqlite`）。

### 第 2 步：数据清洗（带变更日志，绝不静默）

对每步记录 `change_log`：`{step, n_before, n_after, n_removed, rule}`。

- **缺失值**：逐列报告缺失数/比例（`detect_missing`）。处理三选一并记账：(a) 整行删除（`drop_missing_how="any"`，报告删除行数）；(b) 插补（`impute="mean|median|mode"`，或 MICE；说明方法与理由，并记入不确定性）；(c) 保留给能处理 NA 的方法（默认）。单列缺失 >30% 或单行缺失 >50% 时必须标记，不得静默插补。
- **异常值**：用稳健方法检测（1.5×IQR 或 MAD，默认 IQR；`detect_outliers`）。`clean_table(outlier_action=...)` 默认 **`"flag"`（只标记不修改）**，可选 `"winsorize" | "drop" | "keep"`。先判断是录入错误还是真实极端值，再决定动作并记录方法与个数。z 分数因受异常值影响，仅在确认接近正态时用。
- **重复记录**：用 `detect_duplicates` 检测完全重复行与按主键重复。`clean_table` 默认**只报告不删除**；只有显式传 `drop_duplicates_keys=[样本ID列]` 或 `drop_exact_duplicates=True`（并已确认是重复录入）才删。无 ID 的完全重复可能是合法独立观测（如不同试件同配比），须人工确认后再决定。
- 清洗后保存清洗表（CSV），作为可复核的中间产物。

### 第 3 步：描述统计

对每个数值变量报告（`describe`）：**n、缺失数、均值、标准差、中位数、Q1/Q3、IQR、min/max、偏度、峰度**；分类变量报告各水平频数与比例。每个统计量写清**口径与单位**（例如"strength 单位 MPa，n=1030，缺失 0"）。

### 第 4 步：研究设计与假设检验

先回答四个问题，再选方法：

1. 结果变量是**连续**还是**分类**？
2. 组间是**独立**还是**配对/重复测量**？
3. 有几组？2 组还是 >2 组？
4. 每组是否**近似正态**（Shapiro-Wilk，n≤5000；n>5000 用 D'Agostino K²，并看 QQ 图与偏度/峰度）？方差是否**齐**（Levene，默认；Bartlett 仅在正态时用）？

用 `normality()` 与 `variance_homogeneity()` 得到证据，把结论写进 `assumptions`，不要凭感觉。

### 第 5 步：方法选择（决策表）

| 数据情形 | 满足条件 | 用 | 备注 |
|-|-|-|-|
| 两组独立，连续 | 正态 + 方差齐 | Student t | 报告 t、df、p |
| 两组独立，连续 | 正态（方差不齐或不确定） | **Welch t（默认推荐）** | 不需方差齐 |
| 两组独立，连续 | 非正态 / 小样本有离群 | Mann-Whitney U | 报告 U、p、秩双列相关 r |
| 两组配对，连续 | 差值近似正态 | 配对 t | 报告 t、df、p |
| 两组配对，连续 | 差值非正态 | Wilcoxon 符号秩 | |
| 多组独立，连续 | 正态 + 方差齐 | 单因素 ANOVA | 显著后 Tukey HSD |
| 多组独立，连续 | 非正态 / 方差不齐 | Kruskal-Wallis H | 显著后 Dunn（校正） |
| 多组重复测量 | 球形性满足 | 重复测量 ANOVA | Mauchly + Greenhouse-Geisser |
| 多组重复测量 | 球形性不满足/非正态 | Friedman | 后验 Nemenyi/Dunn |
| 连续-连续关联 | 双变量正态 | Pearson r | 报告 r + 95% CI |
| 连续/有序关联 | 非正态 | Spearman ρ 或 Kendall τ | |
| 分类-分类 | 期望频数 ≥5 | 卡方 | 报告 Cramér's V / OR |
| 分类-分类 | 期望频数 <5 | Fisher 精确 | |
| 连续结果 + 多预测 | 线性假设 | 多元线性回归（OLS） | 报告 R²、调整 R²、系数 CI、残差诊断、VIF（用 `linear_regression`） |

**回归报告要点**（`stats_toolkit.linear_regression(df, y, x_cols)`）：
- 系数表：`term / coef / std_err / t / p_value / ci_low / ci_high`（方向与单位需结合数据字典解释）。
- 拟合：`r2`、`adj_r2`、整体 `f_statistic / f_p_value`。
- 残差诊断：Shapiro-Wilk（残差正态）、Durbin-Watson（≈2 无自相关）、Breusch-Pagan（p<α 提示异方差 → 用 HC3 稳健标准误）。
- 共线性：VIF（>10 严重，>5 需关注）；分类预测变量自动 one-hot（drop_first），并记录 `dummy_encoded`。
- 缺失：按列表删并报告 `n_dropped_missing`；不得静默插补。
- 不要把相关写成因果；不要把 R² 高等同于模型可用于预测（需外部验证）。

### 第 6 步：多重比较校正

只要做了 ≥3 组两两比较、或同一数据集做多次检验，就必须校正并报告校正后 p：

- 控制族错误率(FWER)：Bonferroni（最保守）、Holm（更优）。
- 控制错误发现率(FDR)：Benjamini-Hochberg。
- 写清"原始 p 与校正后 p"，不要用反复换方法"凑显著"。

### 第 7 步：效应量（与设计匹配，带方向与解释）

| 设计 | 效应量 | 小/中/大 |
|-|-|-|
| 两独立组 | Cohen's d（小样本用 Hedges' g；方差悬殊用 Glass's Δ） | 0.2 / 0.5 / 0.8 |
| 两配对组 | Cohen's d_z | 同上 |
| 多组 ANOVA | η² 或 ω²（推荐 ω²，偏差小） | 0.01 / 0.06 / 0.14 |
| 非参数两独立 | 秩双列相关 r | 0.1 / 0.3 / 0.5 |
| 相关 | r / ρ / τ（本身就是效应量） | 0.1 / 0.3 / 0.5 |
| 分类 | Cramér's V / φ / 比值比 OR | 依自由度定 V 阈值 |

效应量必须写**方向**（哪组更大/更小）和**95% CI**（bootstrap，`cohens_d_ci`），不能只给一个孤立数字。

### 第 8 步：置信区间

- 关键估计（均值差、Cohen's d、相关系数、比例、回归系数）给 (1−α) 区间，α 与检验一致（默认 0.05）。
- 区间含义写清："我们有 95% 的把握该区间包含真实参数"；**不要**写成"95% 的个体落在这个区间"。
- 区间与检验结论、样本量要一致：p<0.05 时均值差的 95% CI 不应包含 0（对双侧等尾检验）。

### 第 9 步：图表选择

| 目的 | 用 | 注意 |
|-|-|-|
| 单变量分布 | 直方图 + 密度/KDE；偏态用箱线图 | 标注单位 |
| 组间比较 | 箱线/小提琴图 + 抖动散点 | 小样本(<10/组)必须画出每个点 |
| 均值比较（柱状图） | 仅当有误差棒时用 | 误差棒用 **95% CI**，不用 SE；叠加散点 |
| 两连续变量关系 | 散点 + 回归线/LOESS + CI 带 | 用 alpha/jitter 防重叠 |
| 分类频数 | 堆叠条形 / mosaic | 标注计数 |

所有图：轴标签带单位、标题、图例、标注 case_id，保存 PNG（≥150 dpi）到 `/app/output`，文件名可追溯。

### 第 10 步：结果解释（语言规范）

- 报告模板："在 α=0.05 下，A 组与 B 组的 [指标] 均值差有/无统计学意义（Welch t(df)=…, p=…, Cohen's d=… [95% CI …, …]），效应量为小/中/大。这一差异是否具有实际/临床意义，需结合领域最小重要差值判断。"
- **区分统计显著与实际意义**：p 小但效应量小 → "有统计学意义但效应量小，实际意义有限"；p 大但区间宽 → "不排除存在未检测到的真实差异（样本量可能不足）"。
- 写明：假设检验是否通过、缺失/异常处理方式、多重比较校正、剩余不确定性、需要人工确认的环节。
- 禁用表述："证明有效""无差异（=等效）"（除非做了等效性检验）。p 值写成具体数值，不写"p<0.05"时也给出效应量与区间。

### 第 11 步：可复现性

- 任何随机步骤前 `np.random.seed(seed)` 或 `random_state=seed`，seed 记入结果。
- 记录 Python 与关键包版本（`record_environment`）。
- 保存：分析脚本（.py/.ipynb）、清洗后数据（CSV）、图片（PNG）、日志；`result.json` 中引用这些文件路径。
- 换环境能重跑出同一组数字，是"结果可核验"的最低标准。

### 第 12 步：数据库字段

- 查 SQLite：`PRAGMA table_info(t)`（列名/类型/主键）、`.schema`（DDL）、`SELECT COUNT(*)`。
- 注意：TEXT 与 INTEGER 的隐式类型转换、NULL 语义、μg/mg 等单位、日期格式。
- 记录**确切的 SQL 语句**与查询到的原始值；查询失败要如实记录错误，输出部分结果并标记 `status=partial/failed`。

### 第 13 步：输出 result.json 与产物

- 主结果写 `/app/output/result.json`（UTF-8，严格 JSON：无 NaN/Infinity），字段见 `references/output-schema.md`，必须含 `case_id` 与题面 `output_contract` 的全部字段。`map_contract_aliases` 先按同义别名匹配，再按关键词（test/p_value/missing/outlier/normality/effect/confidence/chart_rationale/raw_snapshot_path 等）从已有结果取值填充，映射记录在 `contract_alias_filled` 与 `decision_trace`；确实无法映射的字段才置 `null` 并在 `warnings`/`needs_human_review` 说明。
- 同时输出：`report.md`（人类可读报告，由 `render_report_md` 渲染）、清洗表 `cleaned_data.csv`、原始快照 `raw_snapshot.csv`、数据字典 `data_dictionary.md`、`environment.json`、可复现脚本 `reproduce.py`、PNG 图（每图在 `charts_detail` 中有图型/用途/选择理由）、`run.log`。
- 每个案例返回**一份结构化结果**，含：输入标识、主结果、证据/来源定位、运行状态、不确定性、`analysis_sample`（n_total→n_used→n_excluded）、`sensitivity_analysis`（去重/缩尾/剔除后是否稳健）、`consistency_checks`（交付前一致性自审）。`run_case.py` 会自动写入 `evidence`（`{claim, source, location}`）；手工分析时需逐条补全，例如：
  `{"claim": "ANOVA p=2.9e-19", "source": "result.json", "location": "inference"}`、
  `{"claim": "缺失 1 格", "source": "/input/data.csv", "location": "detect_missing"}`。
- **交付前门禁**：`consistency_checks.overall` 为 `fail` 时不得直接交付——修正 `fail` 项（或说明为何不适用）后再写结果；`warn` 项在 `warnings`/`needs_human_review` 交代。
- 部分完成必须诚实标注 `status=partial` 并写清"哪些没做、为什么、如何补"。
- **最终回复要自包含**：不要求读者打开文件即可读到主结论——写明 case_id、数据与清洗概况（n_total→n_used、缺失/重复/异常处理）、主检验（方法、统计量、df、p）、效应量 + 95% CI、是否拒绝原假设、敏感性是否稳健、关键限制与人工确认项，以及 `/app/output/` 产物清单（`result.json`、`report.md`、`raw_snapshot.csv`、`data_dictionary.md`、`environment.json`、`reproduce.py`、图）。

## 异常处理矩阵

| 情况 | 处置 |
|-|-|
| 每组 n < 5 | 不做参数检验；只做描述统计并明确"样本量不足以推断" |
| 组内方差为 0 | 无法算 t/ANOVA/效应量；如实说明，标记需要人工确认 |
| 缺失比例过高(>30% 列 / >50% 行) | 不静默插补；标记并按第 2 步规则处理 |
| 正态性/方差齐不满足 | 换非参数或稳健方法，并在 `assumptions` 记录为何换 |
| 字段单位不明 | 不硬算；记录假设或追问 |
| 数据库连接失败 / 查询失败 | 记录原始错误，输出 `status=failed` 的部分结果，不伪造数据 |
| 依赖包缺失 | `stats_toolkit` 的推断/回归函数依赖 scipy/statsmodels；缺包时函数会抛 ImportError 或返回 `{"error": ...}`，`run_case.py` 会捕获并写入 `status=partial` 的 result.json 与 `warnings`，不伪造结果 |
| 一致性自审有 fail 项 | 依法修正（如补多重校正、换匹配设计的检验、补齐假设检验/CI），或说明不适用理由；结果标 `partial` 并写入 `needs_human_review` |
| 敏感性分析提示不稳健 | 在解释中明确"结论对去重/异常值处理敏感"，给出各口径结果，请人工判断数据来源与采用口径 |
| SQLite 多表 / 指定表不存在 | 未指定时默认第一个非空表并在 `warnings` 说明；可用 `--table`/`--sql` 指定或报错后人工确认 |
| 结果列含非数值/空组/单组 | 非数值转缺失并报告个数；组数不足/某组 n<2 → `test=none`；某组 n<5 → `partial` 警告 |

## 提交前自查清单

- [ ] 已读 case.json + task.md + 数据字典；单位/类型已确认
- [ ] 缺失/异常/重复的处理有计数 + 规则 + change_log
- [ ] 假设检验（正态性、方差齐性、设计结构）在做检验**之前**完成
- [ ] 方法匹配设计（独立/配对、两组/多组、连续/分类）
- [ ] 效应量 + 方向 + 95% CI 已报告，不止 p 值
- [ ] ≥3 组比较或多次检验已做多重比较校正
- [ ] 图有单位、有标题、已存 PNG；`charts_detail` 说明每张图的用途与选择理由
- [ ] 代码 + 种子 + 包版本 + 日志已保存；`report.md`、`run.log`、`reproduce.py`、`environment.json` 已生成
- [ ] `raw_snapshot.csv`（清洗前快照）+ `input.data_sha256` + `data_dictionary.md` + `result.json:data_dictionary` 已生成
- [ ] `cleaning_rules` 规则表与 `change_log` 一致（每类问题：策略/动作/影响数/记录位置）
- [ ] `analysis_sample` 账目自洽（n_used + n_excluded = n_total）
- [ ] `sensitivity_analysis` 已检查；不稳健已在解释中说明
- [ ] `consistency_checks` 无 fail（warn 已在 warnings/needs_human_review 说明）
- [ ] result.json 含 case_id + 题面契约全部字段 + status + uncertainty + change_log
- [ ] 解释区分显著 vs 意义；限制与人工确认项已写明

## 资源与快速调用

> 资源路径以本 SKILL.md 所在目录为基准：安装后位于 `/skills/weekly-skill/`；
> 若该目录下找不到 `references/`，直接用下方"最小代码骨架"（仅依赖 numpy/scipy/pandas）即可完成核心流程。

- `references/stats_toolkit.py`（=`<SKILL_DIR>/references/stats_toolkit.py`）：可 `import` 的统计引擎，覆盖读取/清洗（缺失哨兵含数值列候选与阈值标记、异常值 flag-only、重复识别记账）、描述统计、`data_dictionary` 数据字典与 `outlier_summary` 异常值汇总、正态性/方差齐性、t/Welch/配对 t/Mann-Whitney/Wilcoxon/ANOVA/Kruskal-Wallis/Friedman/重复测量 ANOVA/卡方/Fisher/OR、Holm/BH-FDR 校正、自动相关、**OLS 多元线性回归（`linear_regression`：系数 CI、R²、调整 R²、残差诊断、VIF、诊断图）**、效应量（含 `interpret_effect_size`、`omega_squared_ci`、`epsilon_squared`）、置信区间（Wilson/bootstrap）、结构化后验（Tukey/Dunn pairs）、绘图（组间/分布/散点/残差诊断/相关矩阵/频数；自动 CJK 字体回退）、**`audit_result` 一致性自审**、**`map_contract_aliases` 契约别名+关键词映射**、**`render_report_md` 报告渲染**、`load_case`/`ensure_contract_fields`/`build_result`/`write_result`（严格 JSON，NaN→null）。
- `references/run_case.py`：一键入口。读 `case.json` → 清洗 → 描述 → 假设检验 → 方法选择（分组比较 / 相关 / 回归）→ 效应量/CI → 敏感性分析 → 图 → `result.json`（含 `analysis_sample`、`sensitivity_analysis`、`consistency_checks`、`evidence`、`decision_trace`、`contract_check`、`data_dictionary`、`cleaning_rules`、`charts_detail`、`contract_alias_filled`）+ `report.md` + `raw_snapshot.csv` + `data_dictionary.md` + `environment.json` + `reproduce.py` + `cleaned_data.csv` + `run.log`；支持 `analyses` 多子问题（`subanalyses`）、任务文本解析（含多数值列逐列组间比较）、SQLite `--table/--sql`、契约别名与关键词映射；自动推断的列/类型会在 `decision_trace` 与 `needs_human_review` 标注；分析异常被捕获并写入 `status=partial`；清洗参数 `--numeric-sentinels --drop-duplicates-keys --drop-exact-duplicates --outlier-columns --outlier-action --drop-missing-how --impute`。
- `references/audit_result.py`：对已有 `result.json` 做一致性自审（`--write` 回写、`--json` 输出；`fail` 退出码 1）。
- `references/render_report.py`：由 `result.json` 生成 `report.md`。
- `references/output-schema.md`：`result.json` 完整字段定义与示意示例。
- `examples/`：最小调用示例（分组比较、回归、SQLite；合成玩具数据 + 示意输出），**均为示意，非正式案例结果**。
- `docs/`：`statistical-methods.md`（方法与假设口径）、`pitfalls.md`（常见统计误用速查）、`data-dictionary-template.md`、`report-template.md`、`walkthrough.md`（案例走查）。
- `benchmark/compare_baseline.py` + `example_comparison.md`：同一合成数据上"常见误用基线 vs Skill 流程"对照演示（示意，非官方评分）。
- `tests/`：`test_stats_toolkit.py`（引擎单元测试）、`test_run_case_edges.py`（边界场景）；`README.md` / `SUBMISSION.md` / `CHANGELOG.md`：说明与版本记录。

一键调用：

```bash
python <SKILL_DIR>/references/run_case.py --case /input/case.json --input-dir /input --out /app/output
# 显式指定列 / 分析类型：
python <SKILL_DIR>/references/run_case.py --case /input/case.json --group-col species --target-col sepal_width --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --analysis regression --y-col strength --x-cols cement,slag,ash,water,age --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --x-col age --y-col strength --out /app/output
# SQLite 指定表 / 只读 SQL：
python <SKILL_DIR>/references/run_case.py --case /input/case.json --table measurements --out /app/output
python <SKILL_DIR>/references/run_case.py --case /input/case.json --sql "SELECT * FROM measurements" --out /app/output
# 单独复核：
python <SKILL_DIR>/references/audit_result.py /app/output/result.json
python <SKILL_DIR>/references/render_report.py /app/output/result.json
```

最小代码骨架（`references/` 不可用时的降级路径）：

```python
import json, numpy as np, pandas as pd
from scipy import stats

df = pd.read_csv("/input/data.csv")
print(df.info()); print(df.isna().sum())                     # 先看类型与缺失
groups = [g["y"].dropna().to_numpy() for _, g in df.groupby("group")]
norm = [stats.shapiro(g).pvalue for g in groups if len(g) >= 3]
lev = stats.levene(*groups).pvalue
if len(groups) == 2:
    res = stats.ttest_ind(*groups, equal_var=False) if min(norm) >= 0.05 else stats.mannwhitneyu(*groups)
else:
    res = stats.f_oneway(*groups) if (min(norm) >= 0.05 and lev >= 0.05) else stats.kruskal(*groups)
print(res)                                                    # 再配效应量、95% CI、清洗 change_log 写 result.json
```
（骨架仅示意主路径；完整效应量/CI/图表/契约校验请用 `stats_toolkit.py` 或 `run_case.py`。）
