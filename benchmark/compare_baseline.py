#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对照演示：同一份数据、同一个问题下，"常见误用做法（naive baseline）"与 Skill 流程的差异。

说明（重要）：
- 使用脚本内生成的合成"脏数据"（3 组、缺失、重复行、极端值），**不依赖网络/外部数据**；
- naive baseline 是对常见误用的示例实现（缺失当 0、重复不查、两两 t 检验不校正、只报 p），
  不是任何真实 Agent 的输出；
- Skill 流程调用 references/stats_toolkit.py 完成检测、假设检验、效应量、CI、多重校正与审计；
- 输出 Markdown 对照表（默认 benchmark/example_comparison.md），属于**示意演示**，
  不构成官方评分或正式案例结果。

用法：
    python benchmark/compare_baseline.py
    python benchmark/compare_baseline.py --out benchmark/example_comparison.md
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd
from scipy import stats

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
if REF not in sys.path:
    sys.path.insert(0, REF)
import stats_toolkit as st  # noqa: E402


def make_dirty_data(seed: int = 20261215) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    sid = 0
    for g, mu, n in (("A", 10.0, 36), ("B", 10.6, 36), ("C", 13.5, 36)):
        y = rng.normal(mu, 1.5, n)
        for v in y:
            sid += 1
            rows.append({"subject_id": sid, "group": g, "y": round(float(v), 3)})
    df = pd.DataFrame(rows)
    # 人为注入：缺失（约 8%）、完全重复 4 行（复制同一 subject_id）、极端值 3 个
    idx_missing = rng.choice(df.index, size=9, replace=False)
    df.loc[idx_missing, "y"] = np.nan
    dup_idx = rng.choice(df.index[df["y"].notna()], size=4, replace=False)
    df = pd.concat([df, df.loc[dup_idx]], ignore_index=True)
    ext_idx = rng.choice(df.index[df["y"].notna()], size=3, replace=False)
    df.loc[ext_idx, "y"] = [26.0, 28.5, 25.0]
    return df


def naive_baseline(df: pd.DataFrame) -> dict:
    """常见误用：缺失当 0 填充；不查重复/异常；三组做 3 次两两 t 检验且不校正；只报 p。"""
    d = df.copy()
    d["y"] = pd.to_numeric(d["y"], errors="coerce").fillna(0.0)
    groups = {g: d.loc[d["group"] == g, "y"].to_numpy(dtype=float) for g in sorted(d["group"].unique())}
    labels = list(groups)
    pairwise = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            t, p = stats.ttest_ind(groups[labels[i]], groups[labels[j]], equal_var=True)
            pairwise.append({"pair": f"{labels[i]} vs {labels[j]}", "p_raw": float(p),
                             "significant_uncorrected": bool(p < 0.05)})
    return {"n_rows": int(len(d)), "n_missing_filled_with_zero": int(df["y"].isna().sum()),
            "pairwise_t": pairwise}


def skill_pipeline(df: pd.DataFrame, alpha: float = 0.05, seed: int = 0) -> dict:
    """Skill 流程：检测→轻干预清洗→假设→方法→效应量/CI→多重校正→敏感性→审计。"""
    missing = st.detect_missing(df)
    dups = st.detect_duplicates(df)
    outlier_flags = {}
    for g, sub in df.groupby("group"):
        if pd.api.types.is_numeric_dtype(sub["y"]):
            outlier_flags[str(g)] = st.detect_outliers(sub["y"].dropna(), "iqr")
    cleaned, change_log = st.clean_table(df)
    sub = cleaned[["group", "y"]].copy()
    sub["y"] = pd.to_numeric(sub["y"], errors="coerce")
    sub = sub.dropna(subset=["group", "y"])
    labels = sorted(sub["group"].unique().tolist(), key=str)
    groups = [sub.loc[sub["group"] == l, "y"].to_numpy(dtype=float) for l in labels]
    norm = {str(l): st.normality(g, alpha=alpha) for l, g in zip(labels, groups)}
    homog = st.variance_homogeneity(groups, alpha=alpha)
    all_normal = all(v["conclusion"] == "normal" for v in norm.values())
    equal_var = bool(homog.get("levene", {}).get("homogeneous", False))
    if all_normal and equal_var:
        inf = st.oneway_anova(groups, alpha=alpha)
        eff = st.omega_squared(groups)
        posthoc = st.posthoc_tukey(groups, [str(l) for l in labels], alpha=alpha)
        test_name = "one-way ANOVA"; eff_name = "omega_squared"
    else:
        inf = st.kruskal_wallis(groups, alpha=alpha)
        eff = st.epsilon_squared(groups)
        posthoc = st.posthoc_dunn(groups, [str(l) for l in labels])
        test_name = "Kruskal-Wallis H"; eff_name = "epsilon_squared"
    mean_cis = {str(l): st.mean_ci(g, alpha=alpha) for l, g in zip(labels, groups)}
    # 敏感性：去重后重算
    dedup = sub.drop_duplicates()
    g2 = [dedup.loc[dedup["group"] == l, "y"].to_numpy(dtype=float) for l in labels]
    if all_normal and equal_var:
        inf2 = st.oneway_anova(g2, alpha=alpha)
    else:
        inf2 = st.kruskal_wallis(g2, alpha=alpha)
    # 审计（构造最小结果做一致性自检）
    audit_input = {
        "case_id": "benchmark-demo", "status": "complete",
        "inference": {**inf, "test": test_name, "alpha": alpha, "posthoc": posthoc},
        "assumptions": {"design": {"type": "group_comparison", "n_groups": len(groups)},
                        "normality": norm, "variance_homogeneity": homog},
        "effect_sizes": {"primary": {"name": eff_name, "value": eff.get(eff_name)}},
        "confidence_intervals": {"all": {"group_mean_ci": mean_cis}},
        "data_quality": {"missing": missing, "duplicates": dups, "change_log": change_log},
        "change_log": change_log,
        "analysis_sample": {"n_total": int(len(df)), "n_used": int(len(sub)),
                            "n_excluded": int(len(df) - len(sub))},
        "sensitivity_analysis": {"variants": [{"name": "primary", "p_value": inf.get("p_value")},
                                               {"name": "drop_exact_duplicates", "p_value": inf2.get("p_value")}],
                                  "robust": (inf.get("p_value", 1) < alpha) == (inf2.get("p_value", 1) < alpha)},
        "contract_check": {"checked": False, "missing": []},
    }
    audit = st.audit_result(audit_input)
    return {"missing": missing, "duplicates": dups, "outliers": outlier_flags, "change_log": change_log,
            "n_used": int(len(sub)), "n_excluded": int(len(df) - len(sub)),
            "normality": norm, "homogeneity": homog, "test": test_name, "inference": inf,
            "effect_name": eff_name, "effect": eff, "posthoc": posthoc, "mean_cis": mean_cis,
            "dedup_p": inf2.get("p_value"), "audit": audit}


def _f(x, nd=4):
    try:
        if x is None:
            return "—"
        return f"{float(x):.{nd}g}"
    except Exception:
        return str(x)


def render_comparison(df: pd.DataFrame, naive: dict, skill: dict) -> str:
    L = []
    L.append("# 对照演示：常见误用基线 vs Skill 流程（合成示意数据）")
    L.append("")
    L.append("> **示例说明**：数据由 `benchmark/compare_baseline.py` 用固定种子合成"
             "（3 组 × 36 行 + 注入缺失/重复/极端值），用于演示方法差异；"
             "naive baseline 是常见误用的示例实现，**不是**真实 Agent 输出；"
             "本文件为示意演示，**非**正式案例结果或官方评分。")
    L.append("")
    L.append(f"- 数据规模：{len(df)} 行 × {df.shape[1]} 列；分组 A/B/C，真实均值约 10.0 / 10.6 / 13.5（SD≈1.5）")
    L.append(f"- 注入问题：缺失 {naive['n_missing_filled_with_zero']} 格、完全重复 {skill['duplicates'].get('exact_duplicates')} 行、"
             f"极端值 {sum(v.get('n', 0) for v in skill['outliers'].values())} 个（IQR 规则）")
    L.append("")
    L.append("## 1. 两种做法的关键差异")
    L.append("")
    L.append("| 维度 | naive baseline（常见误用） | Skill 流程 |")
    L.append("|-|-|-|")
    L.append(f"| 缺失值 | 缺失当 0 填充（{naive['n_missing_filled_with_zero']} 格） | 先检测并报告（{skill['missing']['n_missing_cells']} 格），"
             f"分析时成对排除并记入 analysis_sample（n_used={skill['n_used']}） |")
    L.append(f"| 重复行 | 未检查（n={naive['n_rows']}，虚增） | 检测到 {skill['duplicates'].get('exact_duplicates')} 行完全重复（额外 "
             f"{skill['duplicates'].get('exact_duplicate_rows_extra')} 行），默认仅报告；敏感性分析给出删除重复后 p={_f(skill['dedup_p'])} |")
    L.append(f"| 异常值 | 未检查，直接进入均值/t 检验 | 逐组 IQR 识别 "
             f"{sum(v.get('n', 0) for v in skill['outliers'].values())} 个极端值，默认只标记并写入 change_log/敏感性分析 |")
    L.append(f"| 假设检验 | 不做正态性/方差齐性 | Shapiro/Levene 结论：正态={all(v['conclusion']=='normal' for v in skill['normality'].values())}，"
             f"方差齐={skill['homogeneity'].get('levene', {}).get('homogeneous')} |")
    L.append(f"| 方法选择 | 3 次两两 t 检验（未校正） | {skill['test']}（按假设自动选择）+ 后验（{skill['posthoc'].get('method')}） |")
    L.append(f"| 多重比较 | 无校正 | 后验校正后 p（Tukey/Dunn-Holm） |")
    L.append(f"| 效应量/CI | 无 | {skill['effect_name']}={_f(skill['effect'].get(skill['effect_name']))}；组均值 95% CI 见 result |")
    L.append(f"| 质量门禁/证据 | 无 | consistency_checks: {skill['audit']['overall']}（pass={skill['audit']['n_pass']}, "
             f"warn={skill['audit']['n_warn']}, fail={skill['audit']['n_fail']}）；change_log/evidence/decision_trace |")
    L.append("")
    L.append("## 2. naive baseline 的两两 t 检验（未校正）")
    L.append("")
    L.append("| 组对 | 原始 p | 未校正即称显著 |")
    L.append("|-|-|-|")
    for pr in naive["pairwise_t"]:
        L.append(f"| {pr['pair']} | {_f(pr['p_raw'])} | {pr['significant_uncorrected']} |")
    L.append("")
    L.append("## 3. Skill 流程：总体检验与校正后验")
    L.append("")
    L.append(f"- 方法：{skill['test']}；统计量={_f(skill['inference'].get('statistic'))}；p={_f(skill['inference'].get('p_value'))}；"
             f"效应量 {skill['effect_name']}={_f(skill['effect'].get(skill['effect_name']))}")
    L.append("")
    ph = skill["posthoc"]
    L.append(f"| 后验（{ph.get('method')}） | p_raw | p_adjusted | 显著（p<0.05） |")
    L.append("|-|-|-|-|")
    for pr in ph.get("pairs", []):
        pair = pr.get("pair") or f"{pr.get('group1')} vs {pr.get('group2')}"
        p_adj = pr.get("p_adjusted")
        reject = pr.get("reject")
        if reject is None and p_adj is not None:
            reject = bool(p_adj < 0.05)
        L.append(f"| {pair} | {_f(pr.get('p_raw'))} | {_f(p_adj)} | {reject} |")
    L.append("")
    L.append("## 4. 复现")
    L.append("")
    L.append("```bash")
    L.append("python benchmark/compare_baseline.py            # 重新生成本文件")
    L.append("python references/run_case.py --case <case.json> --out out/   # 完整 result.json + report.md")
    L.append("```")
    L.append("")
    L.append("真实流程的完整输出示例见 `examples/`（合成玩具数据）与 `references/output-schema.md`。")
    return "\n".join(L)


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="naive baseline vs Skill 流程（合成示意）")
    ap.add_argument("--out", default=os.path.join(HERE, "example_comparison.md"))
    args = ap.parse_args(argv)
    df = make_dirty_data()
    naive = naive_baseline(df)
    skill = skill_pipeline(df)
    md = render_comparison(df, naive, skill)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"wrote {args.out} ({len(md)} chars)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
