# Changelog

## 2.0.0 (2026-12-21)

- **语言自适应**：`run_case.py` 自动识别任务语言（zh/en，`--lang` 可强制），`interpretation`、`report.md`、审计说明随语言切换；新增英文报告渲染 `_render_report_md_en()`（表格、图表理由、自审、证据、复现、限制全英文）；`result.json` 新增 `language`。
- **`task.md` 解析**：自动读取 `/input/task.md`，解析 `case_id`（`case_id:` 行）与 `output_contract`（JSON 块或行内列表），`contract_check.source` 记录来源（`case.json`/`task.md`）。
- **任务文本匹配增强**：列名去单位/下划线/同义词/复数/词边界匹配（如 `strength (MPa)`↔`strength`、`cultivar`↔`class`、`glucose`↔`glucose_mg_dl`），过滤 ID 列；新增回归目标（predict/explain 后名词）、相关变量对（between X and Y）、组间比较目标短语、配对/卡方/描述意图识别；≥3 个数值列的相关任务自动两两相关（≤6 对）。
- **新增分析类型**：
  - 配对设计（`paired`/`--paired` + `--subject-col`）：按受试者 ID 宽表配对（无 ID 时按组内顺序配对并警告），差值正态 → 配对 t，否则 Wilcoxon 符号秩；d_z / 秩效应量、配对差值 CI、`paired_lines.png`、差值分布图与 3 个敏感性变体。
  - 卡方/Fisher（`chi_square`）：期望频数检查（2×2 且 <5 用 Fisher）、Cramér's V、OR + 95% CI、`contingency_bar.png`、频数图、去重与 Fisher 对照敏感性。
  - 仅描述统计（`descriptive`）：数据质量 + 描述统计 + 频数/分布图，不做推断检验；审计按设计豁免效应量/CI/校正等检查。
- **回归增强**：标准化系数 `std_coef`、HC3 稳健标准误表 `robust_hc3`、Cook 距离/杠杆 `influence`（最大 Cook D、阈值、高影响点数、Top5）、设计矩阵条件数 `condition_number`、交互项 `interactions`（如 `x1*x2` → `x1:x2`）；`run_case.py` 支持 `--interactions`。
- **自动清洗与单位**：任务文本明确要求去重/说明缺失编码时才自动清洗（写入 `data_quality.task_driven_cleaning`、`change_log`）；从原始 JSON/列名/任务文本推断单位（`_infer_units`），`data_dictionary` 逐列 `unit_confirmed`，`result.json` 新增 `needs_unit_confirmation`。
- **SQLite 增强**：多表时按任务词汇对表名与列名打分自动选表并警告；SQL 只读校验（仅 SELECT/WITH/PRAGMA，禁止多语句，`PRAGMA query_only=ON`）。
- **跨分析多重性**：多个子分析含 p 值时输出 `multiplicity_across_analyses`（Holm 校正 p、n_tests、tests 明细）并写入 `uncertainty` 与报告。
- **自审扩展到 18 项**：新增 `effect_size_range`（r/R²/ω²/η²/ε²/Cramér's V ∈ [0,1]，相关系数/秩双列相关 ∈ [-1,1]）、`regression_ci_consistency`、`posthoc_p_consistent`、`interpretation_present`；描述统计与卡方按设计豁免；卡方检查期望频数假设。
- **输出增强**：新增精简摘要 `result_summary.json`（主结果/效应量/CI/稳健性/自审/产物）、`input.raw_snapshot_sha256`、`environment.json` 记录 OS/平台/架构/argv/cwd/bootstrap；`reproduce.py` 支持 `--out`/`--check`/`--run-case` 与 Skill 路径回退（`STAT_SKILL_DIR`），`--check` 比对核心数值字段；中文报告新增「8. 图表与选择理由」「10. 跨分析多重性」，重排自审/证据编号。
- **文档与仓库文件**：`SKILL.md` 压缩为约 12 KB（约 7.7K 字符） 的最短可执行路径（支持类型表、10 条硬规则、决策表、输出契约、异常速查、命令示例）；`README.md` 重写并新增 `README.en.md`、`requirements.txt`、`.gitignore`、`.github/workflows/tests.yml`；`SUBMISSION.md`、`output-schema.md`、`docs/` 同步 v2.0。
- **真实数据与多问题任务稳健性**：`_parse_task_intents()` 按句解析多问题任务（如先描述、再组间比较、再相关），自动生成多个子分析并做跨分析 Holm 校正；括号内列名清单不再被文本规范化删除（`_normalize_text(keep_parens=True)`），`age` 与 `age_days` 共存时短列名不重复纳入；数值型分组列（如 `cultivar=1/2/3`）不再被误当结果变量；回归补充 `rmse/mae/residual_std_error/aic/bic`，契约别名 `test_statistic/p_value` 对回归（F 检验）与相关（r）回退映射；`effect_size_range` 审计允许 `adj_r2/ω²/ε²` 的负样本估计（[−1,1]），不再在小效应 ANOVA 上误报 fail。
- **测试与示例**：新增 21 项单元/边界测试（英文报告、描述模式、配对、卡方、多变量相关、`task.md` 契约与 `case_id`、任务驱动去重、SQLite 自动选表、`reproduce.py --check`、HC3/交互项、语言检测、新审计项、回归增强、英文报告渲染、SQLite 只读 SQL 拒绝、`--no-report` 与 CLI 覆盖、大样本性能与 D'Agostino 分支、无 openpyxl 时 Excel 优雅失败/存在时往返读取、多意图任务、数值分组列、回归契约别名与括号预测变量），共 49 项；新增 `examples/` 配对与卡方示例（`toy_paired.csv`、`paired_case.json`、`example_paired_result.json`、`toy_chisq.csv`、`chi_square_case.json`、`example_chisq_result.json`）；run_case 自检 22 项（含带空格路径、不同 cwd、`PYTHONIOENCODING=ascii`、`MPLBACKEND=Agg` 的环境模拟与 `reproduce.py --check`）、引擎自检 37 项全部通过；`requirements.txt` 增加 `openpyxl`（Excel 读取）、`README.en.md`、`.gitignore`、`.github/workflows/tests.yml`（仓库镜像 `ci/tests.yml`）。

## 1.4.0 (2026-12-16)

- 输出目录交付物补全：新增清洗前原始快照 `raw_snapshot.csv`、`input.data_sha256` / `data_bytes` / `raw_rows`、`data_dictionary.md`（列名、dtype、非空/缺失、唯一值、角色、单位、范围/高频值、示例值）、`environment.json`、一键复现脚本 `reproduce.py`（以相同参数调用 `run_case.py`）；`reproducibility` 增加 `skill_script/skill_dir/environment_json/data_dictionary_path/raw_snapshot`，`script_path` 指向输出目录内的 `reproduce.py`。
- `result.json` 新增 `data_dictionary`、`cleaning_rules`（缺失/异常/重复的默认策略、实际动作、影响数与记录位置）、`charts_detail`（每张图的图型/用途/选择理由）与 `contract_alias_filled`；`data_quality` 新增逐列 `outliers`（IQR 计数、比例、上下界）与 `cleaning_rules`。
- 组间比较 / 相关 / 回归均新增目标变量分布图（直方图+KDE），图表说明覆盖分布、组间、频数、相关矩阵、散点与回归诊断。
- `map_contract_aliases()` 增加关键词回退映射（token 精确匹配，避免子串误配；支持 `statistical_test_used`、`descriptive_statistics`、`missing_summary`、`chart_rationale`、`raw_snapshot_path`、`cleaned_data_path`、`practical_interpretation` 等），仍无法映射才置 null；映射记录写入 `decision_trace`。
- 任务文本要求组间比较且提到多个数值列、未指定 target 时，逐列各做一次比较并写入 `subanalyses`（最多 6 个，含 `target_<列>` 图表前缀）。
- 绘图统一 `_configure_matplotlib()`：自动探测 CJK 字体（Noto Sans CJK / WenQuanYi / SimHei / Microsoft YaHei 等）并禁用 unicode minus，中文列名不再出现方框缺字。
- SQLite `input` 记录实际执行的 `sql`（表读取为 `SELECT * FROM "<table>"`）。
- 新增单元测试 5 项（数据字典/异常值汇总、关键词契约映射、输出产物与字段、多数值列任务文本、模糊契约）；run_case 自检 15 项；当前单元测试 28 项、引擎自检 37 项全部通过。

## 1.3.0 (2026-12-15)

- 新增 `audit_result()` 交付前一致性自审（14 项：case_id、严格 JSON、检验/效应量/CI 报告、p 与 95% CI 结论一致、多重比较校正、假设检验前置、检验与组数匹配、样本量核算、清洗记录、change_log 账目、敏感性分析、契约字段）；`run_case.py` 自动写入 `consistency_checks`，fail 时降为 `partial`；新增 CLI `references/audit_result.py`。
- 新增 `analysis_sample`：n_total → n_used → n_excluded + 排除原因 + 各组 n（分组/相关/回归均输出）。
- 新增 `sensitivity_analysis`：主分析口径 + 去重 / 1.5×IQR 缩尾 / 剔除极端值（相关另加替代方法、回归另加系数符号一致性）变体，输出 `robust` 与 `effect_range`；不稳健时写入 warnings/needs_human_review。
- `run_case.py` 重构为模块化单分析函数；支持 `analyses` 列表多子问题（顶层保留第一个分析，全部写入 `subanalyses`，图表加 `<id>_` 前缀）。
- 任务文本（task/question）解析：无 `analysis` 字段时从文本识别分析类型与提及的列名（写入 needs_human_review 提示核对），再退回列类型启发式。
- SQLite 增强：多表清单 `tables`、`--table`/`--sql` 或 case.json `table`/`sql`/`query` 指定、多表未指定时默认第一个并警告；保留 `schema`（列/类型/主键/DDL/行数）。
- `output_contract` 别名映射 `map_contract_aliases()`：常见字段名（`test_used/statistic/p_value/effect_size/n_used/cleaning_log/normality_test/...`）自动映射到结果字段，减少 null。
- 新增 `render_report_md()` 与 `report.md` 自动生成、CLI `references/render_report.py`；新增图表：回归诊断（残差 vs 拟合 + QQ）、相关矩阵热图、分组频数条形图；`linear_regression(plot_path=...)` 内置诊断图。
- 分组解释文本包含变量名；`correlation` 推断补充 `test` 字段（如 "Spearman correlation"）。
- 新增 `docs/`：方法说明、18 条常见统计误用速查、数据字典模板、报告模板、案例走查；新增 `benchmark/compare_baseline.py` + `example_comparison.md` 对照演示（合成示意，非官方评分）。
- 新增 `tests/test_run_case_edges.py`（单组/全缺失/中文列名/多分析/契约别名/SQLite 多表与 SQL/任务文本）与引擎单元测试（审计、报告、别名、绘图）；单元测试 23 项、run_case 自检 12 项、引擎自检 37 项全部通过。
- 控制台输出统一 UTF-8（`stdout.reconfigure`），避免 GBK 终端打印特殊字符异常；审计文案改用 ASCII 连字符。

## 1.2.0 (2026-12-14)

- 新增 OLS 多元线性回归 `linear_regression()`：系数/SE/t/p/95% CI、R²、调整 R²、F 检验、残差诊断（Shapiro、Durbin-Watson、Breusch-Pagan）、VIF；分类预测变量自动 one-hot。
- `run_case.py` 新增 `regression` 分析分支与回归图；支持 `--y-col/--x-cols`。
- 数值健壮性：`write_result()` 严格 JSON（NaN/inf→null，numpy 标量→原生类型，`allow_nan=False`）；零方差时 `cohens_d`/`d_z` 返回 null + note，检验 decision 使用 `undefined`。
- `run_case.py` 分析段加异常保护：任何异常写入 `status=partial` 的 `result.json`，不崩溃、不伪造。
- `result.json` 自动填充 `evidence`（每条主结论的 claim/source/location）；`output_contract` 缺失字段置 null 并标注。
- 结构化后验：`posthoc_tukey()` 返回 `pairs`（mean_diff、p_adjusted、CI、reject、配对效应量）；`posthoc_dunn()` 含 Holm 校正。
- 效应量/置信区间结构统一为 `primary`（name/value/direction/ci/interpretation）+ `all`；新增 `interpret_effect_size()`、`omega_squared_ci()`、`eta_squared_ci()`、`epsilon_squared()`。
- 修正 `rank_biserial()` 符号约定（正值表示 a 组倾向更大）；`detect_missing()` 新增高缺失阈值标记（单列>30%、含缺失行>50%）。
- `run_case.py` 新增清洗参数：`--numeric-sentinels`、`--drop-duplicates-keys`、`--drop-exact-duplicates`、`--outlier-columns/--outlier-action`、`--drop-missing-how`、`--impute`、`--alpha`。
- 新增 `tests/test_stats_toolkit.py`、回归/SQLite 示例、`README.md`、`LICENSE`、`CHANGELOG.md`；明确缺包时的行为说明。

## 1.1.0 (2026-12-14)

- 修复 `detect_outliers` 含缺失列时的索引长度错误；`detect_missing` 报告数值列缺失哨兵候选（`-999/-9999/999/9999/99999`），`clean_table(numeric_sentinels=...)` 显式转换并记账。
- 补齐配对 t、Wilcoxon、卡方、Fisher、OR+CI、Cramér's V、Friedman、重复测量 ANOVA、Holm/BH-FDR 校正。
- `normality`：n<3 标 `n_too_small`；n>5000 用 D'Agostino K²。`correlation(method="auto")` 按正态性自动选 Pearson/Spearman。
- 默认"轻干预"：异常值默认只标记（flag-only），完全重复默认只报告不删除（区分重复录入与独立观测）。
- `code-templates.py` 更名为可 `import` 的 `stats_toolkit.py`；新增 `run_case.py`、`load_case()`、`ensure_contract_fields()`、`examples/`；SKILL.md 增加七类情形索引与降级代码骨架。
- 极小 p 值不再被 round 成 0.0（科学计数法保留有效数字）。

## 1.0.0 (2026-12-14)

- 初始版本：SKILL.md（方法决策表、13 步工作流、异常处理矩阵）、Python 统计模板、输出契约、提交说明。
