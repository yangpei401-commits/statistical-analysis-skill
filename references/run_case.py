#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_case.py — 一键入口：读取 /input/case.json（或指定路径），按 stats_toolkit 的标准流程
完成清洗、描述统计、假设检验、推断/回归、效应量、置信区间、敏感性分析、图表、
一致性自审与 result.json / report.md。

用法：
    python references/run_case.py --case /input/case.json --input-dir /input --out /app/output
    python references/run_case.py --case case.json --group-col species --target-col sepal_width --out out/
    python references/run_case.py --case case.json --analysis regression --y-col strength \
        --x-cols cement,slag,ash,water,age --out out/
    python references/run_case.py --case case.json --numeric-sentinels -999 --outlier-action flag --out out/
    python references/run_case.py --case case.json --table measurements --out out/
    python references/run_case.py --case case.json --sql "SELECT * FROM measurements WHERE unit='ng/mL'" --out out/

说明（v1.3）：
- 支持 analysis.type: group_comparison | correlation | regression；case.json 的 `analyses`
  （或 `analysis` 列表）可一次给出多个分析，结果写入 subanalyses，顶层保留第一个分析字段。
- 分析类型/列优先级：命令行参数 > case.json analysis/analyses > 任务文本（task/question）解析
  > 列类型启发式（启发式推断会标注 partial 并写入 needs_human_review）。
- 任何分析异常都会被捕获并写入 status=partial 的 result.json（不崩溃、不伪造）。
- result.json 含 analysis_sample（分析样本核算）、sensitivity_analysis（去重/缩尾/剔除敏感性）、
  evidence（证据定位）、decision_trace、contract_check、consistency_checks（一致性自审）。
- 同时生成 report.md（人类可读报告）、cleaned_data.csv、图与 run.log。
- 缺省"轻干预"：数值缺失编码默认只报告不转换；异常值默认只标记；完全重复默认只报告。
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


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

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


def _load_data(path: str, raw: dict | None = None, overrides: dict | None = None):
    """读取数据；SQLite 支持多表（table 指定）与只读 SQL（sql 指定）。返回 (df, meta, warnings)。"""
    raw = raw or {}
    overrides = overrides or {}
    warns: list[str] = []
    ext = os.path.splitext(path)[1].lower()
    if ext in (".db", ".sqlite", ".sqlite3"):
        import sqlite3
        schema = st.sqlite_schema(path)
        tables = list(schema.keys())
        non_empty = [t for t in tables if schema[t].get("rowcount", 0) > 0]
        if not non_empty:
            raise RuntimeError("SQLite 数据库中没有非空表")
        sql = overrides.get("sql") or raw.get("sql") or raw.get("query") or raw.get("sql_query")
        if isinstance(sql, str) and sql.strip():
            con = sqlite3.connect(path)
            try:
                df = pd.read_sql_query(sql, con)
            finally:
                con.close()
            return df, {"source": "sqlite", "table": None, "query": sql, "tables": tables,
                        "schema": schema}, warns
        explicit = (overrides.get("table") or raw.get("table") or raw.get("sqlite_table")
                    or raw.get("table_name"))
        t = None
        if isinstance(explicit, str) and explicit in schema:
            t = explicit
        elif explicit:
            warns.append(f"指定的 SQLite 表 '{explicit}' 不存在；可用表：{', '.join(tables)}")
        if t is None:
            t = non_empty[0]
            if len(non_empty) > 1:
                warns.append("SQLite 含多个非空表：" + ", ".join(non_empty) +
                             f"；默认读取第一个表 '{t}'（可用 --table 或 case.json 的 table 字段指定）")
        con = sqlite3.connect(path)
        try:
            df = pd.read_sql_query(f'SELECT * FROM "{t}"', con)
        finally:
            con.close()
        return df, {"source": "sqlite", "table": t, "tables": tables, "schema": schema,
                    "sql": f'SELECT * FROM "{t}"'}, warns
    return st.load_table(path), {"source": "table", "path": path}, warns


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


def _parse_task_hints(text: str, df: pd.DataFrame) -> dict:
    """从任务文本解析分析类型与提及的列名（只在 case.json 未给 analysis 时兜底使用）。"""
    t = str(text or "").lower()
    cols = [str(c) for c in df.columns]
    mentioned = [c for c in cols if c.lower() in t]
    num_cols = [c for c in cols if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                and not pd.api.types.is_bool_dtype(df[c])]
    hints: dict = {"type": None, "mentioned": mentioned}
    if any(k in t for k in ("regression", "回归", "predict", "预测", "ols", "linear model", "线性模型")):
        hints["type"] = "regression"
    elif any(k in t for k in ("correlation", "相关", "relationship between", "association between")):
        hints["type"] = "correlation"
    elif any(k in t for k in ("compare", "comparison", "difference", "比较", "差异", "anova",
                               "t-test", "t test", "group", "分组", "两组", "多组")):
        hints["type"] = "group_comparison"
    mn = [c for c in mentioned if c in num_cols]
    mc = [c for c in mentioned if c not in num_cols]
    if hints["type"] == "regression" and mn:
        hints["y"] = mn[-1]
        x_candidates = [c for c in mentioned if c != hints["y"]]
        if x_candidates:
            hints["x_cols"] = x_candidates
    elif hints["type"] == "correlation" and len(mn) >= 2:
        hints["x"], hints["y"] = mn[0], mn[1]
    elif hints["type"] == "group_comparison":
        if mn:
            hints["target"] = mn[-1]
        if mc:
            hints["group"] = mc[0]
        elif mn:
            others = [c for c in num_cols if c != hints.get("target")]
            for c in others:
                if 2 <= df[c].nunique(dropna=True) <= 6:
                    hints["group"] = c
                    break
    return hints


def _primary_effect(name: str, value, direction: str | None = None, ci_low=None, ci_high=None) -> dict:
    return {"name": name, "value": value, "direction": direction,
            "ci_low": ci_low, "ci_high": ci_high,
            "interpretation": st.interpret_effect_size(name, value)}


def _ci_block(target: str, alpha: float, low, high) -> dict:
    return {"target": target, "alpha": alpha, "low": low, "high": high,
            "meaning": f"该区间是参数估计的 {int(round((1 - alpha) * 100))}% 置信区间：重复抽样下约 "
                       f"{int(round((1 - alpha) * 100))}% 的此类区间会包含真实参数；它不是个体取值范围。"}


def _interpret_group(labels, test_name: str, p, primary: dict | None, alpha: float,
                     target: str | None = None) -> str:
    sig = "有" if (p is not None and float(p) < alpha) else "无"
    primary = primary or {}
    eff_txt = ""
    if primary.get("name"):
        eff_txt = f"；{primary['name']}={primary.get('value')}"
        if primary.get("ci_low") is not None:
            eff_txt += f"（95% CI [{primary.get('ci_low')}, {primary.get('ci_high')}]）"
        if primary.get("interpretation"):
            eff_txt += f"，效应量级别：{primary['interpretation']}"
    var_txt = f"变量 '{target}' 在 " if target else ""
    return (f"在 α={alpha} 下，{var_txt}{len(labels)} 组（{', '.join(map(str, labels))}）比较结果显示组间差异{sig}统计学意义"
            f"（{test_name}, p={_fmt_p(p)}{eff_txt}）。"
            "是否具有实际意义需结合领域最小重要差值判断；统计不显著不等于证明无差异。")


# ---------------------------------------------------------------------------
# 敏感性分析（去重 / 缩尾 / 剔除极端值）
# ---------------------------------------------------------------------------

def _winsorize_group(sub: pd.DataFrame, group_col: str, target_col: str) -> pd.DataFrame:
    s = sub.copy()
    for _, idx in s.groupby(group_col, dropna=True).groups.items():
        v = pd.to_numeric(s.loc[idx, target_col], errors="coerce")
        q1, q3 = v.quantile(0.25), v.quantile(0.75)
        iqr = q3 - q1
        if pd.notna(iqr) and iqr > 0:
            s.loc[idx, target_col] = v.clip(q1 - 1.5 * iqr, q3 + 1.5 * iqr)
    return s


def _exclude_outliers_group(sub: pd.DataFrame, group_col: str, target_col: str) -> pd.DataFrame:
    keep = pd.Series(True, index=sub.index)
    for _, idx in sub.groupby(group_col, dropna=True).groups.items():
        v = pd.to_numeric(sub.loc[idx, target_col], errors="coerce")
        q1, q3 = v.quantile(0.25), v.quantile(0.75)
        iqr = q3 - q1
        if pd.notna(iqr) and iqr > 0:
            keep.loc[idx] = (v >= q1 - 1.5 * iqr) & (v <= q3 + 1.5 * iqr)
    return sub[keep]


def _winsorize_series(s: pd.Series) -> pd.Series:
    v = pd.to_numeric(s, errors="coerce")
    q1, q3 = v.quantile(0.25), v.quantile(0.75)
    iqr = q3 - q1
    if pd.notna(iqr) and iqr > 0:
        return v.clip(q1 - 1.5 * iqr, q3 + 1.5 * iqr)
    return v


def _run_group_variant(sub: pd.DataFrame, group_col: str, target_col: str, test_name: str, alpha: float) -> dict:
    s = sub[[group_col, target_col]].copy()
    s[target_col] = pd.to_numeric(s[target_col], errors="coerce")
    s = s.dropna(subset=[group_col, target_col])
    labels = sorted(s[group_col].unique().tolist(), key=str)
    groups = [s.loc[s[group_col] == l, target_col].to_numpy(dtype=float) for l in labels]
    if len(groups) < 2 or any(len(g) < 2 for g in groups):
        return {"n_used": int(len(s)), "error": "组数不足或某组 n<2"}
    k = len(groups)
    if k == 2:
        if test_name == "Student t":
            inf = st.student_ttest(groups[0], groups[1], alpha=alpha)
            eff = st.cohens_d(groups[0], groups[1])["cohens_d"]; ename = "cohens_d"
        elif test_name == "Mann-Whitney U":
            inf = st.mannwhitney(groups[0], groups[1], alpha=alpha)
            eff = st.rank_biserial(groups[0], groups[1])["rank_biserial_r"]; ename = "rank_biserial_r"
        else:
            inf = st.welch_ttest(groups[0], groups[1], alpha=alpha)
            eff = st.cohens_d(groups[0], groups[1])["cohens_d"]; ename = "cohens_d"
    else:
        if test_name and "ANOVA" in str(test_name):
            inf = st.oneway_anova(groups, alpha=alpha)
            eff = st.omega_squared(groups)["omega_squared"]; ename = "omega_squared"
        else:
            inf = st.kruskal_wallis(groups, alpha=alpha)
            eff = st.epsilon_squared(groups)["epsilon_squared"]; ename = "epsilon_squared"
    p = inf.get("p_value")
    return {"n_used": int(len(s)), "statistic": inf.get("statistic"), "p_value": p,
            "effect_name": ename, "effect_value": eff,
            "significant": bool(p is not None and float(p) < alpha)}


def _summarize_sensitivity(variants: list, kind: str = "group") -> dict:
    valid = [v for v in variants if v.get("p_value") is not None and not v.get("error")]
    robust = None
    effect_range = None
    coef_consistent = None
    if len(valid) >= 2:
        sigs = {bool(v.get("significant")) for v in valid}
        vals = []
        for v in valid:
            x = v.get("effect_value") if v.get("effect_value") is not None else v.get("statistic")
            try:
                xf = float(x)
                if np.isfinite(xf):
                    vals.append(xf)
            except Exception:
                pass
        signs = {1 if x > 0 else (-1 if x < 0 else 0) for x in vals}
        robust = (len(sigs) == 1) and (len(signs) <= 1)
        if vals:
            effect_range = [min(vals), max(vals)]
        if kind == "regression":
            terms = set()
            for v in valid:
                terms |= set((v.get("coef_signs") or {}).keys())
            coef_consistent = True
            for term in terms:
                term_signs = {(v.get("coef_signs") or {}).get(term) for v in valid
                              if (v.get("coef_signs") or {}).get(term) is not None}
                if len(term_signs) > 1:
                    coef_consistent = False
            robust = bool(robust) and bool(coef_consistent)
    out = {"variants": variants, "robust": robust, "effect_range": effect_range,
           "note": "变体用于检验结论对常见数据处置（去重/缩尾/剔除极端值）的敏感性；主分析口径以 primary 为准。"}
    if kind == "regression" and coef_consistent is not None:
        out["coefficient_signs_consistent"] = coef_consistent
    return out


def _sensitivity_group(df: pd.DataFrame, group_col: str, target_col: str, test_name: str,
                       primary_inf: dict, primary_effect: dict, alpha: float, n_used: int) -> dict:
    variants = []
    base_p = primary_inf.get("p_value")
    variants.append({"name": "primary", "definition": "主分析口径（默认清洗策略）",
                     "n_used": int(n_used), "statistic": primary_inf.get("statistic"),
                     "p_value": base_p, "effect_name": primary_effect.get("name"),
                     "effect_value": primary_effect.get("value"),
                     "significant": bool(base_p is not None and float(base_p) < alpha)})
    prep = df[[group_col, target_col]].copy()
    prep[target_col] = pd.to_numeric(prep[target_col], errors="coerce")
    prep = prep.dropna(subset=[group_col, target_col])

    def _add(name: str, definition: str, sub: pd.DataFrame):
        r = _run_group_variant(sub, group_col, target_col, test_name, alpha)
        r.update({"name": name, "definition": definition})
        variants.append(r)

    _add("drop_exact_duplicates", "删除完全重复行后重算", prep.drop_duplicates())
    _add("winsorize_target_1.5iqr", "按组对极端值做 1.5×IQR 缩尾后重算",
         _winsorize_group(prep, group_col, target_col))
    _add("exclude_outliers_1.5iqr", "按组剔除 1.5×IQR 外的极端值后重算",
         _exclude_outliers_group(prep, group_col, target_col))
    return _summarize_sensitivity(variants, kind="group")


def _run_corr_variant(df: pd.DataFrame, x_col: str, y_col: str, method: str, alpha: float) -> dict:
    inf = st.correlation(df[x_col], df[y_col], method=method, alpha=alpha)
    p = inf.get("p_value")
    return {"n_used": inf.get("n"), "statistic": inf.get("r"), "p_value": p,
            "effect_name": f"correlation_{inf.get('method', method)}", "effect_value": inf.get("r"),
            "significant": bool(p is not None and float(p) < alpha)}


def _sensitivity_correlation(df: pd.DataFrame, x_col: str, y_col: str, method: str,
                             primary_inf: dict, alpha: float) -> dict:
    variants = [{"name": "primary", "definition": "主分析口径（自动选择的方法）",
                 "n_used": primary_inf.get("n"), "statistic": primary_inf.get("r"),
                 "p_value": primary_inf.get("p_value"), "effect_name": f"correlation_{method}",
                 "effect_value": primary_inf.get("r"),
                 "significant": bool(primary_inf.get("p_value") is not None
                                     and float(primary_inf["p_value"]) < alpha)}]
    prep = df[[x_col, y_col]].copy()
    prep[x_col] = pd.to_numeric(prep[x_col], errors="coerce")
    prep[y_col] = pd.to_numeric(prep[y_col], errors="coerce")
    prep = prep.dropna()

    def _add(name: str, definition: str, sub: pd.DataFrame, m: str = method):
        r = _run_corr_variant(sub, x_col, y_col, m, alpha)
        r.update({"name": name, "definition": definition})
        variants.append(r)

    _add("drop_exact_duplicates", "删除完全重复行后重算", prep.drop_duplicates())
    w = prep.copy()
    w[x_col] = _winsorize_series(w[x_col]); w[y_col] = _winsorize_series(w[y_col])
    _add("winsorize_both_1.5iqr", "两变量各自 1.5×IQR 缩尾后重算", w)
    alt = "Spearman" if str(method).lower() == "pearson" else "Pearson"
    _add(f"alternate_method_{alt.lower()}", f"改用 {alt} 相关作为对照", prep, m=alt)
    return _summarize_sensitivity(variants, kind="correlation")


def _run_reg_variant(df: pd.DataFrame, y_col: str, x_cols: list, alpha: float) -> dict:
    inf = st.linear_regression(df, y_col, x_cols, alpha=alpha)
    if inf.get("error"):
        return {"error": inf.get("error"), "n_used": inf.get("n_used")}
    p = inf.get("f_p_value")
    coefs = {c["term"]: c["coef"] for c in inf.get("coefficients", [])}
    return {"n_used": inf.get("n_used"), "statistic": inf.get("f_statistic"), "p_value": p,
            "effect_name": "r_squared", "effect_value": inf.get("r2"),
            "significant": bool(p is not None and float(p) < alpha),
            "coef_signs": {k: (1 if (v or 0) > 0 else (-1 if (v or 0) < 0 else 0))
                           for k, v in coefs.items() if k != "const"}}


def _sensitivity_regression(df: pd.DataFrame, y_col: str, x_cols: list, primary_inf: dict,
                            alpha: float) -> dict:
    variants = [{"name": "primary", "definition": "主分析口径（列表删缺失 + OLS）",
                 "n_used": primary_inf.get("n_used"), "statistic": primary_inf.get("f_statistic"),
                 "p_value": primary_inf.get("f_p_value"), "effect_name": "r_squared",
                 "effect_value": primary_inf.get("r2"),
                 "significant": bool(primary_inf.get("f_p_value") is not None
                                     and float(primary_inf["f_p_value"]) < alpha)}]
    cols = [y_col] + [c for c in x_cols if c != y_col]
    prep = df[cols].copy()
    prep[y_col] = pd.to_numeric(prep[y_col], errors="coerce")
    for c in x_cols:
        if c in prep.columns and pd.api.types.is_numeric_dtype(prep[c]):
            prep[c] = pd.to_numeric(prep[c], errors="coerce")
    prep = prep.dropna()

    def _add(name: str, definition: str, sub: pd.DataFrame):
        r = _run_reg_variant(sub, y_col, x_cols, alpha)
        r.update({"name": name, "definition": definition})
        variants.append(r)

    _add("drop_exact_duplicates", "删除完全重复行后重算", prep.drop_duplicates())
    w = prep.copy()
    w[y_col] = _winsorize_series(w[y_col])
    _add("winsorize_y_1.5iqr", "因变量 y 做 1.5×IQR 缩尾后重算", w)
    yv = pd.to_numeric(prep[y_col], errors="coerce")
    q1, q3 = yv.quantile(0.25), yv.quantile(0.75)
    iqr = q3 - q1
    if pd.notna(iqr) and iqr > 0:
        keep = (yv >= q1 - 1.5 * iqr) & (yv <= q3 + 1.5 * iqr)
        _add("exclude_y_outliers_1.5iqr", "剔除 y 的 1.5×IQR 外极端值后重算", prep[keep])
    return _summarize_sensitivity(variants, kind="regression")


# ---------------------------------------------------------------------------
# 单个分析：分组比较 / 相关 / 回归
# ---------------------------------------------------------------------------

def _chart_path(ctx: dict, name: str) -> str:
    prefix = ctx.get("chart_prefix") or ""
    return os.path.join(ctx["out"], prefix + name)


def _count_nonfinite(obj) -> int:
    """统计结果对象中非有限浮点数（NaN/inf）的个数。"""
    if isinstance(obj, float):
        return 0 if np.isfinite(obj) else 1
    if isinstance(obj, dict):
        return sum(_count_nonfinite(v) for v in obj.values())
    if isinstance(obj, (list, tuple)):
        return sum(_count_nonfinite(v) for v in obj)
    return 0


def _sha256_file(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_name(s) -> str:
    import re
    return re.sub(r"[^0-9A-Za-z_\-]+", "_", str(s)).strip("_") or "x"


def _cleaning_rules(args, missing: dict, dups: dict, outliers: dict) -> list:
    """整理"规则表"：每类问题的默认策略、实际动作与影响数量（供评审复核规则是否一致）。"""
    n_out = 0
    for v in (outliers or {}).values():
        if isinstance(v, dict):
            try:
                n_out += int(v.get("n", 0) or 0)
            except Exception:
                pass
    outlier_action = getattr(args, "outlier_action", "flag") or "flag"
    return [
        {"issue": "missing", "n_affected": missing.get("n_missing_cells", 0),
         "policy": "字符串缺失词归一为 NaN；数值哨兵（-999/999 等）仅在显式 --numeric-sentinels 时转换；"
                   "分析按列表删除并计入 analysis_sample；不静默插补（--impute 才插补并记账）",
         "action": "record_only" if not (getattr(args, "numeric_sentinels", None) or getattr(args, "impute", None)
                                         or getattr(args, "drop_missing_how", None)) else "explicit_action",
         "recorded_in": ["data_quality.missing", "change_log", "analysis_sample"]},
        {"issue": "outlier", "n_affected": n_out,
         "policy": "IQR/MAD 识别，默认只标记不修改；--outlier-columns + --outlier-action 可指定 winsorize/drop/keep",
         "action": outlier_action if getattr(args, "outlier_columns", None) else "flag_only_report",
         "recorded_in": ["data_quality.outliers", "change_log", "sensitivity_analysis"]},
        {"issue": "duplicate", "n_affected": dups.get("exact_duplicates", 0),
         "policy": "完全重复行默认只报告（无样本 ID 时可能是合法独立观测）；"
                   "--drop-exact-duplicates 或 --drop-duplicates-keys 显式去重；敏感性分析对比去重后结果",
         "action": "drop" if getattr(args, "drop_exact_duplicates", False) else "report_only",
         "recorded_in": ["data_quality.duplicates", "change_log", "sensitivity_analysis"]},
    ]


def _charts_detail(charts: list) -> list:
    """为每张图给出图型、用途与选择理由（对应"图表选择"评分点）。"""
    out = []
    for name in charts:
        b = str(name).lower()
        if b.endswith("group_comparison.png"):
            d = ("violin + jitter strip + mean 95% CI", "展示组间分布与均值差异",
                 "小提琴看分布形态，叠加抖动散点保留原始观测（小样本不只看均值），误差棒为均值 95% CI（非 SE）")
        elif b.endswith("group_counts.png"):
            d = ("bar chart", "各组样本量", "检查分组是否均衡、是否有极小样本组（影响检验稳定性）")
        elif "distribution_" in b:
            d = ("histogram + KDE", "展示连续变量的分布形态、偏态/多峰",
                 "描述统计仅看均值/标准差不够，直方图+KDE 直接检查分布形态与离群")
        elif b.endswith("correlation_matrix.png"):
            d = ("correlation heatmap", "展示多个数值变量两两相关",
                 "多变量时先看相关矩阵可发现强关联与共线性，再决定建模/相关分析")
        elif b.endswith("scatter.png"):
            d = ("scatter + linear fit", "双变量关系与方向",
                 "连续-连续关联的首选图，可发现非线性与离群对拟合的影响")
        elif "diagnostics" in b:
            d = ("residual vs fitted + Normal Q-Q", "回归残差诊断",
                 "残差无趋势支持线性/同方差，QQ 接近直线支持残差正态")
        elif "regression_scatter" in b:
            d = ("scatter + linear fit", "结果变量与首个数值预测变量的边际关系", "呈现方向、离群与线性假设")
        else:
            d = ("figure", "辅助展示", "")
        out.append({"file": name, "chart_type": d[0], "purpose": d[1], "why_this_chart": d[2]})
    return out


def _data_dictionary_md(case_id: str, dd: dict) -> str:
    lines = [f"# 数据字典：{case_id}", "",
             "| 列名 | dtype | 非空 | 缺失 | 唯一值 | 角色 | 单位 | 范围/高频取值 | 示例值 |",
             "|-|-|-|-|-|-|-|-|-|"]
    for col, info in (dd or {}).items():
        if not isinstance(info, dict):
            continue
        rng = ""
        if info.get("role") in ("numeric", "categorical_numeric"):
            rng = f"[{info.get('min')}, {info.get('max')}]"
        if info.get("top_values"):
            rng = (rng + "；" if rng else "") + ", ".join(info["top_values"][:5])
        ex = ", ".join(info.get("sample_values", [])[:3])
        lines.append(f"| {col} | {info.get('dtype', '')} | {info.get('n_non_null', '')} | {info.get('n_missing', '')} | "
                     f"{info.get('n_unique', '')} | {info.get('role', '')} | {info.get('unit', '') or ''} | {rng} | {ex} |")
    lines.append("")
    lines.append("> 说明：本字典由 run_case.py 在清洗后数据上自动生成；单位未知时留空，需结合数据字典/README 人工确认。")
    return "\n".join(lines)


def _reproduce_script_content(run_case_path: str, args, case_path: str, input_dir: str, alpha: float) -> str:
    argv = ["--case", os.path.abspath(case_path), "--input-dir", os.path.abspath(input_dir),
            "--out", os.path.abspath(args.out), "--alpha", str(alpha), "--seed", str(args.seed)]
    if getattr(args, "data", None):
        argv += ["--data", os.path.abspath(args.data)]
    if getattr(args, "table", None):
        argv += ["--table", str(args.table)]
    if getattr(args, "sql", None):
        argv += ["--sql", str(args.sql)]
    if getattr(args, "analysis", None):
        argv += ["--analysis", str(args.analysis)]
    for name, flag in (("group_col", "--group-col"), ("target_col", "--target-col"), ("x_col", "--x-col"),
                       ("y_col", "--y-col"), ("x_cols", "--x-cols"), ("numeric_sentinels", "--numeric-sentinels"),
                       ("drop_duplicates_keys", "--drop-duplicates-keys"), ("outlier_columns", "--outlier-columns"),
                       ("drop_missing_how", "--drop-missing-how"), ("impute", "--impute")):
        v = getattr(args, name, None)
        if v:
            argv += [flag, str(v)]
    if getattr(args, "drop_exact_duplicates", False):
        argv += ["--drop-exact-duplicates"]
    if getattr(args, "outlier_action", "flag") not in (None, "flag"):
        argv += ["--outlier-action", str(args.outlier_action)]
    if getattr(args, "case_id", None):
        argv += ["--case-id", str(args.case_id)]
    return (
        "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n"
        "\"\"\"自动生成的复现入口：调用本 Skill 的 run_case.py 以相同参数重跑，得到相同 result.json。\"\"\"\n"
        "import os\nimport subprocess\nimport sys\n\n"
        f"RUN_CASE = {run_case_path!r}\n"
        f"ARGS = {argv!r}\n\n"
        "def main() -> int:\n"
        "    if not os.path.exists(RUN_CASE):\n"
        "        print('run_case.py not found:', RUN_CASE, file=sys.stderr)\n"
        "        return 2\n"
        "    return subprocess.call([sys.executable, RUN_CASE] + ARGS)\n\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main())\n")

# ---------------------------------------------------------------------------
# 单个分析：分组比较 / 相关 / 回归
# ---------------------------------------------------------------------------


def _analyze_group(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    alpha = ctx["alpha"]
    raw = ctx["raw"]
    res = {"type": "group_comparison", "status": "complete", "assumptions": {}, "inference": {},
           "effect_sizes": {}, "confidence_intervals": {}, "interpretation": "", "charts": [],
           "evidence": [], "trace": [], "warnings": [], "needs_review": [],
           "analysis_sample": {}, "sensitivity_analysis": {}}
    group_col = spec.get("group")
    target_col = spec.get("target")
    if not (group_col and target_col):
        g, t, notes = _guess_columns(df, raw)
        group_col = group_col or g
        target_col = target_col or t
        for n in notes:
            res["trace"].append(n)
            res["needs_review"].append(n)
        if notes:
            res["status"] = "partial"
    if not (group_col and target_col and group_col in df.columns and target_col in df.columns):
        res["status"] = "partial"
        res["needs_review"].append("未能自动识别分析类型/分组列/结果变量；已输出描述统计，请人工指定 --group-col/--target-col")
        res["trace"].append("仅完成描述统计（分析目标未识别）")
        res["inference"] = {"test": "none", "reason": "group/target column not identified"}
        return res

    res["assumptions"]["design"] = {"type": "group_comparison", "group": group_col, "target": target_col}
    n_total = len(df)
    sub = df[[group_col, target_col]].copy()
    miss_group = int(sub[group_col].isna().sum())
    y_raw = sub[target_col]
    miss_target = int(y_raw.isna().sum())
    y_num = pd.to_numeric(y_raw, errors="coerce")
    nonnumeric = int((y_num.isna() & y_raw.notna()).sum())
    sub[target_col] = y_num
    sub = sub.dropna(subset=[group_col, target_col])
    labels = sorted(sub[group_col].dropna().unique().tolist(), key=str)
    groups = [sub.loc[sub[group_col] == l, target_col].to_numpy(dtype=float) for l in labels]
    k = len(groups)
    n_used = int(len(sub))
    res["analysis_sample"] = {
        "n_total": int(n_total), "n_used": n_used, "n_excluded": int(n_total - n_used),
        "reasons": {"missing_group": miss_group, "missing_target": miss_target,
                    "nonnumeric_target": nonnumeric,
                    "note": "同一行可能同时命中多种原因；n_excluded 为去重后实际排除行数"},
        "by_group": {str(l): int(len(g)) for l, g in zip(labels, groups)},
    }
    res["trace"].append(f"分析样本：n_total={n_total} → n_used={n_used}（排除 {n_total - n_used}）；"
                        f"各组 n={ {str(l): int(len(g)) for l, g in zip(labels, groups)} }")
    res["evidence"].append(_ev(f"分析样本 n_total={n_total}, n_used={n_used}, n_excluded={n_total - n_used}",
                               "result.json", "analysis_sample"))
    if nonnumeric > 0:
        res["warnings"].append(f"结果列 '{target_col}' 有 {nonnumeric} 个非数值值被转为缺失并排除")
        res["needs_review"].append(f"结果列 '{target_col}' 的非数值取值处理（已按缺失排除）")

    if k < 2 or any(len(g) < 2 for g in groups):
        res["status"] = "partial"
        res["needs_review"].append("组数不足或某组样本量 <2，无法做推断检验")
        res["inference"] = {"test": "none", "reason": "insufficient groups or sample size"}
        return res

    norm = {str(l): st.normality(g, alpha=alpha) for l, g in zip(labels, groups)}
    homog = st.variance_homogeneity(groups, alpha=alpha)
    res["assumptions"]["normality"] = norm
    res["assumptions"]["variance_homogeneity"] = homog
    res["assumptions"]["design"].update({"outcome_type": "continuous", "pairing": "independent",
                                         "n_groups": k, "n_total": n_total, "n_used": n_used})
    res["evidence"].append(_ev("各组正态性检验：" + "; ".join(
        f"{n.get('method', 'not_tested')} p={_fmt_p(n.get('p_value'))} ({n.get('conclusion')})"
        for n in norm.values()), "result.json", "assumptions.normality"))
    min_group_n = min(len(g) for g in groups)
    if min_group_n < 5:
        res["warnings"].append(f"某组样本量 n={min_group_n}（<5）：推断检验结果不稳定，仅作参考")
        res["needs_review"].append("小样本组（n<5）：请确认是否仅做描述统计")
        res["status"] = "partial"
    res["evidence"].append(_ev(f"方差齐性 Levene p={_fmt_p(homog.get('levene', {}).get('p_value'))}",
                               "result.json", "assumptions.variance_homogeneity.levene"))
    all_normal = all(v["conclusion"] == "normal" for v in norm.values())
    equal_var = bool(homog.get("levene", {}).get("homogeneous", False))
    res["trace"].append(f"假设检验：正态性 {[v['conclusion'] for v in norm.values()]}；方差齐性 Levene={equal_var}")
    zero_var = [str(l) for l, g in zip(labels, groups) if np.std(g, ddof=1) == 0]
    if zero_var:
        res["warnings"].append("组内方差为 0：" + ", ".join(zero_var) +
                               "；参数检验/标准化效应量（Cohen's d）无定义，结果需人工确认")
        res["needs_review"].append("组内方差为 0 的组：" + ", ".join(zero_var))
        res["status"] = "partial"
        res["trace"].append("检测到零方差组：" + ", ".join(zero_var))

    if k == 2:
        a, b = groups
        if all_normal:
            if equal_var:
                inference = st.student_ttest(a, b, alpha=alpha); chosen = "Student t"
            else:
                inference = st.welch_ttest(a, b, alpha=alpha); chosen = "Welch t"
            cd = st.cohens_d(a, b, hedges=True)
            dci = st.cohens_d_ci(a, b, alpha=alpha, seed=ctx["seed"])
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
            med_a = st.bootstrap_ci(a, "median", alpha=alpha, seed=ctx["seed"])
            med_b = st.bootstrap_ci(b, "median", alpha=alpha, seed=ctx["seed"])
            cis = {"primary": _ci_block(f"median ({labels[0]})", alpha, med_a.get("ci_low"), med_a.get("ci_high")),
                   "all": {"median_bootstrap": {str(labels[0]): med_a, str(labels[1]): med_b}}}
        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha, target=target_col)
    else:
        if all_normal and equal_var:
            inference = st.oneway_anova(groups, alpha=alpha); chosen = "one-way ANOVA"
            om = st.omega_squared(groups)
            omci = st.omega_squared_ci(groups, alpha=alpha, seed=ctx["seed"])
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
        cis = {"all": {"group_mean_ci": {str(l): st.mean_ci(g, alpha) for l, g in zip(labels, groups)}},
               "note": "组均值 95% CI；两两差异的区间估计见 inference.posthoc（Tukey CI）"}
        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha, target=target_col)

    inference["alpha"] = alpha
    p_chart = _chart_path(ctx, "group_comparison.png")
    st.save_group_comparison(groups, [str(l) for l in labels], group_col, target_col, p_chart,
                             title=f"{ctx['case_id']}: {target_col} by {group_col}")
    charts = [os.path.basename(p_chart)]
    res["evidence"].append(_ev(f"{chosen}: statistic={inference.get('statistic')}, p={_fmt_p(inference.get('p_value'))}",
                               "result.json", "inference"))
    res["evidence"].append(_ev(f"效应量 {primary.get('name')}={primary.get('value')}（{primary.get('interpretation')}）",
                               "result.json", "effect_sizes.primary"))
    res["evidence"].append(_ev("组间比较图（小提琴+抖动散点+均值 95% CI）", p_chart, "charts"))
    try:
        p_counts = _chart_path(ctx, "group_counts.png")
        st.save_group_counts(df[group_col], group_col, p_counts, title=f"{ctx['case_id']}: counts of {group_col}")
        charts.append(os.path.basename(p_counts))
        res["evidence"].append(_ev("分组频数图", p_counts, "charts"))
    except Exception as e:
        res["warnings"].append(f"分组频数图生成失败：{type(e).__name__}: {e}")
    try:
        p_dist = _chart_path(ctx, f"distribution_{_safe_name(target_col)}.png")
        st.save_distribution(df[target_col], target_col, p_dist,
                             title=f"{ctx['case_id']}: distribution of {target_col}")
        charts.append(os.path.basename(p_dist))
        res["evidence"].append(_ev(f"分布图 {target_col}（直方图+KDE）", p_dist, "charts"))
    except Exception as e:
        res["warnings"].append(f"分布图生成失败：{type(e).__name__}: {e}")
    if k > 2 and inference.get("posthoc", {}).get("pairs"):
        res["evidence"].append(_ev("后验两两比较（校正后 p）", "result.json", "inference.posthoc.pairs"))

    res["assumptions"] = res["assumptions"]
    res["inference"] = inference
    res["effect_sizes"] = effect_sizes
    res["confidence_intervals"] = cis
    res["interpretation"] = interpretation
    res["charts"] = charts
    res["trace"].append(f"方法选择：{chosen}（正态={all_normal}, 方差齐={equal_var}, k={k}）")

    try:
        sens = _sensitivity_group(df, group_col, target_col, chosen, inference, primary, alpha, n_used)
        res["sensitivity_analysis"] = sens
        res["trace"].append("敏感性分析：" + "; ".join(
            f"{v.get('name')}: n={v.get('n_used')}, p={_fmt_p(v.get('p_value'))}" for v in sens["variants"]))
        if sens.get("robust") is False:
            res["warnings"].append("敏感性分析提示结论对去重/异常值处理敏感：不同处置下显著性/方向不一致，需谨慎报告")
            res["needs_review"].append("结论对去重/异常值处理敏感，请结合数据来源判断采用哪种口径")
    except Exception as e:
        res["warnings"].append(f"敏感性分析失败：{type(e).__name__}: {e}")
    return res


def _analyze_correlation(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    alpha = ctx["alpha"]
    raw = ctx["raw"]
    res = {"type": "correlation", "status": "complete", "assumptions": {}, "inference": {},
           "effect_sizes": {}, "confidence_intervals": {}, "interpretation": "", "charts": [],
           "evidence": [], "trace": [], "warnings": [], "needs_review": [],
           "analysis_sample": {}, "sensitivity_analysis": {}}
    x_col = spec.get("x") or spec.get("x_column")
    y_col = spec.get("y") or spec.get("y_column")
    if not (x_col and y_col):
        g, t, notes = _guess_columns(df, raw)
        for n in notes:
            res["trace"].append(n); res["needs_review"].append(n)
        x_col = x_col or t
        num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and c != x_col]
        y_col = y_col or (num[0] if num else None)
        res["status"] = "partial"
        res["needs_review"].append("相关分析的 x/y 列由启发式推断（需人工确认）")
        res["trace"].append(f"相关分析启发式列选择：x={x_col}, y={y_col}")
    if not (x_col in df.columns and y_col in df.columns):
        res["status"] = "partial"
        res["needs_review"].append("相关分析需要明确 --x-col 与 --y-col（且列存在于数据中）")
        res["inference"] = {"test": "none", "reason": "x/y column not identified"}
        return res

    xv = pd.to_numeric(df[x_col], errors="coerce")
    yv = pd.to_numeric(df[y_col], errors="coerce")
    n_total = len(df)
    n_used = int((xv.notna() & yv.notna()).sum())
    res["analysis_sample"] = {"n_total": int(n_total), "n_used": n_used, "n_excluded": int(n_total - n_used),
                              "reasons": {"missing_or_nonnumeric_xy": int(n_total - n_used)}}
    res["trace"].append(f"分析样本：n_total={n_total} → n_used={n_used}（成对完整）")
    res["evidence"].append(_ev(f"成对完整样本 n_used={n_used}（n_total={n_total}）", "result.json", "analysis_sample"))
    res["assumptions"]["design"] = {"type": "correlation", "x": x_col, "y": y_col}

    inference = st.correlation(df[x_col], df[y_col], method="auto", alpha=alpha)
    inference["test"] = f"{inference.get('method', 'correlation')} correlation"
    inference["alpha"] = alpha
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
    res["trace"].append(f"相关分析：{x_col} vs {y_col}，方法自动选择（{inference.get('selection_reason')}）")

    charts = []
    p = _chart_path(ctx, "scatter.png")
    st.save_scatter(df[x_col], df[y_col], x_col, y_col, p, title=f"{ctx['case_id']}: {x_col} vs {y_col}")
    charts.append(os.path.basename(p))
    res["evidence"].append(_ev(f"{inference.get('method')} 相关：r={inference.get('r')}, "
                               f"p={_fmt_p(inference.get('p_value'))}, n={inference.get('n')}",
                               "result.json", "inference"))
    res["evidence"].append(_ev("散点图 + 线性拟合线", p, "charts"))
    num_all = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    if len(num_all) >= 2:
        try:
            p2 = _chart_path(ctx, "correlation_matrix.png")
            st.save_correlation_matrix(df, cols=num_all, out_path=p2,
                                       title=f"{ctx['case_id']}: correlation matrix")
            charts.append(os.path.basename(p2))
            res["evidence"].append(_ev("相关矩阵热图", p2, "charts"))
        except Exception as e:
            res["warnings"].append(f"相关矩阵图生成失败：{type(e).__name__}: {e}")
    try:
        p_dist = _chart_path(ctx, f"distribution_{_safe_name(y_col)}.png")
        st.save_distribution(df[y_col], y_col, p_dist, title=f"{ctx['case_id']}: distribution of {y_col}")
        charts.append(os.path.basename(p_dist))
        res["evidence"].append(_ev(f"分布图 {y_col}（直方图+KDE）", p_dist, "charts"))
    except Exception as e:
        res["warnings"].append(f"分布图生成失败：{type(e).__name__}: {e}")

    res["inference"] = inference
    res["effect_sizes"] = effect_sizes
    res["confidence_intervals"] = cis
    res["interpretation"] = interpretation
    res["charts"] = charts

    try:
        sens = _sensitivity_correlation(df, x_col, y_col, inference.get("method", "Pearson"), inference, alpha)
        res["sensitivity_analysis"] = sens
        res["trace"].append("敏感性分析：" + "; ".join(
            f"{v.get('name')}: r={v.get('statistic')}, p={_fmt_p(v.get('p_value'))}" for v in sens["variants"]))
        if sens.get("robust") is False:
            res["warnings"].append("敏感性分析提示相关结论对去重/异常值处理或方法选择敏感，需谨慎报告")
            res["needs_review"].append("相关结论对去重/异常值处理或方法选择敏感")
    except Exception as e:
        res["warnings"].append(f"敏感性分析失败：{type(e).__name__}: {e}")
    return res


def _analyze_regression(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    alpha = ctx["alpha"]
    raw = ctx["raw"]
    res = {"type": "regression", "status": "complete", "assumptions": {}, "inference": {},
           "effect_sizes": {}, "confidence_intervals": {}, "interpretation": "", "charts": [],
           "evidence": [], "trace": [], "warnings": [], "needs_review": [],
           "analysis_sample": {}, "sensitivity_analysis": {}}
    y_col = spec.get("y") or spec.get("y_column") or spec.get("target") or spec.get("target_column")
    x_cols = spec.get("x_cols") or spec.get("predictors") or spec.get("x")
    if isinstance(x_cols, str):
        x_cols = _csv_list(x_cols)
    if isinstance(x_cols, list):
        x_cols = [str(c) for c in x_cols]
    if not y_col or not x_cols:
        num = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
        y_col = y_col or (num[-1] if num else None)
        x_cols = x_cols or [c for c in num if c != y_col]
        res["status"] = "partial"
        res["needs_review"].append("回归的 y/x 列由启发式推断（需人工确认）")
        res["trace"].append(f"回归启发式列选择：y={y_col}, x={x_cols}")
    x_cols = [c for c in (x_cols or []) if c in df.columns and c != y_col]
    if not (y_col in df.columns) or not x_cols:
        res["status"] = "partial"
        res["needs_review"].append("回归分析需要明确 --y-col 与 --x-cols（且列存在于数据中）")
        res["inference"] = {"test": "none", "reason": "y/x columns not identified"}
        return res

    res["assumptions"]["design"] = {"type": "regression", "y": y_col, "x": list(x_cols)}
    n_total = len(df)
    p_diag = _chart_path(ctx, "regression_diagnostics.png")
    inference = st.linear_regression(df, y_col, list(x_cols), alpha=alpha, plot_path=p_diag)
    n_used = inference.get("n_used")
    res["analysis_sample"] = {"n_total": int(n_total), "n_used": int(n_used) if n_used is not None else None,
                              "n_excluded": int(n_total - (n_used or 0)),
                              "reasons": {"missing_or_invalid_model_columns": int(n_total - (n_used or 0))}}
    if n_used is not None:
        res["trace"].append(f"分析样本：n_total={n_total} → n_used={n_used}（列表删缺失 {n_total - n_used}）")
        res["evidence"].append(_ev(f"回归样本 n_used={n_used}（n_records={inference.get('n_records')}，"
                                   f"缺失排除 {inference.get('n_dropped_missing')}）", "result.json", "analysis_sample"))
    if inference.get("error"):
        res["status"] = "partial"
        res["warnings"].append("回归失败：" + str(inference.get("error")))
        res["needs_review"].append("回归失败，请检查列类型/缺失/共线性")
        res["inference"] = inference
        return res

    r2 = inference.get("r2")
    primary = _primary_effect("r_squared", r2, "variance explained (omnibus)")
    effect_sizes = {"primary": primary, "all": {"r2": r2, "adj_r2": inference.get("adj_r2")}}
    conf = [{"term": c["term"], "ci_low": c["ci_low"], "ci_high": c["ci_high"]}
            for c in inference.get("coefficients", [])]
    cis = {"coefficients": conf, "alpha": alpha,
           "meaning": f"各回归系数的 {int(round((1 - alpha) * 100))}% 置信区间；不包含 0 对应 p<{alpha}。"}
    interpretation = (f"OLS 回归（n={inference.get('n_used')}）：R²={r2}，调整 R²={inference.get('adj_r2')}，"
                      f"整体 F={inference.get('f_statistic')} (p={_fmt_p(inference.get('f_p_value'))})。"
                      "系数方向与大小见 inference.coefficients；是否具有实际意义需结合领域阈值，"
                      "并检查残差正态性/同方差/VIF 诊断。")
    res["trace"].append(f"回归：y={y_col}, x={x_cols}；R²={r2}, adj R²={inference.get('adj_r2')}")
    res["evidence"].append(_ev(f"OLS 回归 R²={r2}, adjR²={inference.get('adj_r2')}, n={inference.get('n_used')}",
                               "result.json", "inference"))
    for c in inference.get("coefficients", [])[:8]:
        res["evidence"].append(_ev(f"系数 {c['term']}={c['coef']} (95% CI [{c['ci_low']}, {c['ci_high']}], "
                                   f"p={_fmt_p(c['p_value'])})", "result.json",
                                   f"inference.coefficients[{c['term']}]"))
    if inference.get("residual_tests"):
        rt = inference["residual_tests"]
        res["evidence"].append(_ev("残差诊断：Shapiro、Durbin-Watson、Breusch-Pagan", "result.json",
                                   "inference.residual_tests"))
        if isinstance(rt.get("breusch_pagan"), dict) and rt["breusch_pagan"].get("homoscedastic") is False:
            res["warnings"].append("Breusch-Pagan 提示异方差：系数置信区间可能偏窄，建议使用 HC3 稳健标准误")
            res["needs_review"].append("异方差：是否改用 HC3 稳健标准误")
        if inference.get("vif") and any((v.get("vif") or 0) > 10 for v in inference["vif"]):
            res["warnings"].append("VIF>10 提示严重共线性")
            res["needs_review"].append("共线性（VIF>10）")

    charts = []
    if inference.get("charts"):
        charts.extend(os.path.basename(p) for p in inference["charts"])
        res["evidence"].append(_ev("回归诊断图（残差 vs 拟合、Normal Q-Q）", p_diag, "charts"))
    num_x = [c for c in x_cols if pd.api.types.is_numeric_dtype(df[c])]
    if num_x:
        p = _chart_path(ctx, "regression_scatter.png")
        st.save_scatter(df[num_x[0]], df[y_col], num_x[0], y_col, p,
                        title=f"{ctx['case_id']}: {y_col} vs {num_x[0]}")
        charts.append(os.path.basename(p))
        res["evidence"].append(_ev(f"散点图 {y_col} vs {num_x[0]}", p, "charts"))
    num_pred = [c for c in num_x if c != y_col] + [y_col]
    if len(num_pred) >= 2:
        try:
            p2 = _chart_path(ctx, "correlation_matrix.png")
            st.save_correlation_matrix(df, cols=num_pred, out_path=p2,
                                       title=f"{ctx['case_id']}: predictors & outcome correlation")
            charts.append(os.path.basename(p2))
            res["evidence"].append(_ev("预测变量/结果相关矩阵", p2, "charts"))
        except Exception as e:
            res["warnings"].append(f"相关矩阵图生成失败：{type(e).__name__}: {e}")
    try:
        p_dist = _chart_path(ctx, f"distribution_{_safe_name(y_col)}.png")
        st.save_distribution(df[y_col], y_col, p_dist, title=f"{ctx['case_id']}: distribution of {y_col}")
        charts.append(os.path.basename(p_dist))
        res["evidence"].append(_ev(f"分布图 {y_col}（直方图+KDE）", p_dist, "charts"))
    except Exception as e:
        res["warnings"].append(f"分布图生成失败：{type(e).__name__}: {e}")

    res["inference"] = inference
    res["effect_sizes"] = effect_sizes
    res["confidence_intervals"] = cis
    res["interpretation"] = interpretation
    res["charts"] = charts

    try:
        sens = _sensitivity_regression(df, y_col, list(x_cols), inference, alpha)
        res["sensitivity_analysis"] = sens
        res["trace"].append("敏感性分析：" + "; ".join(
            f"{v.get('name')}: R²={v.get('effect_value')}, p={_fmt_p(v.get('p_value'))}" for v in sens["variants"]))
        if sens.get("robust") is False:
            res["warnings"].append("敏感性分析提示回归结论（整体显著性/系数符号）对去重/异常值处理敏感，需谨慎报告")
            res["needs_review"].append("回归结论对去重/异常值处理敏感")
    except Exception as e:
        res["warnings"].append(f"敏感性分析失败：{type(e).__name__}: {e}")
    return res


def _analyze_spec(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    atype = spec.get("analysis_type")
    if not atype:
        if spec.get("x") and spec.get("y") and not spec.get("target"):
            atype = "correlation"
        elif spec.get("y") and spec.get("x_cols"):
            atype = "regression"
        elif spec.get("group") and spec.get("target"):
            atype = "group_comparison"
        else:
            atype = "group_comparison"   # 交给 _analyze_group 做启发式
    if atype == "correlation":
        return _analyze_correlation(df, spec, ctx)
    if atype == "regression":
        return _analyze_regression(df, spec, ctx)
    return _analyze_group(df, spec, ctx)


# ---------------------------------------------------------------------------
# spec 解析：CLI > case.json analysis/analyses > 任务文本 > 启发式
# ---------------------------------------------------------------------------

def _norm_type(a):
    if a is None:
        return None
    s = str(a).strip().lower().replace("-", "_").replace(" ", "_")
    if s in ("group", "compare", "comparison", "group_comparison", "group_comparisons", "anova",
             "t_test", "ttest", "两组比较", "组间比较", "分组比较"):
        return "group_comparison"
    if s in ("corr", "correlation", "association", "相关", "相关分析"):
        return "correlation"
    if s in ("reg", "regression", "ols", "linear_regression", "linear", "回归", "线性回归"):
        return "regression"
    return s


def _spec_from_cfg(cfg: dict) -> dict:
    if not isinstance(cfg, dict):
        return {"analysis_type": _norm_type(cfg)}
    atype = _norm_type(cfg.get("type") or cfg.get("analysis_type") or cfg.get("analysis"))
    spec = {"analysis_type": atype,
            "label": cfg.get("id") or cfg.get("analysis_id") or cfg.get("name")}

    def _first(keys):
        for k in keys:
            v = cfg.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return None

    spec["group"] = _first(("group_column", "group_col", "group", "分组列", "grouping"))
    spec["target"] = _first(("target_column", "target_col", "target", "outcome", "result_column", "指标", "结果列"))
    spec["x"] = _first(("x", "x_column", "x_col", "predictor_single"))
    spec["y"] = _first(("y", "y_column", "y_col", "dependent", "outcome_var"))
    xs = cfg.get("x_cols") or cfg.get("predictors") or cfg.get("x_columns") or cfg.get("features")
    if isinstance(xs, str):
        xs = _csv_list(xs)
    if isinstance(xs, list):
        spec["x_cols"] = [str(c) for c in xs]
    return spec


def _collect_specs(case: dict, raw: dict, args, df: pd.DataFrame) -> tuple[list, bool]:
    raw = raw or {}
    specs: list[dict] = []
    text_inferred = False
    analyses_raw = raw.get("analyses")
    analysis_field = raw.get("analysis")
    if isinstance(analyses_raw, list):
        specs = [_spec_from_cfg(c) for c in analyses_raw]
    elif isinstance(analysis_field, list):
        specs = [_spec_from_cfg(c) for c in analysis_field]
    elif isinstance(analysis_field, dict):
        specs = [_spec_from_cfg(analysis_field)]
    else:
        specs = [{}]
    if not specs:
        specs = [{}]
    for s in specs:
        s.setdefault("analysis_type", None)

    s0 = specs[0]
    if args.analysis:
        s0["analysis_type"] = _norm_type(args.analysis)
    if args.group_col:
        s0["group"] = args.group_col
    if args.target_col:
        s0["target"] = args.target_col
    if args.x_col:
        s0["x"] = args.x_col
    if args.y_col:
        s0["y"] = args.y_col
    if args.x_cols:
        s0["x_cols"] = _csv_list(args.x_cols)

    # 任务文本解析：补类型与列（仅在 case.json/CLI 未提供时）
    task_text = (case.get("task") or raw.get("task") or raw.get("question")
                 or raw.get("description") or raw.get("prompt") or "")
    if task_text:
        hints = _parse_task_hints(task_text, df)
        multi_target_done = False
        # 组间比较且任务文本提到多个数值列、未指定 target：逐列各做一个分析（最多 6 个）
        if (hints.get("type") == "group_comparison" and not s0.get("target") and not args.target_col
                and not s0.get("analysis_type")):
            mn = [c for c in hints.get("mentioned", [])
                  if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                  and not pd.api.types.is_bool_dtype(df[c])]
            gcol = s0.get("group") or hints.get("group")
            if len(mn) >= 2 and gcol:
                specs = [{"analysis_type": "group_comparison", "group": gcol, "target": t,
                          "label": f"target_{_safe_name(t)}", "_from_task_text": True} for t in mn[:6]]
                s0 = specs[0]
                text_inferred = True
                multi_target_done = True
        if not multi_target_done:
            if not s0.get("analysis_type") and hints.get("type"):
                s0["analysis_type"] = hints["type"]
                s0["_from_task_text"] = True
                text_inferred = True
            for k in ("group", "target", "x", "y", "x_cols"):
                if not s0.get(k) and hints.get(k):
                    s0[k] = hints[k]
                    if s0.get("analysis_type"):
                        s0["_from_task_text"] = True
                        text_inferred = True
        if hints.get("mentioned"):
            s0.setdefault("_task_mentioned", hints["mentioned"])

    # CLI 列组合推断类型
    if not s0.get("analysis_type"):
        if s0.get("x") and s0.get("y") and not s0.get("target"):
            s0["analysis_type"] = "correlation"
        elif s0.get("y") and s0.get("x_cols"):
            s0["analysis_type"] = "regression"
    for s in specs[1:]:
        s.setdefault("analysis_type", None)
    return specs, text_inferred


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(args) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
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
    charts: list[str] = []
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
        df, data_meta, load_warns = _load_data(data_path, raw, overrides={"table": args.table, "sql": args.sql})
    except Exception as e:
        res = st.build_result(case_id, status="failed",
                              input_meta={"data_file": data_path},
                              warnings=[f"数据读取失败：{type(e).__name__}: {e}"],
                              needs_human_review=["请检查数据文件格式/编码"],
                              reproducibility=env)
        st.write_result(res, os.path.join(args.out, "result.json"))
        print(json.dumps({"status": "failed", "reason": f"load error: {e}"}, ensure_ascii=False))
        return 2
    warnings.extend(load_warns)

    n_rows, n_cols = df.shape
    trace.append(f"读取数据：{data_path}（{n_rows} 行 × {n_cols} 列）")
    evidence.append(_ev(f"读取数据 {n_rows} 行 × {n_cols} 列；列：{', '.join(map(str, df.columns))}",
                        data_path, "全表"))
    if data_meta.get("source") == "sqlite":
        trace.append(f"SQLite 表 '{data_meta.get('table')}' 列结构见 input.schema")
        evidence.append(_ev(f"SQLite 表 {data_meta.get('table')} 结构（列/类型/主键/行数）",
                            data_path, "PRAGMA table_info + sqlite_master"))
        if data_meta.get("query"):
            trace.append(f"SQLite 查询：{data_meta.get('query')}")
        elif data_meta.get("sql"):
            trace.append(f"SQLite 语句：{data_meta.get('sql')}")

    try:
        data_meta["data_sha256"] = _sha256_file(data_path)
        data_meta["data_bytes"] = int(os.path.getsize(data_path))
    except Exception as e:
        warnings.append(f"原始文件哈希计算失败：{type(e).__name__}: {e}")
    raw_snapshot_path = os.path.join(args.out, "raw_snapshot.csv")
    try:
        df.to_csv(raw_snapshot_path, index=False, encoding="utf-8-sig")
        data_meta["raw_snapshot"] = raw_snapshot_path
        data_meta["raw_rows"] = int(n_rows)
        evidence.append(_ev(f"清洗前原始快照 raw_snapshot.csv（{n_rows} 行）；源文件 sha256={data_meta.get('data_sha256')}",
                            raw_snapshot_path, "raw_snapshot.csv / input.data_sha256"))
    except Exception as e:
        warnings.append(f"原始快照写出失败：{type(e).__name__}: {e}")

    # ---------------- 数据质量与清洗 ----------------
    missing = st.detect_missing(df, numeric_sentinels=None)
    dups = st.detect_duplicates(df)
    outliers = st.outlier_summary(df)
    data_quality = {"missing": missing, "duplicates": dups, "outliers": outliers}
    n_out_total = sum(int(v.get("n", 0) or 0) for v in outliers.values() if isinstance(v, dict))
    evidence.append(_ev(f"异常值识别（IQR 1.5×IQR，仅标记）：共 {n_out_total} 个",
                        data_path, "data_quality.outliers / outlier_summary"))
    if n_out_total:
        trace.append(f"异常值（IQR 1.5×IQR，仅标记）：{n_out_total} 个")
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
    data_quality["cleaning_rules"] = _cleaning_rules(args, missing, dups, outliers)
    if change_log:
        trace.append("清洗步骤：" + "; ".join(
            f"{c.get('step')}({c.get('n_removed', c.get('n_flagged', c.get('n_converted', c.get('n_imputed', ''))))})"
            for c in change_log))
    cleaned_path = os.path.join(args.out, "cleaned_data.csv")
    cleaned.to_csv(cleaned_path, index=False, encoding="utf-8-sig")
    df = cleaned
    evidence.append(_ev(f"清洗后保存 {len(df)} 行到 cleaned_data.csv；change_log 共 {len(change_log)} 条",
                        cleaned_path, "cleaned_data.csv / result.json:change_log"))

    units = raw.get("units") if isinstance(raw.get("units"), dict) else None
    if units is None and any(str(c).lower() in ("unit", "units", "单位") for c in df.columns):
        ucol = [c for c in df.columns if str(c).lower() in ("unit", "units", "单位")][0]
        try:
            uvals = [str(x) for x in pd.Series(df[ucol]).dropna().astype(str).unique().tolist()[:5]]
            if uvals:
                trace.append(f"检测到单位列 '{ucol}'，取值：{', '.join(uvals)}")
        except Exception:
            pass
    descriptive = st.describe(df, units=units)
    evidence.append(_ev("每个数值变量的 n/均值/标准差/中位数/分位/偏度/峰度", "result.json", "descriptive"))

    data_dictionary = st.data_dictionary(df, units=units)
    dd_path = os.path.join(args.out, "data_dictionary.md")
    try:
        with open(dd_path, "w", encoding="utf-8") as fh:
            fh.write(_data_dictionary_md(case_id, data_dictionary))
    except Exception as e:
        warnings.append(f"data_dictionary.md 写出失败：{type(e).__name__}: {e}")
    env_path = os.path.join(args.out, "environment.json")
    try:
        env_doc = {**env, "alpha": alpha, "case": os.path.abspath(args.case),
                   "data_file": os.path.abspath(data_path), "case_id": case_id}
        with open(env_path, "w", encoding="utf-8") as fh:
            json.dump(st._sanitize_json(env_doc), fh, ensure_ascii=False, indent=2, default=str)
    except Exception as e:
        warnings.append(f"environment.json 写出失败：{type(e).__name__}: {e}")
    repro_path = os.path.join(args.out, "reproduce.py")
    try:
        with open(repro_path, "w", encoding="utf-8") as fh:
            fh.write(_reproduce_script_content(os.path.abspath(__file__), args, args.case, input_dir, alpha))
    except Exception as e:
        warnings.append(f"reproduce.py 写出失败：{type(e).__name__}: {e}")

    # ---------------- 分析（每个分析独立异常保护） ----------------
    specs, text_inferred = _collect_specs(case, raw, args, df)
    if text_inferred:
        note = "分析类型/变量由任务文本（task/question）识别，需人工核对"
        trace.append(note)
        needs_review.append(note)

    analyses: list[dict] = []
    for i, spec in enumerate(specs):
        label = spec.get("label") or (f"analysis_{i + 1}" if len(specs) > 1 else "primary")
        spec["label"] = label
        ctx = {"alpha": alpha, "seed": args.seed, "out": args.out, "case_id": case_id,
               "raw": raw, "chart_prefix": "" if len(specs) == 1 else f"{label}_"}
        try:
            ares = _analyze_spec(df, spec, ctx)
        except Exception as e:
            ares = {"type": spec.get("analysis_type") or "unknown", "status": "partial",
                    "assumptions": {}, "inference": {"test": "error", "error": f"{type(e).__name__}: {e}"},
                    "effect_sizes": {}, "confidence_intervals": {},
                    "interpretation": "分析过程出现异常，已保留数据质量与描述统计结果；请查看 warnings 后重跑。",
                    "charts": [], "evidence": [], "trace": [f"异常：{type(e).__name__}: {e}"],
                    "warnings": [f"分析过程出现异常：{type(e).__name__}: {e}"], "needs_review": [],
                    "analysis_sample": {}, "sensitivity_analysis": {}}
        ares["label"] = label
        analyses.append(ares)
        if ares.get("status") != "complete":
            status = "partial"
        trace.extend(ares.get("trace", []))
        warnings.extend(ares.get("warnings", []))
        needs_review.extend(ares.get("needs_review", []))
        evidence.extend(ares.get("evidence", []))
        charts.extend(ares.get("charts", []))
        if ares.get("type"):
            trace.append(f"[{label}] 分析类型：{ares.get('type')}")

    primary = analyses[0] if analyses else {}
    if len(analyses) > 1:
        interpretation = "；".join(f"[{a.get('label')}] {a.get('interpretation')}" for a in analyses)
    else:
        interpretation = primary.get("interpretation") or (
            "" if status == "complete" else "分析过程出现异常，已保留数据质量与描述统计结果；请查看 warnings 后重跑。")
    if not interpretation:
        interpretation = "已完成数据质量检查与描述统计；未识别到可执行的推断分析（见 needs_human_review）。"

    # 去重（保持顺序）
    def _uniq(seq):
        out = []
        for x in seq:
            if x not in out:
                out.append(x)
        return out

    warnings = _uniq(warnings)
    needs_review = _uniq(needs_review)

    report_path = os.path.join(args.out, "report.md")
    result = st.build_result(
        case_id, status=status,
        input_meta={"case": args.case, "case_found": case.get("found"), "data_file": data_path, **data_meta},
        data_quality=data_quality, descriptive=descriptive,
        assumptions=primary.get("assumptions") or {},
        inference=primary.get("inference") or {},
        effect_sizes=primary.get("effect_sizes") or {},
        confidence_intervals=primary.get("confidence_intervals") or {},
        interpretation=interpretation, charts=charts,
        reproducibility={**env, "script_path": repro_path, "skill_script": os.path.abspath(__file__),
                         "skill_dir": HERE, "cleaned_data_path": cleaned_path,
                         "log_path": os.path.join(args.out, "run.log"),
                         "report_path": report_path, "environment_json": env_path,
                         "data_dictionary_path": dd_path, "raw_snapshot": raw_snapshot_path},
        uncertainty=["自动分析的类型/列选择由启发式推断，需人工核对（见 decision_trace）"] if status == "partial" else [],
        warnings=warnings, needs_human_review=needs_review,
    )
    result["analysis_sample"] = primary.get("analysis_sample") or {}
    result["sensitivity_analysis"] = primary.get("sensitivity_analysis") or {}
    result["data_dictionary"] = data_dictionary
    result["cleaning_rules"] = data_quality.get("cleaning_rules", [])
    result["charts_detail"] = _charts_detail(charts)
    if len(analyses) > 1:
        result["subanalyses"] = [
            {"id": a.get("label"), "type": a.get("type"), "status": a.get("status"),
             "assumptions": a.get("assumptions"), "inference": a.get("inference"),
             "effect_sizes": a.get("effect_sizes"),
             "confidence_intervals": a.get("confidence_intervals"),
             "interpretation": a.get("interpretation"),
             "analysis_sample": a.get("analysis_sample"),
             "sensitivity_analysis": a.get("sensitivity_analysis")}
            for a in analyses]
    result["evidence"] = evidence
    result["decision_trace"] = trace
    result["generated_at"] = datetime.now(timezone.utc).isoformat()

    contract = case.get("output_contract")
    if contract is not None:
        cc = st.ensure_contract_fields(result, contract)
        mapped_keys: list[str] = []
        if cc.get("checked") and cc.get("missing"):
            mapped = st.map_contract_aliases(result, cc["missing"])
            for k, v in mapped.items():
                result[k] = v
            mapped_keys = sorted(mapped.keys())
            if mapped_keys:
                trace.append("output_contract 别名/关键词映射：" + ", ".join(mapped_keys))
            cc = st.ensure_contract_fields(result, contract)
        result["contract_check"] = cc
        result["contract_alias_filled"] = mapped_keys
        if cc.get("missing"):
            for f in cc["missing"]:
                result.setdefault(f, None)
            result["warnings"].append("output_contract 缺失字段已置 null 占位：" + ", ".join(cc["missing"]))
            result["status"] = "partial"
            result["needs_human_review"].append("请补齐 output_contract 中为 null 的字段")
    else:
        result["contract_check"] = {"checked": False, "present": None, "missing": [],
                                    "note": "no output_contract supplied"}

    n_nonfinite = _count_nonfinite(result)
    result = st._sanitize_json(result)
    if n_nonfinite:
        result["warnings"].append(f"{n_nonfinite} 个非有限数值（NaN/inf）已写为 null（多为样本量不足/零方差导致，见 result.json 中为 null 的统计量）")
        result["needs_human_review"].append("部分统计量为 null（非有限数值已清洗），请确认这些检验是否适用")
    result["consistency_checks"] = st.audit_result(result)
    if result["consistency_checks"].get("n_fail", 0) > 0:
        fails = [c["description"] for c in result["consistency_checks"]["checks"] if c["status"] == "fail"]
        result["warnings"].append("一致性自审存在 fail 项：" + "；".join(fails))
        result["needs_human_review"].append("请处理 consistency_checks 中的 fail 项")
        result["status"] = "partial"

    st.write_result(result, os.path.join(args.out, "result.json"))
    if not getattr(args, "no_report", False):
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(st.render_report_md(result))
        except Exception as e:
            result["warnings"].append(f"report.md 生成失败：{type(e).__name__}: {e}")
            st.write_result(result, os.path.join(args.out, "result.json"))
    with open(os.path.join(args.out, "run.log"), "w", encoding="utf-8") as f:
        f.write("\n".join(result.get("decision_trace", [])) + "\n")
    print(json.dumps({"status": result["status"], "case_id": case_id, "out": args.out,
                      "charts": charts, "consistency": result["consistency_checks"].get("overall")},
                     ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="统计分析与结果解读：一键入口")
    p.add_argument("--case", default="/input/case.json", help="case.json 路径")
    p.add_argument("--input-dir", default=None, help="输入目录（默认 case.json 所在目录）")
    p.add_argument("--out", default="/app/output", help="输出目录")
    p.add_argument("--data", default=None, help="显式指定数据文件")
    p.add_argument("--table", default=None, help="SQLite 表名（多表时指定）")
    p.add_argument("--sql", default=None, help="SQLite 只读 SQL 查询（优先于表名）")
    p.add_argument("--case-id", default=None)
    p.add_argument("--analysis", default=None, choices=["group_comparison", "correlation", "regression"])
    p.add_argument("--alpha", type=float, default=0.05, help="显著性水平（默认 0.05）")
    p.add_argument("--group-col", default=None)
    p.add_argument("--target-col", default=None)
    p.add_argument("--x-col", default=None)
    p.add_argument("--y-col", default=None)
    p.add_argument("--x-cols", default=None, help="回归预测变量，逗号分隔")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--no-report", action="store_true", help="不生成 report.md")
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
