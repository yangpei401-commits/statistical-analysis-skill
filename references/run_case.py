#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_case.py — 一键入口：读取 /input/case.json（或指定路径），按 stats_toolkit 的标准流程
完成清洗、描述统计、假设检验、效应量、置信区间、图表与 result.json。

用法：
    python references/run_case.py --case /input/case.json --input-dir /input --out /app/output
    python references/run_case.py --case case.json --group-col species --target-col sepal_width --out out/

说明：
- 自动识别列（group_col / target_col）会在 result.json 的 decision_trace 与
  needs_human_review 中如实标注"由启发式推断，需人工确认"；显式给出（命令行或
  case.json 的 analysis 字段）则视为确定。
- 不做任何编造：数据文件找不到/解析失败时输出 status=failed 的 result.json 并说明。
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
        schema = st.sqlite_schema(path)
        tables = [t for t, info in schema.items() if info.get("rowcount", 0) > 0]
        if not tables:
            raise RuntimeError("SQLite 数据库中没有非空表")
        t = tables[0]
        df = pd.read_sql_query(f'SELECT * FROM "{t}"', __import__("sqlite3").connect(path))
        return df, {"source": "sqlite", "table": t, "schema": schema}
    return st.load_table(path), {"source": "table", "path": path}


def _is_categorical(s: pd.Series) -> bool:
    return (not pd.api.types.is_numeric_dtype(s)) or pd.api.types.is_bool_dtype(s) or \
           (pd.api.types.is_numeric_dtype(s) and s.nunique(dropna=True) <= 6)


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


def _interpret_group(k: int, labels, test_name: str, p: float, eff: dict) -> str:
    sig = "有" if p < 0.05 else "无"
    eff_val = None
    for key in ("cohens_d", "hedges_g", "omega_squared", "eta_squared", "rank_biserial_r"):
        if isinstance(eff.get(key), (int, float)):
            eff_val = f"{key}={eff[key]}"
            break
    return (f"在 α=0.05 下，{k} 组（{', '.join(map(str, labels))}）比较结果显示组间差异{sig}统计学意义"
            f"（{test_name}, p={p:.4g}；{eff_val or '效应量见 effect_sizes'}）。"
            "是否具有实际意义需结合领域最小重要差值判断。")
                                       

def run(args) -> int:
    os.makedirs(args.out, exist_ok=True)
    env = st.record_environment(seed=args.seed)
    case = st.load_case(args.case)
    input_dir = args.input_dir or os.path.dirname(os.path.abspath(args.case))
    raw = case.get("raw") or {}
    case_id = args.case_id or case.get("case_id") or os.path.splitext(os.path.basename(args.case))[0]
    trace: list[str] = []
    warnings: list[str] = []
    needs_review: list[str] = []

    data_path = _find_data_file(case, input_dir, args.data)
    if not data_path:
        res = st.build_result(case_id, status="failed",
                              input_meta={"case": args.case, "input_dir": input_dir},
                              warnings=["未找到数据文件"],
                              needs_human_review=["请确认数据文件路径（--data）"],
                              reproducibility=env)
        st.write_result(res, os.path.join(args.out, "result.json"))
        print(json.dumps({"status": "failed", "reason": "data file not found"}))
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
        print(json.dumps({"status": "failed", "reason": f"load error: {e}"}))
        return 2

    trace.append(f"读取数据：{data_path}（{df.shape[0]} 行 × {df.shape[1]} 列）")
    missing = st.detect_missing(df, numeric_sentinels=None)
    dups = st.detect_duplicates(df)
    data_quality = {"missing": missing, "duplicates": dups}
    if missing["numeric_sentinel_candidates"]:
        warnings.append("数值列存在疑似缺失编码（-999/999 等），需人工确认后决定是否按缺失处理")
        needs_review.append("数值列缺失编码确认")
    if dups["exact_duplicates"]:
        warnings.append("存在完全重复行；无样本 ID 时可能是合法独立观测，未自动删除")
        needs_review.append("完全重复行是否为重复录入")

    cleaned, change_log = st.clean_table(df)  # 默认轻干预：只归一化字符串缺失符，不删不改
    data_quality["change_log"] = change_log
    cleaned_path = os.path.join(args.out, "cleaned_data.csv")
    cleaned.to_csv(cleaned_path, index=False, encoding="utf-8-sig")
    df = cleaned

    descriptive = st.describe(df)
    assumptions: dict = {}
    inference: dict = {}
    effect_sizes: dict = {}
    cis: dict = {}
    charts: list[str] = []
    interpretation = ""
    status = "complete"

    analysis_cfg = raw.get("analysis") if isinstance(raw.get("analysis"), dict) else {}
    a_type = args.analysis or analysis_cfg.get("type") or None
    is_corr = a_type == "correlation" or (a_type is None and bool(args.x_col and args.y_col))
    group_col = args.group_col
    target_col = args.target_col
    if not is_corr and not (group_col and target_col):
        g, t, notes = _guess_columns(df, raw)
        group_col = group_col or g
        target_col = target_col or t
        for n in notes:
            trace.append(n)
            needs_review.append(n)
            status = "partial" if status == "complete" else status

    if is_corr:
        x_col = args.x_col or analysis_cfg.get("x") or target_col
        y_col = args.y_col or analysis_cfg.get("y")
        if x_col and y_col and x_col in df.columns and y_col in df.columns:
            assumptions["design"] = {"type": "correlation", "x": x_col, "y": y_col}
            inference = st.correlation(df[x_col], df[y_col], method="auto")
            effect_sizes = {"r": inference.get("r"), "method": inference.get("method")}
            cis = {k: inference.get(k) for k in ("ci_low", "ci_high", "alpha")}
            interpretation = (f"{x_col} 与 {y_col} 的{inference.get('method')}相关 r={inference.get('r')} "
                              f"(p={inference.get('p_value')}, 95% CI [{inference.get('ci_low')}, {inference.get('ci_high')}])。")
            p = os.path.join(args.out, "scatter.png")
            st.save_scatter(df[x_col], df[y_col], x_col, y_col, p, title=f"{case_id}: {x_col} vs {y_col}")
            charts.append(os.path.basename(p))
            trace.append(f"相关分析：{x_col} vs {y_col}，方法自动选择（{inference.get('selection_reason')}）")
        else:
            status = "partial"
            needs_review.append("相关分析需要明确 x_col 与 y_col")
    elif group_col and target_col and group_col in df.columns and target_col in df.columns:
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
            norm = {str(l): st.normality(g) for l, g in zip(labels, groups)}
            homog = st.variance_homogeneity(groups) if k >= 2 else {}
            assumptions["normality"] = norm
            assumptions["variance_homogeneity"] = homog
            all_normal = all(v["conclusion"] == "normal" for v in norm.values())
            equal_var = bool(homog.get("levene", {}).get("homogeneous", False))
            trace.append(f"假设检验：正态性 {[v['conclusion'] for v in norm.values()]}；"
                         f"方差齐性 Levene={equal_var}")
            if k == 2:
                a, b = groups
                if all_normal:
                    if equal_var:
                        inference = st.student_ttest(a, b); chosen = "Student t"
                    else:
                        inference = st.welch_ttest(a, b); chosen = "Welch t"
                    effect_sizes = {**st.cohens_d(a, b, hedges=True), **st.cohens_d_ci(a, b, seed=args.seed)}
                    cis = st.mean_diff_ci(a, b)
                else:
                    inference = st.mannwhitney(a, b); chosen = "Mann-Whitney U"
                    effect_sizes = st.rank_biserial(a, b)
                    cis = {"median_diff_bootstrap": st.bootstrap_ci(a, "median", seed=args.seed),
                           "second_group_median_bootstrap": st.bootstrap_ci(b, "median", seed=args.seed)}
                interpretation = _interpret_group(k, labels, chosen, inference["p_value"], effect_sizes)
                p = os.path.join(args.out, "group_comparison.png")
                st.save_group_comparison(groups, [str(l) for l in labels], group_col, target_col, p,
                                         title=f"{case_id}: {target_col} by {group_col}")
                charts.append(os.path.basename(p))
            else:
                if all_normal and equal_var:
                    inference = st.oneway_anova(groups); chosen = "one-way ANOVA"
                    effect_sizes = {**st.eta_squared(groups), **st.omega_squared(groups)}
                    inference["posthoc"] = st.posthoc_tukey(groups, [str(l) for l in labels])
                else:
                    inference = st.kruskal_wallis(groups); chosen = "Kruskal-Wallis H"
                    effect_sizes = st.omega_squared(groups)
                    effect_sizes["note"] = "omega_squared 在秩检验下仅供参考；成对效应量用 rank_biserial"
                    inference["posthoc"] = st.posthoc_dunn(groups, [str(l) for l in labels])
                if inference["p_value"] < 0.05:
                    cis = {"group_mean_ci": {str(l): st.mean_ci(g) for l, g in zip(labels, groups)}}
                interpretation = _interpret_group(k, labels, chosen, inference["p_value"], effect_sizes)
                p = os.path.join(args.out, "group_comparison.png")
                st.save_group_comparison(groups, [str(l) for l in labels], group_col, target_col, p,
                                         title=f"{case_id}: {target_col} by {group_col}")
                charts.append(os.path.basename(p))
            trace.append(f"方法：{inference.get('test')}；效应量：{list(effect_sizes)}")
    else:
        status = "partial"
        needs_review.append("未能自动识别分析类型/分组列/结果变量；已输出描述统计，请人工指定 --group-col/--target-col")
        trace.append("仅完成描述统计（分析目标未识别）")

    result = st.build_result(
        case_id, status=status,
        input_meta={"case": args.case, "case_found": case.get("found"), "data_file": data_path, **data_meta},
        data_quality=data_quality, descriptive=descriptive, assumptions=assumptions,
        inference=inference, effect_sizes=effect_sizes, confidence_intervals=cis,
        interpretation=interpretation, charts=charts,
        reproducibility={**env, "script_path": os.path.abspath(__file__),
                         "cleaned_data_path": cleaned_path,
                         "log_path": os.path.join(args.out, "run.log")},
        uncertainty=["自动分析的类型/列选择由启发式推断，需人工核对（见 decision_trace）"] if status == "partial" else [],
        warnings=warnings, needs_human_review=needs_review,
    )
    result["decision_trace"] = trace
    result["generated_at"] = datetime.now(timezone.utc).isoformat()
    if case.get("output_contract") is not None:
        result["contract_check"] = st.ensure_contract_fields(result, case.get("output_contract"))
        if result["contract_check"].get("missing"):
            status = "partial"
            result["status"] = status
            result["warnings"].append("output_contract 缺失字段：" + ", ".join(result["contract_check"]["missing"]))
    st.write_result(result, os.path.join(args.out, "result.json"))
    with open(os.path.join(args.out, "run.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(trace) + "\n")
    print(json.dumps({"status": result["status"], "case_id": case_id, "out": args.out,
                      "chars": len(json.dumps(result, ensure_ascii=False))}, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="统计分析与结果解读：一键入口")
    p.add_argument("--case", default="/input/case.json", help="case.json 路径")
    p.add_argument("--input-dir", default=None, help="输入目录（默认 case.json 所在目录）")
    p.add_argument("--out", default="/app/output", help="输出目录")
    p.add_argument("--data", default=None, help="显式指定数据文件")
    p.add_argument("--case-id", default=None)
    p.add_argument("--analysis", default=None, choices=["group_comparison", "correlation"])
    p.add_argument("--group-col", default=None)
    p.add_argument("--target-col", default=None)
    p.add_argument("--x-col", default=None)
    p.add_argument("--y-col", default=None)
    p.add_argument("--seed", type=int, default=0)
    return p


if __name__ == "__main__":
    sys.exit(run(build_parser().parse_args()))
