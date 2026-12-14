#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_case.py — 一键入口：读取 /input/case.json（或指定路径），按 stats_toolkit 的标准流程
完成清洗、描述统计、假设检验、推断/回归、效应量、置信区间、图表与 result.json。

用法：
    python references/run_case.py --case /input/case.json --input-dir /input --out /app/output
    python references/run_case.py --case case.json --group-col species --target-col sepal_width --out out/
    python references/run_case.py --case case.json --analysis regression --y-col strength \
        --x-cols cement,slag,ash,water,age --out out/
    python references/run_case.py --case case.json --numeric-sentinels -999 --outlier-action flag --out out/

说明：
- 支持 analysis.type: group_comparison | correlation | regression（可从命令行或 case.json 的
  analysis 字段给出；未给出时按列类型启发式推断分组列/结果列，并如实标注
  "由启发式推断，需人工确认"，status=partial）。
- 任何分析异常都会被捕获并写入 status=partial 的 result.json（不崩溃、不伪造）。
- result.json 会写入 evidence（证据/来源定位）、decision_trace、contract_check。
- 缺省为"轻干预"：缺失哨兵只归一化字符串型；异常值只标记；完全重复只报告。
  通过命令行参数显式触发清洗动作（见 --help）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import stats_toolkit as st  # noqa: E402


def _csv_list(s):
    if not s:
        return []
    if isinstance(s, (list, tuple)):
        return [str(x).strip() for x in s if str(x).strip()]
    return [x.strip() for x in str(s).split(",") if x.strip()]


def _ev(claim: str, source: str, location: str) -> dict:
    return {"claim": claim, "source": str(source), "location": location}


def _fmt_p(p) -> str:
    if p is None:
        return "NA"
    try:
        return f"{float(p):.4g}"
    except Exception:
        return str(p)


def _find_data_file(case: dict, input_dir: str, explicit: str | None) -> str | None:
    if explicit and os.path.exists(explicit):
        return explicit
    for f in case.get("data_files", []):
        cand = f if os.path.isabs(f) else os.path.join(input_dir, f)
        if os.path.exists(cand):
            return cand
    if os.path.isdir(input_dir):
        for name in sorted(os.listdir(input_dir)):
            if name.lower().endswith((".csv", ".tsv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3")):
                return os.path.join(input_dir, name)
    return None


def _load_data(path: str) -> tuple[pd.DataFrame, dict]:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".db", ".sqlite", ".sqlite3"):
        import sqlite3
        schema = st.sqlite_schema(path)
        tables = [t for t, info in schema.items() if info.get("rowcount", 0) > 0]
        if not tables:
            raise RuntimeError("SQLite 数据库中没有非空表")
        t = tables[0]
        con = sqlite3.connect(path)
        try:
            df = pd.read_sql_query(f'SELECT * FROM "{t}"', con)
        finally:
            con.close()
        return df, {"source": "sqlite", "table": t, "schema": schema}
    return st.load_table(path), {"source": "table", "path": path}


def _guess_columns(df: pd.DataFrame, raw: dict | None) -> tuple[str | None, str | None, list[str]]:
    """从 case.json 的常见键或数据形态推断 group_col / target_col；返回推断说明。"""
    notes: list[str] = []
    group_col = target_col = None
    raw = raw or {}
    analysis = raw.get("analysis") if isinstance(raw.get("analysis"), dict) else {}
    for src in (raw, analysis):
        for k in ("group_column", "group_col", "group", "分组列", "grouping"):
            v = src.get(k)
            if isinstance(v, str) and v in df.columns:
                group_col = v
        for k in ("target_column", "target_col", "target", "outcome", "result_column", "指标", "结果列"):
            v = src.get(k)
            if isinstance(v, str) and v in df.columns:
                target_col = v
    if group_col is None or target_col is None:
        str_cat = [c for c in df.columns
                   if (not pd.api.types.is_numeric_dtype(df[c])) and 2 <= df[c].nunique(dropna=True) <= 20]
        num_cat = [c for c in df.columns
                   if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
                   and 2 <= df[c].nunique(dropna=True) <= 6]
        num_cont = [c for c in df.columns
                    if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
                    and df[c].nunique(dropna=True) > 6]
        num_any = [c for c in df.columns
                   if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
        if group_col is None and (str_cat or num_cat):
            group_col = (str_cat or num_cat)[-1]
            notes.append(f"通过启发式规则选择分类列 '{group_col}' 作为分组列（需人工确认）")
        if target_col is None:
            cands = [c for c in (num_cont or num_any) if c != group_col]
            if cands:
                target_col = cands[0]
                notes.append(f"通过启发式规则选择数值列 '{target_col}' 作为结果变量（需人工确认）")
        if group_col and target_col and df[group_col].nunique(dropna=True) < 2:
            notes.append(f"分组列 '{group_col}' 只有 1 个水平，无法比较，需要人工指定")
    return group_col, target_col, notes


def _interpret_group(labels, test_name: str, p, primary: dict | None, alpha: float) -> str:
    sig = "有" if (p is not None and float(p) < alpha) else "无"
    primary = primary or {}
    eff_txt = ""
    if primary.get("name"):
        eff_txt = f"；{primary['name']}={primary.get('value')}"
        if primary.get("ci_low") is not None:
            eff_txt += f"（95% CI [{primary.get('ci_low')}, {primary.get('ci_high')}]）"
        if primary.get("interpretation"):
            eff_txt += f"，效应量级别：{primary['interpretation']}"
    return (f"在 α={alpha} 下，{len(labels)} 组（{', '.join(map(str, labels))}）比较结果显示组间差异{sig}统计学意义"
            f"（{test_name}, p={_fmt_p(p)}{eff_txt}）。"
            "是否具有实际意义需结合领域最小重要差值判断；统计不显著不等于证明无差异。")


def _primary_effect(name: str, value, direction: str = None, ci_low=None, ci_high=None) -> dict:
    return {"name": name, "value": value, "direction": direction,
            "ci_low": ci_low, "ci_high": ci_high,
            "interpretation": st.interpret_effect_size(name, value)}


def _ci_block(target: str, alpha: float, low, high) -> dict:
    return {"target": target, "alpha": alpha, "low": low, "high": high,
            "meaning": f"该区间是参数估计的 {int(round((1 - alpha) * 100))}% 置信区间：重复抽样下约 "
                       f"{int(round((1 - alpha) * 100))}% 的此类区间会包含真实参数；它不是个体取值范围。"}


def run(args) -> int:
    os.makedirs(args.out, exist_ok=True)
    alpha = float(getattr(args, "alpha", 0.05) or 0.05)
    env = st.record_environment(seed=args.seed)
    case = st.load_case(args.case)
    input_dir = args.input_dir or os.path.dirname(os.path.abspath(args.case))
    raw = case.get("raw") or {}
    case_id = args.case_id or case.get("case_id") or os.path.splitext(os.path.basename(args.case))[0]
    trace: list[str] = []
    warnings: list[str] = []
    needs_review: list[str] = []
    evidence: list[dict] = []
    assumptions: dict = {}
    inference: dict = {}
    effect_sizes: dict = {}
    confidence_intervals: dict = {}
    charts: list[str] = []
    interpretation = ""
    status = "complete"

    if env.get("missing_packages"):
        warnings.append("缺少依赖包：" + ", ".join(env["missing_packages"]) +
                        "；相关方法可能报错（错误会被记录，不伪造结果）")
        needs_review.append("依赖包缺失：" + ", ".join(env["missing_packages"]))

    data_path = _find_data_file(case, input_dir, args.data)
    if not data_path:
        res = st.build_result(case_id, status="failed",
                              input_meta={"case": args.case, "input_dir": input_dir},
                              warnings=["未找到数据文件"],
                              needs_human_review=["请确认数据文件路径（--data）"],
                              reproducibility=env)
        st.write_result(res, os.path.join(args.out, "result.json"))
        print(json.dumps({"status": "failed", "reason": "data file not found"}, ensure_ascii=False))
        return 2

    try:
        df, data_meta = _load_data(data_path)
    except Exception as e:
        res = st.build_result(case_id, status="failed",
                              input_meta={"data_file": data_path},
                              warnings=[f"数据读取失败：{type(e).__name__}: {e}"],
                              needs_human_review=["请检查数据文件格式/编码"],
                              reproducibility=env)
        st.write_result(res, os.path.join(args.out, "result.json"))
        print(json.dumps({"status": "failed", "reason": f"load error: {e}"}, ensure_ascii=False))
        return 2

    n_rows, n_cols = df.shape
    trace.append(f"读取数据：{data_path}（{n_rows} 行 × {n_cols} 列）")
    evidence.append(_ev(f"读取数据 {n_rows} 行 × {n_cols} 列；列：{', '.join(map(str, df.columns))}",
                        data_path, "全表"))
    if data_meta.get("source") == "sqlite":
        trace.append(f"SQLite 表 '{data_meta.get('table')}' 列结构见 input.schema")
        evidence.append(_ev(f"SQLite 表 {data_meta.get('table')} 结构（列/类型/主键/行数）",
                            data_path, "PRAGMA table_info + sqlite_master"))

    # ---------------- 数据质量与清洗 ----------------
    missing = st.detect_missing(df, numeric_sentinels=None)
    dups = st.detect_duplicates(df)
    data_quality = {"missing": missing, "duplicates": dups}
    evidence.append(_ev(f"缺失单元格 {missing['n_missing_cells']} 个；含缺失行 {missing['rows_with_any_missing']} 行",
                        data_path, "detect_missing"))
    evidence.append(_ev(f"完全重复 {dups['exact_duplicates']} 行（涉及），涉及重复多余行 {dups['exact_duplicate_rows_extra']}",
                        data_path, "detect_duplicates"))
    if missing["numeric_sentinel_candidates"]:
        warnings.append("数值列存在疑似缺失编码（-999/999 等），需人工确认后决定是否按缺失处理")
        needs_review.append("数值列缺失编码确认")
    if missing["flags"].get("high_missing_warning"):
        warnings.append("高缺失比例：详见 data_quality.missing.flags")
        needs_review.append("高缺失比例处理策略")
    if dups["exact_duplicates"]:
        warnings.append("存在完全重复行；无样本 ID 时可能是合法独立观测，未自动删除")
        needs_review.append("完全重复行是否为重复录入")

    clean_kwargs: dict = {}
    if args.numeric_sentinels:
        try:
            clean_kwargs["numeric_sentinels"] = [float(x) for x in _csv_list(args.numeric_sentinels)]
        except Exception:
            warnings.append(f"--numeric-sentinels 无法解析为数值：{args.numeric_sentinels}")
    if args.drop_duplicates_keys:
        clean_kwargs["drop_duplicates_keys"] = _csv_list(args.drop_duplicates_keys)
    if args.drop_exact_duplicates:
        clean_kwargs["drop_exact_duplicates"] = True
    if args.drop_missing_how:
        clean_kwargs["drop_missing_how"] = args.drop_missing_how
    if args.impute:
        clean_kwargs["impute"] = args.impute
    if args.outlier_columns:
        clean_kwargs["outliers_columns"] = _csv_list(args.outlier_columns)
        clean_kwargs["outlier_action"] = args.outlier_action

    cleaned, change_log = st.clean_table(df, **clean_kwargs)
    data_quality["change_log"] = change_log
    if change_log:
        trace.append("清洗步骤：" + "; ".join(f"{c.get('step')}({c.get('n_removed', c.get('n_flagged', c.get('n_converted', c.get('n_imputed', ''))))})" for c in change_log))
    cleaned_path = os.path.join(args.out, "cleaned_data.csv")
    cleaned.to_csv(cleaned_path, index=False, encoding="utf-8-sig")
    df = cleaned
    evidence.append(_ev(f"清洗后保存 {len(df)} 行到 cleaned_data.csv；change_log 共 {len(change_log)} 条",
                        cleaned_path, "cleaned_data.csv / result.json:change_log"))

    units = raw.get("units") if isinstance(raw.get("units"), dict) else None
    descriptive = st.describe(df, units=units)
    evidence.append(_ev("每个数值变量的 n/均值/标准差/中位数/分位/偏度/峰度", "result.json", "descriptive"))

    # ---------------- 分析（异常保护：任何错误都写入 result.json，不崩溃） ----------------
    try:
        analysis_cfg = raw.get("analysis") if isinstance(raw.get("analysis"), dict) else {}
        a_type = args.analysis or analysis_cfg.get("type") or None
        is_corr = a_type == "correlation" or (a_type is None and bool(args.x_col and args.y_col))
        is_corr = is_corr and not (a_type == "regression")
        is_reg = a_type == "regression" or (a_type is None and bool(args.y_col and args.x_cols))

        if not is_corr and not is_reg:
            group_col = args.group_col
            target_col = args.target_col
            if not (group_col and target_col):
                g, t, notes = _guess_columns(df, raw)
                group_col = group_col or g
                target_col = target_col or t
                for n in notes:
                    trace.append(n)
                    needs_review.append(n)
                    status = "partial" if status == "complete" else status

            if group_col and target_col and group_col in df.columns and target_col in df.columns:
                assumptions["design"] = {"type": "group_comparison", "group": group_col, "target": target_col}
                sub = df[[group_col, target_col]].copy()
                sub[target_col] = pd.to_numeric(sub[target_col], errors="coerce")
                sub = sub.dropna(subset=[group_col, target_col])
                labels = sorted(sub[group_col].dropna().unique().tolist(), key=str)
                groups = [sub.loc[sub[group_col] == l, target_col].to_numpy(dtype=float) for l in labels]
                k = len(groups)
                if k < 2 or any(len(g) < 2 for g in groups):
                    status = "partial"
                    needs_review.append("组数不足或某组样本量 <2，无法做推断检验")
                    inference = {"test": "none", "reason": "insufficient groups or sample size"}
                else:
                    norm = {str(l): st.normality(g, alpha=alpha) for l, g in zip(labels, groups)}
                    homog = st.variance_homogeneity(groups, alpha=alpha)
                    assumptions["normality"] = norm
                    assumptions["variance_homogeneity"] = homog
                    assumptions["design"].update({"outcome_type": "continuous", "pairing": "independent",
                                                  "n_groups": k})
                    evidence.append(_ev("各组正态性检验：" + "; ".join(
                        f"{n.get('method', 'not_tested')} p={_fmt_p(n.get('p_value'))} ({n.get('conclusion')})"
                        for n in norm.values()),
                        "result.json", "assumptions.normality"))
                    min_group_n = min(len(g) for g in groups)
                    if min_group_n < 5:
                        warnings.append(f"某组样本量 n={min_group_n}（<5）：推断检验结果不稳定，仅作参考")
                        needs_review.append("小样本组（n<5）：请确认是否仅做描述统计")
                        status = "partial" if status == "complete" else status
                    evidence.append(_ev(f"方差齐性 Levene p={_fmt_p(homog.get('levene', {}).get('p_value'))}",
                                        "result.json", "assumptions.variance_homogeneity.levene"))
                    all_normal = all(v["conclusion"] == "normal" for v in norm.values())
                    equal_var = bool(homog.get("levene", {}).get("homogeneous", False))
                    trace.append(f"假设检验：正态性 {[v['conclusion'] for v in norm.values()]}；方差齐性 Levene={equal_var}")
                    zero_var = [str(l) for l, g in zip(labels, groups) if np.std(g, ddof=1) == 0]
                    if zero_var:
                        warnings.append("组内方差为 0：" + ", ".join(zero_var) +
                                        "；参数检验/标准化效应量（Cohen's d）无定义，结果需人工确认")
                        needs_review.append("组内方差为 0 的组：" + ", ".join(zero_var))
                        status = "partial" if status == "complete" else status
                        trace.append("检测到零方差组：" + ", ".join(zero_var))
                    if k == 2:
                        a, b = groups
                        if all_normal:
                            if equal_var:
                                inference = st.student_ttest(a, b, alpha=alpha); chosen = "Student t"
                            else:
                                inference = st.welch_ttest(a, b, alpha=alpha); chosen = "Welch t"
                            cd = st.cohens_d(a, b, hedges=True)
                            dci = st.cohens_d_ci(a, b, alpha=alpha, seed=args.seed)
                            direction = f"{labels[0]} minus {labels[1]}"
                            primary = _primary_effect("cohens_d", cd.get("cohens_d"), direction,
                                                      dci.get("cohens_d_ci_low"), dci.get("cohens_d_ci_high"))
                            effect_sizes = {"primary": primary, "all": {**cd, **dci}}
                            mci = st.mean_diff_ci(a, b, alpha=alpha)
                            cis = {"primary": _ci_block(f"mean difference ({labels[0]} - {labels[1]})", alpha,
                                                        mci.get("ci_low"), mci.get("ci_high")),
                                   "all": {**mci, "group_mean_ci": {str(labels[0]): st.mean_ci(a, alpha),
                                                                    str(labels[1]): st.mean_ci(b, alpha)}}}
                        else:
                            inference = st.mannwhitney(a, b, alpha=alpha); chosen = "Mann-Whitney U"
                            rb = st.rank_biserial(a, b)
                            primary = _primary_effect("rank_biserial_r", rb.get("rank_biserial_r"),
                                                      f"positive means {labels[0]} tends larger than {labels[1]}")
                            effect_sizes = {"primary": primary, "all": {**rb}}
                            med_a = st.bootstrap_ci(a, "median", alpha=alpha, seed=args.seed)
                            med_b = st.bootstrap_ci(b, "median", alpha=alpha, seed=args.seed)
                            cis = {"primary": _ci_block(f"median ({labels[0]})", alpha, med_a.get("ci_low"), med_a.get("ci_high")),
                                   "all": {"median_bootstrap": {str(labels[0]): med_a, str(labels[1]): med_b}}}
                        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha)
                        p = os.path.join(args.out, "group_comparison.png")
                        st.save_group_comparison(groups, [str(l) for l in labels], group_col, target_col, p,
                                                 title=f"{case_id}: {target_col} by {group_col}")
                        charts.append(os.path.basename(p))
                        evidence.append(_ev(f"{chosen}: statistic={inference.get('statistic')}, p={_fmt_p(inference.get('p_value'))}",
                                            "result.json", "inference"))
                        evidence.append(_ev(f"效应量 {primary.get('name')}={primary.get('value')}（{primary.get('interpretation')}）",
                                            "result.json", "effect_sizes.primary"))
                    else:
                        if all_normal and equal_var:
                            inference = st.oneway_anova(groups, alpha=alpha); chosen = "one-way ANOVA"
                            om = st.omega_squared(groups)
                            omci = st.omega_squared_ci(groups, alpha=alpha, seed=args.seed)
                            primary = _primary_effect("omega_squared", om.get("omega_squared"), "omnibus (no direction)",
                                                      omci.get("ci_low"), omci.get("ci_high"))
                            effect_sizes = {"primary": primary,
                                            "all": {**st.eta_squared(groups), **om, "omega_squared_ci": omci}}
                            inference["posthoc"] = st.posthoc_tukey(groups, [str(l) for l in labels], alpha=alpha)
                        else:
                            inference = st.kruskal_wallis(groups, alpha=alpha); chosen = "Kruskal-Wallis H"
                            eps = st.epsilon_squared(groups)
                            primary = _primary_effect("epsilon_squared", eps.get("epsilon_squared"), "omnibus (no direction)")
                            effect_sizes = {"primary": primary, "all": {**eps, **st.omega_squared(groups),
                                                                          "note": "epsilon_squared 为秩检验效应量；omega_squared 仅供参考"}}
                            inference["posthoc"] = st.posthoc_dunn(groups, [str(l) for l in labels])
                        if inference.get("p_value") is not None and float(inference["p_value"]) < alpha:
                            cis = {"all": {"group_mean_ci": {str(l): st.mean_ci(g, alpha) for l, g in zip(labels, groups)}},
                                   "note": "组均值 95% CI；两两差异的区间估计见 inference.posthoc（Tukey CI）"}
                        else:
                            cis = {"all": {"group_mean_ci": {str(l): st.mean_ci(g, alpha) for l, g in zip(labels, groups)}}}
                        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha)
                        p = os.path.join(args.out, "group_comparison.png")
                        st.save_group_comparison(groups, [str(l) for l in labels], group_col, target_col, p,
                                                 title=f"{case_id}: {target_col} by {group_col}")
                        charts.append(os.path.basename(p))
                        evidence.append(_ev(f"{chosen}: statistic={inference.get('statistic')}, p={_fmt_p(inference.get('p_value'))}",
                                            "result.json", "inference"))
                        evidence.append(_ev(f"效应量 {primary.get('name')}={primary.get('value')}（{primary.get('interpretation')}）",
                                            "result.json", "effect_sizes.primary"))
                        if inference.get("posthoc", {}).get("pairs"):
                            evidence.append(_ev("后验两两比较（校正后 p）", "result.json", "inference.posthoc.pairs"))
                    if charts:
                        evidence.append(_ev("组间比较图（小提琴+抖动散点+均值 95% CI）", os.path.join(args.out, charts[-1]), "charts"))
            else:
                status = "partial"
                needs_review.append("未能自动识别分析类型/分组列/结果变量；已输出描述统计，请人工指定 --group-col/--target-col")
                trace.append("仅完成描述统计（分析目标未识别）")

        elif is_corr:
            x_col = args.x_col or analysis_cfg.get("x") or analysis_cfg.get("x_column") or target_col
            y_col = args.y_col or analysis_cfg.get("y") or analysis_cfg.get("y_column")
            if not (x_col and y_col):
                g, t, notes = _guess_columns(df, raw)
                for n in notes:
                    trace.append(n); needs_review.append(n)
                x_col = x_col or t
                num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and c != x_col]
                y_col = y_col or (num[0] if num else None)
                status = "partial"
                needs_review.append("相关分析的 x/y 列由启发式推断（需人工确认）")
            if x_col in df.columns and y_col in df.columns:
                assumptions["design"] = {"type": "correlation", "x": x_col, "y": y_col}
                inference = st.correlation(df[x_col], df[y_col], method="auto", alpha=alpha)
                rname = "pearson_r" if inference.get("method") == "Pearson" else (
                    "spearman_rho" if inference.get("method") == "Spearman" else "kendall_tau")
                primary = _primary_effect(rname, inference.get("r"), f"{x_col} vs {y_col}",
                                          inference.get("ci_low"), inference.get("ci_high"))
                effect_sizes = {"primary": primary, "all": {"r": inference.get("r"), "method": inference.get("method")}}
                cis = {"primary": _ci_block(f"correlation ({inference.get('method')}) {x_col} vs {y_col}", alpha,
                                            inference.get("ci_low"), inference.get("ci_high")),
                       "all": {k: inference.get(k) for k in ("ci_low", "ci_high", "alpha") if k in inference}}
                interpretation = (f"{x_col} 与 {y_col} 的 {inference.get('method')} 相关 r={inference.get('r')} "
                                  f"(n={inference.get('n')}, p={_fmt_p(inference.get('p_value'))}, 95% CI "
                                  f"[{inference.get('ci_low')}, {inference.get('ci_high')}])；"
                                  f"效应量级别：{primary.get('interpretation')}。相关不等于因果。")
                trace.append(f"相关分析：{x_col} vs {y_col}，方法自动选择（{inference.get('selection_reason')}）")
                p = os.path.join(args.out, "scatter.png")
                st.save_scatter(df[x_col], df[y_col], x_col, y_col, p, title=f"{case_id}: {x_col} vs {y_col}")
                charts.append(os.path.basename(p))
                evidence.append(_ev(f"{inference.get('method')} 相关：r={inference.get('r')}, p={_fmt_p(inference.get('p_value'))}, n={inference.get('n')}",
                                    "result.json", "inference"))
                evidence.append(_ev("散点图 + 线性拟合线", os.path.join(args.out, charts[-1]), "charts"))
            else:
                status = "partial"
                needs_review.append("相关分析需要明确 --x-col 与 --y-col（且列存在于数据中）")

        elif is_reg:
            y_col = args.y_col or analysis_cfg.get("y") or analysis_cfg.get("y_column") or target_col
            x_cols = _csv_list(args.x_cols) if args.x_cols else (analysis_cfg.get("x") or analysis_cfg.get("x_cols")
                                                                 or analysis_cfg.get("predictors"))
            if isinstance(x_cols, str):
                x_cols = _csv_list(x_cols)
            if not y_col or not x_cols:
                # 启发式：y 取最后一个数值列，x 取其余数值列
                num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
                y_col = y_col or (num[-1] if num else None)
                x_cols = x_cols or [c for c in num if c != y_col]
                status = "partial"
                needs_review.append("回归的 y/x 列由启发式推断（需人工确认）")
                trace.append(f"回归启发式列选择：y={y_col}, x={x_cols}")
            if y_col in df.columns and x_cols:
                assumptions["design"] = {"type": "regression", "y": y_col, "x": list(x_cols)}
                inference = st.linear_regression(df, y_col, list(x_cols), alpha=alpha)
                if inference.get("error"):
                    status = "partial"
                    warnings.append("回归失败：" + str(inference.get("error")))
                    needs_review.append("回归失败，请检查列类型/缺失/共线性")
                else:
                    r2 = inference.get("r2")
                    primary = _primary_effect("r_squared", r2, "variance explained (omnibus)")
                    effect_sizes = {"primary": primary,
                                    "all": {"r2": r2, "adj_r2": inference.get("adj_r2")}}
                    conf = [{"term": c["term"], "ci_low": c["ci_low"], "ci_high": c["ci_high"]}
                            for c in inference.get("coefficients", [])]
                    cis = {"coefficients": conf, "alpha": alpha,
                           "meaning": f"各回归系数的 {int(round((1 - alpha) * 100))}% 置信区间；不包含 0 对应 p<{alpha}。"}
                    interpretation = (f"OLS 回归（n={inference.get('n_used')}）：R²={r2}，调整 R²={inference.get('adj_r2')}，"
                                      f"整体 F={inference.get('f_statistic')} (p={_fmt_p(inference.get('f_p_value'))})。"
                                      "系数方向与大小见 inference.coefficients；是否具有实际意义需结合领域阈值，"
                                      "并检查残差正态性/同方差/VIF 诊断。")
                    trace.append(f"回归：y={y_col}, x={x_cols}；R²={r2}, adj R²={inference.get('adj_r2')}")
                    evidence.append(_ev(f"OLS 回归 R²={r2}, adjR²={inference.get('adj_r2')}, n={inference.get('n_used')}",
                                        "result.json", "inference"))
                    for c in inference.get("coefficients", [])[:8]:
                        evidence.append(_ev(f"系数 {c['term']}={c['coef']} (95% CI [{c['ci_low']}, {c['ci_high']}], p={_fmt_p(c['p_value'])})",
                                            "result.json", f"inference.coefficients[{c['term']}]"))
                    num_x = [c for c in x_cols if c in df.columns and pd.api.types.is_numeric_dtype(df[c])]
                    if num_x:
                        p = os.path.join(args.out, "regression_scatter.png")
                        st.save_scatter(df[num_x[0]], df[y_col], num_x[0], y_col, p,
                                        title=f"{case_id}: {y_col} vs {num_x[0]}")
                        charts.append(os.path.basename(p))
                        evidence.append(_ev(f"散点图 {y_col} vs {num_x[0]}", os.path.join(args.out, charts[-1]), "charts"))
            else:
                status = "partial"
                needs_review.append("回归分析需要明确 --y-col 与 --x-cols（且列存在于数据中）")

    except Exception as e:
        status = "partial"
        warnings.append(f"分析过程出现异常：{type(e).__name__}: {e}")
        trace.append(f"异常：{type(e).__name__}: {e}")
        inference = {"test": "error", "error": f"{type(e).__name__}: {e}"}
        if not interpretation:
            interpretation = "分析过程出现异常，已保留数据质量与描述统计结果；请查看 warnings 后重跑。"

    # ---------------- 组装 result.json ----------------
    result = st.build_result(
        case_id, status=status,
        input_meta={"case": args.case, "case_found": case.get("found"), "data_file": data_path, **data_meta},
        data_quality=data_quality, descriptive=descriptive, assumptions=assumptions,
        inference=inference, effect_sizes=effect_sizes, confidence_intervals=confidence_intervals,
        interpretation=interpretation, charts=charts,
        reproducibility={**env, "script_path": os.path.abspath(__file__),
                         "cleaned_data_path": cleaned_path,
                         "log_path": os.path.join(args.out, "run.log")},
        uncertainty=["自动分析的类型/列选择由启发式推断，需人工核对（见 decision_trace）"] if status == "partial" else [],
        warnings=warnings, needs_human_review=needs_review,
    )
    result["evidence"] = evidence
    result["decision_trace"] = trace
    result["generated_at"] = datetime.now(timezone.utc).isoformat()
    result["contract_check"] = st.ensure_contract_fields(result, case.get("output_contract")) \
        if case.get("output_contract") is not None else {"checked": False, "missing": []}
    if result["contract_check"].get("missing"):
        for f in result["contract_check"]["missing"]:
            if f not in result:
                result[f] = None
        result["warnings"].append("output_contract 缺失字段已置 null 占位："
                                  + ", ".join(result["contract_check"]["missing"]))
        result["status"] = "partial"
        result["needs_human_review"].append("请补齐 output_contract 中为 null 的字段")
    st.write_result(result, os.path.join(args.out, "result.json"))
    with open(os.path.join(args.out, "run.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(trace) + "\n")
    print(json.dumps({"status": result["status"], "case_id": case_id, "out": args.out,
                      "charts": charts}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="统计分析与结果解读：一键入口")
    p.add_argument("--case", default="/input/case.json", help="case.json 路径")
    p.add_argument("--input-dir", default=None, help="输入目录（默认 case.json 所在目录）")
    p.add_argument("--out", default="/app/output", help="输出目录")
    p.add_argument("--data", default=None, help="显式指定数据文件")
    p.add_argument("--case-id", default=None)
    p.add_argument("--analysis", default=None, choices=["group_comparison", "correlation", "regression"])
    p.add_argument("--alpha", type=float, default=0.05, help="显著性水平（默认 0.05）")
    p.add_argument("--group-col", default=None)
    p.add_argument("--target-col", default=None)
    p.add_argument("--x-col", default=None)
    p.add_argument("--y-col", default=None)
    p.add_argument("--x-cols", default=None, help="回归预测变量，逗号分隔")
    p.add_argument("--seed", type=int, default=0)
    # 清洗参数（默认轻干预；显式传入才执行修改）
    p.add_argument("--numeric-sentinels", default=None, help="数值缺失编码，逗号分隔，如 -999,9999")
    p.add_argument("--drop-duplicates-keys", default=None, help="按这些列去重，逗号分隔（建议样本 ID）")
    p.add_argument("--drop-exact-duplicates", action="store_true", help="删除完全重复行（已确认是重复录入时）")
    p.add_argument("--outlier-columns", default=None, help="做异常值检测/处理的列，逗号分隔")
    p.add_argument("--outlier-action", default="flag", choices=["flag", "winsorize", "drop", "keep"],
                   help="异常值动作（默认 flag 只标记）")
    p.add_argument("--drop-missing-how", default=None, choices=["any", "all"], help="整行删除缺失")
    p.add_argument("--impute", default=None, choices=["mean", "median", "mode"], help="缺失插补（记录在 change_log）")
    return p


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
