#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
stats_toolkit.py — 可复用的统计分析与结果解读工具库（供 Agent 在案例中 import 或改写）。

设计原则：
1. 任何一步都"先声明、后计算、留证据"：缺失/异常/重复的处理规则先记录，再执行；
2. 推断方法先做假设检验再选择，不默认套 t 检验/ANOVA；
3. 结果必须含效应量 + 方向 + 置信区间，不只有 p 值；
4. 全部随机步骤显式设种子；记录包版本；关键中间产物落盘；
5. 默认"轻干预"：异常值默认只标记不修改，完全重复行默认只报告不删除，
   由调用方明确传入动作后再改，并写入 change_log。

用法：
    import sys; sys.path.insert(0, "<SKILL_DIR>/references")
    import stats_toolkit as st

依赖：numpy, scipy, pandas, statsmodels, matplotlib（seaborn 可选）。
在无 scipy/statsmodels 的环境中，部分函数返回 {"error": ...} 并如实记录。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import warnings
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")


def _pval(p: float) -> float:
    """p 值格式化：保留有效数字，极小值用科学计数法（避免 round(...,6) 把 1e-20 变成 0.0）。"""
    p = float(p)
    if not np.isfinite(p):
        return None
    if p < 1e-4:
        return float(f"{p:.3g}")
    return round(p, 6)


# ---------------------------------------------------------------------------
# 0. 环境与可复现
# ---------------------------------------------------------------------------

def record_environment(seed: Optional[int] = None) -> Dict:
    """记录 Python / 关键包版本与随机种子，写入结果以支持复算。"""
    env = {"python": sys.version.split()[0], "seed": seed, "packages": {}, "missing_packages": []}
    for pkg in ["numpy", "scipy", "pandas", "statsmodels", "matplotlib", "seaborn"]:
        try:
            mod = __import__(pkg)
            env["packages"][pkg] = getattr(mod, "__version__", "unknown")
        except Exception:
            env["missing_packages"].append(pkg)
    if seed is not None:
        np.random.seed(seed)
    return env


# ---------------------------------------------------------------------------
# 1. 读取：表格 / SQLite / case.json
# ---------------------------------------------------------------------------

def load_table(path: str, **kwargs) -> pd.DataFrame:
    """按扩展名读取 CSV/TSV/Excel；返回 DataFrame。不静默吞掉编码错误。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xls"):
        return pd.read_excel(path, **kwargs)
    sep = kwargs.pop("sep", "\t" if ext == ".tsv" else ",")
    try:
        return pd.read_csv(path, sep=sep, **kwargs)
    except UnicodeDecodeError:
        return pd.read_csv(path, sep=sep, encoding="latin-1", **kwargs)


def sqlite_schema(db_path: str) -> Dict:
    """读取 SQLite 数据库全部表结构：列名、类型、主键、DDL、行数。"""
    con = sqlite3.connect(db_path)
    try:
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        out = {}
        for t in tables:
            cols = cur.execute(f"PRAGMA table_info({t})").fetchall()
            ddl = cur.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()
            out[t] = {
                "columns": [{"name": c[1], "type": c[2], "notnull": bool(c[3]), "pk": bool(c[5])}
                            for c in cols],
                "ddl": ddl[0] if ddl else None,
                "rowcount": cur.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0],
            }
        return out
    finally:
        con.close()


def query_sqlite(db_path: str, sql: str) -> Dict:
    """执行只读 SQL 并返回 DataFrame 的 records 与列名；失败如实返回 error。"""
    try:
        con = sqlite3.connect(db_path)
        try:
            df = pd.read_sql_query(sql, con)
        finally:
            con.close()
        return {"sql": sql, "columns": list(df.columns), "n_rows": len(df),
                "records": df.to_dict(orient="records")}
    except Exception as e:
        return {"sql": sql, "error": f"{type(e).__name__}: {e}", "records": []}


def load_case(path: str = "/input/case.json") -> Dict:
    """读取 case.json（若存在），返回规范化字段：case_id、task、data_files、output_contract、raw。"""
    out: Dict[str, Any] = {"path": path, "found": False, "case_id": None, "task": None,
                           "data_files": [], "output_contract": None, "raw": None}
    if not os.path.exists(path):
        return out
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    out["found"] = True
    out["raw"] = raw
    out["case_id"] = raw.get("case_id") or raw.get("id") or raw.get("caseId")
    out["task"] = raw.get("task") or raw.get("question") or raw.get("description") or raw.get("prompt")
    out["output_contract"] = raw.get("output_contract") or raw.get("outputContract") or raw.get("contract")
    for k in ("data_file", "data_path", "data", "dataset", "file", "files", "inputs"):
        v = raw.get(k)
        if isinstance(v, str) and v:
            out["data_files"].append(v)
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, str):
                    out["data_files"].append(item)
                elif isinstance(item, dict) and isinstance(item.get("path"), str):
                    out["data_files"].append(item["path"])
    return out


def ensure_contract_fields(result: Dict, contract: Any) -> Dict:
    """校验 result.json 是否包含 output_contract 要求的全部字段。

    contract 可为：字段名列表、字段名->说明 的 dict，或完整 dict schema（取顶层键）。
    找不到/非结构化的 contract 返回 checked=False，不误报。
    """
    if contract is None:
        return {"checked": False, "present": None, "missing": [], "note": "no output_contract supplied"}
    if isinstance(contract, str):
        return {"checked": False, "present": None, "missing": [],
                "note": "output_contract is free text; verify manually"}
    if isinstance(contract, dict):
        # 支持 {"fields": {...}} / {"properties": {...}} / {"required": [...]} / 直接 {field: desc}
        if isinstance(contract.get("required"), list):
            fields = list(contract["required"])
        elif isinstance(contract.get("properties"), dict):
            fields = list(contract["properties"].keys())
        elif isinstance(contract.get("fields"), (dict, list)):
            f = contract["fields"]
            fields = list(f.keys()) if isinstance(f, dict) else list(f)
        else:
            fields = list(contract.keys())
    elif isinstance(contract, list):
        fields = [str(x) for x in contract]
    else:
        return {"checked": False, "present": None, "missing": [], "note": "unrecognized contract type"}
    missing = [f for f in fields if f not in result]
    return {"checked": True, "present": len(missing) == 0, "missing": missing,
            "n_fields": len(fields)}


# ---------------------------------------------------------------------------
# 2. 缺失值 / 异常值 / 重复记录（带变更日志；默认不静默修改）
# ---------------------------------------------------------------------------

STRING_SENTINELS = {"", "na", "n/a", "nan", "null", "none", "unknown", "missing",
                    "-", "--", "?", "inf", "-inf", "missing_value"}
# 数值列中典型缺失编码；-999/-9999 属高度可疑，999/9999/99999 需结合量纲判断
NUMERIC_SENTINEL_CANDIDATES = (-999.0, -9999.0, 999.0, 9999.0, 99999.0)


def _norm_missing(df: pd.DataFrame, numeric_sentinels: Optional[Sequence[float]] = None) -> pd.DataFrame:
    """把缺失哨兵统一为 np.nan；返回副本，不修改原表。

    - 字符串列：空白与常见缺失词 -> NaN
    - 数值列：仅当 numeric_sentinels 显式给出时转换（默认不改，只在 detect_missing 中报告候选）
    """
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_string_dtype(out[c]) or out[c].dtype == object:
            s = out[c].astype("string")
            mask = s.str.strip().str.lower().isin(STRING_SENTINELS).fillna(False)
            out.loc[mask.to_numpy(), c] = np.nan
    if numeric_sentinels:
        for c in out.columns:
            if pd.api.types.is_numeric_dtype(out[c]) and not pd.api.types.is_bool_dtype(out[c]):
                col = pd.to_numeric(out[c], errors="coerce")
                hit = col.isin([float(v) for v in numeric_sentinels])
                if hit.any():
                    out.loc[hit, c] = np.nan
    return out


def detect_missing(df: pd.DataFrame, numeric_sentinels: Optional[Sequence[float]] = None) -> Dict:
    """逐列统计缺失（比例），并报告数值列中疑似缺失编码的候选值（不自动改）。"""
    work = _norm_missing(df, numeric_sentinels)
    n = len(work)
    per_col = work.isna().sum().to_dict()
    suspects = {}
    for c in df.columns:
        if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
            col = pd.to_numeric(df[c], errors="coerce")
            hits = {}
            for v in NUMERIC_SENTINEL_CANDIDATES:
                k = int((col == v).sum())
                if k > 0:
                    hits[str(int(v)) if float(v).is_integer() else str(v)] = k
            if hits:
                suspects[c] = hits
    return {
        "n_records": n,
        "n_missing_cells": int(work.isna().sum().sum()),
        "by_column": {c: {"n": int(v), "pct": round(float(v) / n, 4) if n else 0.0}
                      for c, v in per_col.items() if v > 0},
        "rows_with_any_missing": int(work.isna().any(axis=1).sum()),
        "numeric_sentinel_candidates": suspects,
        "note": "numeric_sentinel_candidates 是疑似缺失编码，需结合数据字典确认后"
                " 通过 clean_table(numeric_sentinels=[...]) 显式转换为缺失",
    }


def detect_outliers(series: pd.Series, method: str = "iqr", k: float = 1.5) -> Dict:
    """异常值检测。method: 'iqr'（稳健，默认）| 'mad'（稳健）| 'zscore'（对异常值敏感，慎用）。

    修复：dropna 后用保留下来的 index 报告被标记的原始行号，缺失行不参与计算。
    """
    s = pd.to_numeric(series, errors="coerce")
    s_valid = s.dropna()
    idx = s_valid.index
    x = s_valid.to_numpy(dtype=float)
    base = {"n": 0, "n_valid": int(len(x)), "n_missing_skipped": int(s.isna().sum()),
            "method": method, "threshold": k, "indices": [], "values": []}
    if len(x) == 0:
        return base
    if method == "iqr":
        q1, q3 = np.percentile(x, [25, 75])
        iqr = q3 - q1
        lo, hi = q1 - k * iqr, q3 + k * iqr
        flags = (x < lo) | (x > hi)
        base.update({"threshold": f"{k}*IQR", "lower": float(lo), "upper": float(hi)})
    elif method == "mad":
        med = np.median(x)
        mad = np.median(np.abs(x - med))
        if mad == 0:
            base.update({"threshold": f"|z|>{k} (MAD)", "note": "MAD=0，无法判定异常值"})
            return base
        z = 0.6745 * (x - med) / mad
        flags = np.abs(z) > k
        base.update({"threshold": f"|z|>{k} (MAD)"})
    elif method == "zscore":
        mu, sd = x.mean(), x.std(ddof=1)
        if sd == 0:
            base.update({"threshold": f"|z|>{k}", "note": "SD=0，无法判定异常值"})
            return base
        z = (x - mu) / sd
        flags = np.abs(z) > k
        base.update({"threshold": f"|z|>{k}"})
    else:
        raise ValueError(f"unknown outlier method: {method}")
    base["n"] = int(flags.sum())
    base["indices"] = idx[flags].tolist()
    base["values"] = x[flags].tolist()
    return base


def detect_duplicates(df: pd.DataFrame, keys: Optional[List[str]] = None) -> Dict:
    """检测完全重复行与按 key 的重复。

    注意：无样本 ID 时，完全重复可能是"相同协变量的不同独立观测"（如不同试件同配比），
    不一定是重复录入；本函数只报告，是否删除须结合上下文/人工确认。
    """
    work = _norm_missing(df)
    exact_mask = work.duplicated(keep=False)
    out = {"n_before": len(work), "exact_duplicates": int(exact_mask.sum()),
           "exact_duplicate_rows_extra": int(work.duplicated(keep="first").sum()),
           "note": "exact_duplicates 为 involved 行数；extra 为去重时会删掉的行数；"
                   "无样本ID时请先确认是否为重复录入"}
    if keys:
        kd = work.duplicated(subset=keys, keep=False).sum()
        out["key_duplicates"] = {"keys": keys, "rows_involved": int(kd)}
    return out


def clean_table(df: pd.DataFrame, *,
                numeric_sentinels: Optional[Sequence[float]] = None,
                drop_duplicates_keys: Optional[List[str]] = None,
                drop_exact_duplicates: bool = False,
                drop_missing_how: Optional[str] = None,
                impute: Optional[str] = None,
                outliers_columns: Optional[List[str]] = None,
                outlier_method: str = "iqr",
                outlier_k: float = 1.5,
                outlier_action: str = "flag") -> Tuple[pd.DataFrame, List[Dict]]:
    """执行清洗并返回 (清洗后表, 变更日志)。

    默认"轻干预"：
    - 缺失：只归一化字符串哨兵；不删行不改值（除非传 drop_missing_how / impute / numeric_sentinels）
    - 重复：默认只记录；只有当指定 keys 或 drop_exact_duplicates=True 才删
    - 异常值：outlier_action 默认 "flag"（只标记不修改），可选 "winsorize" | "drop" | "keep"
    每一步都写入 change_log，绝不静默。
    """
    log: List[Dict] = []
    n0 = len(df)
    out = _norm_missing(df)  # 字符串哨兵归一化

    if numeric_sentinels:
        for c in df.columns:
            if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]):
                col = pd.to_numeric(out[c], errors="coerce")
                hit = col.isin([float(v) for v in numeric_sentinels])
                if hit.any():
                    out.loc[hit, c] = np.nan
                    log.append({"step": "numeric_sentinel_to_missing", "column": c,
                                "sentinels": list(numeric_sentinels), "n_converted": int(hit.sum())})

    if drop_duplicates_keys:
        before = len(out)
        out = out.drop_duplicates(subset=drop_duplicates_keys, keep="first")
        log.append({"step": "drop_duplicates_keys", "keys": drop_duplicates_keys,
                    "n_before": before, "n_after": len(out), "n_removed": before - len(out)})
    elif drop_exact_duplicates:
        before = len(out)
        out = out.drop_duplicates(keep="first")
        log.append({"step": "drop_exact_duplicates", "n_before": before, "n_after": len(out),
                    "n_removed": before - len(out),
                    "rule": "完全重复行视为重复录入（如无样本ID需人工确认）"})
    else:
        dup = detect_duplicates(out)
        if dup["exact_duplicates"]:
            log.append({"step": "duplicates_reported_not_removed",
                        "exact_duplicates_involved": dup["exact_duplicates"],
                        "note": "未删除；无样本ID时重复可能是独立观测，需人工确认后再决定"})

    if drop_missing_how in ("any", "all"):
        before = len(out)
        out = out.dropna(how=drop_missing_how)
        log.append({"step": "drop_missing", "how": drop_missing_how,
                    "n_before": before, "n_after": len(out), "n_removed": before - len(out)})
    elif impute in ("mean", "median", "mode"):
        for c in out.columns:
            if out[c].isna().any():
                n_imp = int(out[c].isna().sum())
                if impute == "mode":
                    mode = out[c].mode(dropna=True)
                    if len(mode):
                        out[c] = out[c].fillna(mode.iloc[0])
                elif pd.api.types.is_numeric_dtype(out[c]):
                    fill = out[c].mean() if impute == "mean" else out[c].median()
                    out[c] = out[c].fillna(fill)
                log.append({"step": "impute", "column": c, "method": impute,
                            "n_imputed": n_imp})

    if outliers_columns:
        for c in outliers_columns:
            if c not in out.columns:
                continue
            det = detect_outliers(out[c], method=outlier_method, k=outlier_k)
            if det["n"]:
                entry = {"step": "outlier_" + outlier_action, "column": c,
                         "method": outlier_method, "k": outlier_k, "n_flagged": det["n"],
                         "indices": det["indices"][:50]}
                if outlier_action == "winsorize" and "lower" in det and "upper" in det:
                    out[c] = pd.to_numeric(out[c], errors="coerce").clip(det["lower"], det["upper"])
                    entry["action"] = "clipped_to_fences"
                elif outlier_action == "drop":
                    out = out.drop(index=det["indices"])
                    entry["action"] = "removed_rows"
                else:
                    entry["action"] = "flagged_only_not_modified"
                log.append(entry)

    log.append({"step": "summary", "n_before": n0, "n_after": len(out), "n_removed_total": n0 - len(out)})
    return out, log


# ---------------------------------------------------------------------------
# 3. 描述统计
# ---------------------------------------------------------------------------

def describe(df: pd.DataFrame, units: Optional[Dict[str, str]] = None) -> Dict:
    """每个数值列：n、缺失、均值、标准差、中位数、Q1/Q3、IQR、极值、偏度、峰度（可带单位）。"""
    units = units or {}
    out = {}
    for c in df.select_dtypes(include=[np.number]).columns:
        x = df[c]
        n = int(x.notna().sum())
        if n == 0:
            out[c] = {"n": 0, "missing": int(x.isna().sum()), "unit": units.get(c)}
            continue
        v = x.dropna().to_numpy(dtype=float)
        out[c] = {
            "n": n, "missing": int(x.isna().sum()), "unit": units.get(c),
            "mean": round(float(v.mean()), 6), "std": round(float(v.std(ddof=1)), 6) if n > 1 else None,
            "median": round(float(np.median(v)), 6),
            "q1": round(float(np.percentile(v, 25)), 6), "q3": round(float(np.percentile(v, 75)), 6),
            "iqr": round(float(np.percentile(v, 75) - np.percentile(v, 25)), 6),
            "min": round(float(v.min()), 6), "max": round(float(v.max()), 6),
            "skewness": round(float(pd.Series(v).skew()), 6) if n > 2 else None,
            "kurtosis": round(float(pd.Series(v).kurt()), 6) if n > 3 else None,
        }
    return out


# ---------------------------------------------------------------------------
# 4. 统计假设检验
# ---------------------------------------------------------------------------

def normality(series, alpha: float = 0.05) -> Dict:
    """正态性检验（接受 Series 或 array-like）。n<3 不检验；3≤n≤5000 用 Shapiro-Wilk；n>5000 用 D'Agostino K²。"""
    s = series if isinstance(series, pd.Series) else pd.Series(series)
    x = pd.to_numeric(s, errors="coerce").dropna().to_numpy(dtype=float)
    n = len(x)
    res: Dict[str, Any] = {"n": n, "alpha": alpha, "conclusion": "n_too_small"}
    if n < 3:
        return res
    if n <= 5000:
        try:
            from scipy import stats
            stat, p = stats.shapiro(x)
            res.update({"method": "Shapiro-Wilk", "statistic": round(float(stat), 6),
                        "p_value": _pval(p)})
        except Exception as e:
            res["error"] = str(e)
    else:
        try:
            from scipy import stats
            stat, p = stats.normaltest(x)  # D'Agostino & Pearson K^2
            res.update({"method": "D'Agostino K^2", "statistic": round(float(stat), 6),
                        "p_value": _pval(p)})
        except Exception as e:
            res["error"] = str(e)
    res["skewness"] = round(float(pd.Series(x).skew()), 4) if n > 2 else None
    res["kurtosis"] = round(float(pd.Series(x).kurt()), 4) if n > 3 else None
    if "p_value" in res and res["p_value"] is not None:
        res["conclusion"] = "normal" if res["p_value"] >= alpha else "non_normal"
    else:
        res["conclusion"] = "test_unavailable"
    return res


def variance_homogeneity(groups: List[Sequence[float]], alpha: float = 0.05) -> Dict:
    """Levene（稳健，默认）与 Bartlett（仅正态时用）。H0 = 方差齐。"""
    from scipy import stats
    g = [np.asarray(v, dtype=float) for v in groups]
    res: Dict[str, Any] = {}
    try:
        W, p = stats.levene(*g, center="median")
        res["levene"] = {"statistic": round(float(W), 6), "p_value": _pval(p),
                         "homogeneous": bool(p >= alpha), "alpha": alpha}
    except Exception as e:
        res["levene_error"] = str(e)
    try:
        T, p2 = stats.bartlett(*g)
        res["bartlett"] = {"statistic": round(float(T), 6), "p_value": _pval(p2),
                           "homogeneous": bool(p2 >= alpha), "alpha": alpha}
    except Exception as e:
        res["bartlett_error"] = str(e)
    return res


# ---------------------------------------------------------------------------
# 5. 推断检验（决策规则见 SKILL.md）
# ---------------------------------------------------------------------------

def _welch_df(a: np.ndarray, b: np.ndarray) -> float:
    v1, v2 = np.var(a, ddof=1), np.var(b, ddof=1)
    n1, n2 = len(a), len(b)
    num = (v1 / n1 + v2 / n2) ** 2
    den = (v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1)
    return float(num / den) if den else float("nan")


def student_ttest(a, b, alpha: float = 0.05) -> Dict:
    """两独立组 Student t（仅当正态 + 方差齐时用；默认推荐 Watson/Welch）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    t, p = stats.ttest_ind(a, b, equal_var=True)
    return {"test": "Student t", "statistic": round(float(t), 6), "p_value": _pval(p),
            "df": int(len(a) + len(b) - 2), "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0",
            "equal_var_assumed": True}


def welch_ttest(a, b, alpha: float = 0.05) -> Dict:
    """两独立组 Welch t（不需方差齐，默认推荐）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    t, p = stats.ttest_ind(a, b, equal_var=False)
    return {"test": "Welch t", "statistic": round(float(t), 6), "p_value": _pval(p),
            "df": round(_welch_df(a, b), 4), "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0",
            "equal_var_assumed": False}


def paired_ttest(a, b, alpha: float = 0.05) -> Dict:
    """配对 t 检验（同一对象的两次测量；先检查差值正态性）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    t, p = stats.ttest_rel(a, b)
    d = a - b
    return {"test": "paired t", "statistic": round(float(t), 6), "p_value": _pval(p),
            "df": int(len(d) - 1), "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0",
            "mean_diff": round(float(d.mean()), 6),
            "diff_normality": normality(pd.Series(d), alpha=alpha)["conclusion"]}


def mannwhitney(a, b, alpha: float = 0.05) -> Dict:
    """两独立组 Mann-Whitney U（非正态/有序数据）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
    return {"test": "Mann-Whitney U", "statistic": round(float(u), 6), "p_value": _pval(p),
            "alpha": alpha, "decision": "reject_H0" if p < alpha else "fail_to_reject_H0"}


def wilcoxon(a, b, alpha: float = 0.05) -> Dict:
    """配对 Wilcoxon 符号秩检验（配对差值非正态时）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    res = stats.wilcoxon(a, b)
    return {"test": "Wilcoxon signed-rank", "statistic": round(float(res.statistic), 6),
            "p_value": _pval(res.pvalue), "alpha": alpha,
            "decision": "reject_H0" if res.pvalue < alpha else "fail_to_reject_H0"}


def oneway_anova(groups: List[Sequence[float]], alpha: float = 0.05) -> Dict:
    """单因素 ANOVA（≥3 组独立、正态、方差齐）。"""
    from scipy import stats
    f, p = stats.f_oneway(*[np.asarray(g, dtype=float) for g in groups])
    return {"test": "one-way ANOVA", "statistic": round(float(f), 6), "p_value": _pval(p),
            "df_between": len(groups) - 1, "df_within": int(sum(len(g) for g in groups) - len(groups)),
            "alpha": alpha, "decision": "reject_H0" if p < alpha else "fail_to_reject_H0"}


def kruskal_wallis(groups: List[Sequence[float]], alpha: float = 0.05) -> Dict:
    """Kruskal-Wallis H（≥3 组独立、非正态/方差齐不满足）。"""
    from scipy import stats
    h, p = stats.kruskal(*[np.asarray(g, dtype=float) for g in groups])
    return {"test": "Kruskal-Wallis H", "statistic": round(float(h), 6), "p_value": _pval(p),
            "df": len(groups) - 1, "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0"}


def friedman_test(groups, *more, alpha: float = 0.05) -> Dict:
    """Friedman 检验（≥3 组重复测量、非正态/球形性不满足；各组长度须相等且配对）。

    支持两种调用：friedman_test([g1, g2, g3]) 或 friedman_test(g1, g2, g3)。
    """
    from scipy import stats
    if more:
        groups = [groups, *more]
    arrs = [np.asarray(g, dtype=float) for g in groups]
    stat, p = stats.friedmanchisquare(*arrs)
    return {"test": "Friedman", "statistic": round(float(stat), 6), "p_value": _pval(p),
            "df": len(arrs) - 1, "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0"}


def repeated_measures_anova(df_long: pd.DataFrame, subject: str, within: str, value: str) -> Dict:
    """重复测量 ANOVA（statsmodels AnovaRM）。df_long 为长表（subject/within/value 三列）。"""
    try:
        from statsmodels.stats.anova import AnovaRM
        res = AnovaRM(df_long, depvar=value, subject=subject, within=[within]).fit()
        table = res.anova_table
        out = {"test": "repeated-measures ANOVA", "table": table.to_dict()}
        try:
            out["p_value"] = _pval(table["Pr > F"].iloc[0])
            out["statistic"] = round(float(table["F Value"].iloc[0]), 6)
        except Exception:
            pass
        out["note"] = "球形性假设需另查 Mauchly 检验；不满足用 Greenhouse-Geisser 校正或改 Friedman"
        return out
    except Exception as e:
        return {"test": "repeated-measures ANOVA", "error": f"{type(e).__name__}: {e}"}


def chi_square(table) -> Dict:
    """列联表卡方检验（期望频数≥5 时用）+ Cramér's V。table: 2D array-like 或 DataFrame。"""
    from scipy import stats
    arr = np.asarray(table, dtype=float)
    chi2, p, dof, expected = stats.chi2_contingency(arr)
    exp = np.asarray(expected)
    return {"test": "chi-square", "statistic": round(float(chi2), 6), "p_value": _pval(p),
            "dof": int(dof), "min_expected": round(float(exp.min()), 4),
            "expected_lt5_count": int((exp < 5).sum()),
            "warning": "存在期望频数<5，建议改用 Fisher 精确检验" if (exp < 5).any() else None,
            "cramers_v": round(float(np.sqrt(chi2 / (arr.sum() * (min(arr.shape) - 1)))), 4)
            if arr.sum() > 0 and min(arr.shape) > 1 else None}


def fisher_exact(table_2x2, alpha: float = 0.05) -> Dict:
    """Fisher 精确检验（2×2 列联表，期望频数<5 时用）；返回 OR 与双侧 p。"""
    from scipy import stats
    arr = np.asarray(table_2x2, dtype=float)
    orr, p = stats.fisher_exact(arr, alternative="two-sided")
    return {"test": "Fisher exact (2x2)", "odds_ratio": round(float(orr), 4),
            "p_value": _pval(p), "alpha": alpha,
            "decision": "reject_H0" if p < alpha else "fail_to_reject_H0"}


def odds_ratio_with_ci(table_2x2, level: float = 0.95) -> Dict:
    """2×2 表的比值比 + 置信区间（scipy.stats.contingency.odds_ratio）。"""
    try:
        from scipy import stats
        arr = np.asarray(table_2x2, dtype=np.int64)
        res = stats.contingency.odds_ratio(arr)
        ci = res.confidence_interval(confidence_level=level)
        return {"odds_ratio": round(float(res.statistic), 4),
                "ci_low": round(float(ci.low), 4), "ci_high": round(float(ci.high), 4), "level": level}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


# ---------------------------------------------------------------------------
# 6. 多重比较校正
# ---------------------------------------------------------------------------

def adjust_pvalues(pvals: Sequence[float], method: str = "holm") -> Dict:
    """多重比较校正。method: 'bonferroni' | 'holm' | 'bh'(Benjamini-Hochberg FDR)。"""
    p = np.asarray(pvals, dtype=float)
    m = len(p)
    if m == 0:
        return {"method": method, "p_raw": [], "p_adjusted": []}
    if method == "bonferroni":
        adj = np.minimum(p * m, 1.0)
    elif method == "holm":
        order = np.argsort(p)
        ranked = p[order]
        adj_sorted = np.maximum.accumulate(np.minimum(ranked * (m - np.arange(m)), 1.0))
        adj = np.empty(m); adj[order] = adj_sorted
    elif method in ("bh", "fdr", "fdr_bh"):
        order = np.argsort(p)
        ranked = p[order]
        adj_sorted = np.minimum.accumulate((ranked * m / (np.arange(m) + 1))[::-1])[::-1]
        adj = np.empty(m); adj[order] = np.clip(adj_sorted, 0, 1)
    else:
        raise ValueError(f"unknown correction method: {method}")
    return {"method": method, "p_raw": [_pval(x) for x in p],
            "p_adjusted": [_pval(x) for x in adj]}


# ---------------------------------------------------------------------------
# 7. 相关性（自动选择 Pearson / Spearman）
# ---------------------------------------------------------------------------

def correlation(x, y, method: str = "auto", alpha: float = 0.05) -> Dict:
    """相关分析。method='auto' 时：两变量均近似正态 → Pearson，否则 Spearman。"""
    from scipy import stats
    xs = pd.to_numeric(pd.Series(x), errors="coerce")
    ys = pd.to_numeric(pd.Series(y), errors="coerce")
    mask = xs.notna() & ys.notna()
    xv = xs[mask].to_numpy(dtype=float); yv = ys[mask].to_numpy(dtype=float)
    n = len(xv)
    reason = "method explicitly given"
    if method == "auto":
        nx = normality(pd.Series(xv), alpha=alpha)["conclusion"]
        ny = normality(pd.Series(yv), alpha=alpha)["conclusion"]
        method = "pearson" if nx == "normal" and ny == "normal" else "spearman"
        reason = f"normality: x={nx}, y={ny} -> {method}"
    if method == "spearman":
        r, p = stats.spearmanr(xv, yv)
        out = {"method": "Spearman", "r": round(float(r), 6), "p_value": _pval(p), "n": n}
    elif method == "kendall":
        r, p = stats.kendalltau(xv, yv)
        out = {"method": "Kendall tau", "r": round(float(r), 6), "p_value": _pval(p), "n": n}
    else:
        r, p = stats.pearsonr(xv, yv)
        out = {"method": "Pearson", "r": round(float(r), 6), "p_value": _pval(p), "n": n}
    out["selection_reason"] = reason
    out["alpha"] = alpha
    if n > 3:
        out.update(corr_ci(float(r), n, alpha=alpha))
    return out


# ---------------------------------------------------------------------------
# 8. 效应量（与设计匹配，带方向）
# ---------------------------------------------------------------------------

def cohens_d(a, b, hedges: bool = True) -> Dict:
    """两独立组 Cohen's d（合并 SD）；hedges=True 同时给 Hedges g 小样本校正。方向 a-b。"""
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    n1, n2 = len(a), len(b)
    v1, v2 = np.var(a, ddof=1), np.var(b, ddof=1)
    sp = np.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)) if (n1 + n2 - 2) > 0 else np.nan
    d = (a.mean() - b.mean()) / sp if sp else np.nan
    out = {"cohens_d": round(float(d), 4), "direction": "a_minus_b"}
    if hedges:
        corr = 1 - 3 / (4 * (n1 + n2) - 9)
        out["hedges_g"] = round(float(d * corr), 4)
    return out


def cohens_dz_paired(a, b) -> Dict:
    """配对设计的效应量 d_z（基于差值 SD）。"""
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    sd = d.std(ddof=1)
    return {"cohens_dz": round(float(d.mean() / sd), 4) if sd else np.nan}


def eta_squared(groups) -> Dict:
    """ANOVA 的 eta^2 = SS_between / SS_total。"""
    groups = [np.asarray(g, dtype=float) for g in groups]
    allv = np.concatenate(groups); grand = allv.mean()
    ss_b = sum(len(g) * (g.mean() - grand) ** 2 for g in groups)
    ss_t = ((allv - grand) ** 2).sum()
    return {"eta_squared": round(float(ss_b / ss_t), 6) if ss_t else np.nan}


def omega_squared(groups) -> Dict:
    """ANOVA 的 omega^2（比 eta^2 偏差更小，推荐）。"""
    groups = [np.asarray(g, dtype=float) for g in groups]
    k = len(groups); N = sum(len(g) for g in groups)
    allv = np.concatenate(groups); grand = allv.mean()
    ss_b = sum(len(g) * (g.mean() - grand) ** 2 for g in groups)
    ss_w = sum(((g - g.mean()) ** 2).sum() for g in groups)
    df_b = k - 1
    mse = ss_w / (N - k) if (N - k) > 0 else np.nan
    om = (ss_b - df_b * mse) / (ss_b + ss_w + mse) if np.isfinite(mse) else np.nan
    return {"omega_squared": round(float(om), 6) if np.isfinite(om) else np.nan}


def rank_biserial(a, b) -> Dict:
    """Mann-Whitney 对应的秩双列相关（效应量，范围约 [-1, 1]）。"""
    from scipy import stats
    n1, n2 = len(a), len(b)
    u, _ = stats.mannwhitneyu(a, b, alternative="two-sided")
    return {"rank_biserial_r": round(float(1 - (2 * u) / (n1 * n2)), 4)}


def cramers_v(table) -> Dict:
    """分类关联强度 Cramér's V（0=独立，1=完全关联）。"""
    from scipy import stats
    arr = np.asarray(table, dtype=float)
    chi2, p, dof, _ = stats.chi2_contingency(arr)
    n = arr.sum()
    k = min(arr.shape) - 1
    v = np.sqrt(chi2 / (n * k)) if n > 0 and k > 0 else np.nan
    return {"cramers_v": round(float(v), 4), "chi2": round(float(chi2), 6), "p_value": _pval(p)}


# ---------------------------------------------------------------------------
# 9. 置信区间
# ---------------------------------------------------------------------------

def mean_ci(x, alpha: float = 0.05) -> Dict:
    """均值的 (1-alpha) 置信区间（t 分布，n 足够时稳健）。"""
    from scipy import stats
    x = np.asarray(x, dtype=float); n = len(x)
    if n < 2:
        return {"mean": round(float(np.mean(x)), 6) if n else None, "ci_low": None, "ci_high": None,
                "alpha": alpha, "note": "n<2，无法估计区间"}
    m = x.mean(); se = x.std(ddof=1) / np.sqrt(n)
    t = stats.t.ppf(1 - alpha / 2, df=n - 1)
    return {"mean": round(float(m), 6), "ci_low": round(float(m - t * se), 6),
            "ci_high": round(float(m + t * se), 6), "alpha": alpha}


def mean_diff_ci(a, b, alpha: float = 0.05) -> Dict:
    """两独立组均值差（Welch 近似）的 CI。方向 a-b。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    diff = a.mean() - b.mean()
    se = np.sqrt(np.var(a, ddof=1) / len(a) + np.var(b, ddof=1) / len(b))
    df = _welch_df(a, b)
    t = stats.t.ppf(1 - alpha / 2, df=df)
    return {"diff": round(float(diff), 6), "ci_low": round(float(diff - t * se), 6),
            "ci_high": round(float(diff + t * se), 6), "alpha": alpha}


def paired_diff_ci(a, b, alpha: float = 0.05) -> Dict:
    """配对差值均值的 CI（方向 a-b）。"""
    return mean_ci(np.asarray(a, dtype=float) - np.asarray(b, dtype=float), alpha=alpha)


def cohens_d_ci(a, b, alpha: float = 0.05, n_boot: int = 2000, seed: int = 0) -> Dict:
    """Cohen's d 的 bootstrap 95% CI。"""
    rng = np.random.default_rng(seed)
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    est = []
    for _ in range(n_boot):
        aa = rng.choice(a, size=len(a), replace=True)
        bb = rng.choice(b, size=len(b), replace=True)
        v1, v2 = np.var(aa, ddof=1), np.var(bb, ddof=1)
        sp = np.sqrt(((len(aa) - 1) * v1 + (len(bb) - 1) * v2) / (len(aa) + len(bb) - 2))
        est.append((aa.mean() - bb.mean()) / sp if sp else np.nan)
    est = np.asarray(est); est = est[np.isfinite(est)]
    lo, hi = np.percentile(est, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return {"cohens_d_ci_low": round(float(lo), 4), "cohens_d_ci_high": round(float(hi), 4),
            "n_boot": n_boot, "alpha": alpha}


def corr_ci(r: float, n: int, alpha: float = 0.05) -> Dict:
    """相关系数的 Fisher z 变换 CI。"""
    from scipy import stats
    r = max(min(r, 0.999999), -0.999999)
    z = np.arctanh(r); zcrit = stats.norm.ppf(1 - alpha / 2)
    se = 1 / np.sqrt(max(n - 3, 1))
    return {"ci_low": round(float(np.tanh(z - zcrit * se)), 4),
            "ci_high": round(float(np.tanh(z + zcrit * se)), 4), "alpha": alpha}


def wilson_ci(k: int, n: int, alpha: float = 0.05) -> Dict:
    """比例的 Wilson 置信区间（小样本/极端比例比正态近似更稳）。"""
    from scipy import stats
    if n == 0:
        return {"p": None, "ci_low": None, "ci_high": None}
    z = stats.norm.ppf(1 - alpha / 2)
    p = k / n
    denom = 1 + z ** 2 / n
    center = (p + z ** 2 / (2 * n)) / denom
    half = z * np.sqrt((p * (1 - p) + z ** 2 / (4 * n)) / n) / denom
    return {"p": _pval(p), "ci_low": round(float(center - half), 6),
            "ci_high": round(float(center + half), 6), "alpha": alpha}


def bootstrap_ci(data: Sequence[float], stat: str = "mean", alpha: float = 0.05,
                 n_boot: int = 2000, seed: int = 0) -> Dict:
    """通用 bootstrap 置信区间。stat: 'mean' | 'median'。"""
    rng = np.random.default_rng(seed)
    x = np.asarray(data, dtype=float)
    fn = np.mean if stat == "mean" else np.median
    est = [fn(rng.choice(x, size=len(x), replace=True)) for _ in range(n_boot)]
    lo, hi = np.percentile(est, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return {"stat": stat, "estimate": round(float(fn(x)), 6),
            "ci_low": round(float(lo), 6), "ci_high": round(float(hi), 6), "n_boot": n_boot, "alpha": alpha}


# ---------------------------------------------------------------------------
# 10. 后验比较
# ---------------------------------------------------------------------------

def posthoc_tukey(groups, labels) -> Dict:
    """ANOVA 显著后的 Tukey HSD（控制 FWER）。"""
    try:
        from statsmodels.stats.multicomp import pairwise_tukeyhsd
        vals = np.concatenate([np.asarray(g, dtype=float) for g in groups])
        grp = np.concatenate([[lab] * len(g) for g, lab in zip(groups, labels)])
        res = pairwise_tukeyhsd(vals, grp, alpha=0.05)
        return {"method": "Tukey HSD", "table": str(res.summary())}
    except Exception as e:
        return {"method": "Tukey HSD", "error": str(e)}


def posthoc_dunn(groups, labels) -> Dict:
    """Kruskal-Wallis 显著后的成对比较（Dunn，Holm 校正；无 scikit-posthocs 时用 MW + Holm 兜底）。"""
    try:
        import scikit_posthocs as sp
        data = pd.concat([pd.Series(np.asarray(g, dtype=float)) for g in groups], axis=1)
        data.columns = [str(l) for l in labels]
        res = sp.posthoc_dunn(data, p_adjust="holm")
        return {"method": "Dunn (Holm)", "p_values": res.round(6).to_dict()}
    except Exception:
        from scipy import stats
        pairs, praw = [], []
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                _, p = stats.mannwhitneyu(groups[i], groups[j], alternative="two-sided")
                pairs.append({"pair": f"{labels[i]} vs {labels[j]}"})
                praw.append(float(p))
        adj = adjust_pvalues(praw, method="holm")
        for pr, pr_raw, pr_adj in zip(pairs, adj["p_raw"], adj["p_adjusted"]):
            pr["p_raw"] = pr_raw; pr["p_adjusted"] = pr_adj
        return {"method": "Dunn (via Mann-Whitney + Holm)", "pairs": pairs}


# ---------------------------------------------------------------------------
# 11. 图表
# ---------------------------------------------------------------------------

def save_group_comparison(groups, labels, xlabel, ylabel, out_path, title=None) -> str:
    """小提琴 + 抖动散点 + 均值 95% CI 误差棒；保存 PNG（150 dpi）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(max(4, 0.6 * len(groups) + 2), 4.5), dpi=150)
    data = [np.asarray(g, dtype=float) for g in groups]
    parts = ax.violinplot(data, showmeans=False, showmedians=True)
    for pc in parts["bodies"]:
        pc.set_alpha(0.35)
    for i, g in enumerate(data):
        jitter = np.random.default_rng(i).normal(0, 0.04, len(g))
        ax.scatter(i + 1 + jitter, g, s=14, alpha=0.55, edgecolors="none")
        ci = mean_ci(g)
        if ci.get("ci_low") is not None:
            ax.errorbar(i + 1, ci["mean"], yerr=[[ci["mean"] - ci["ci_low"]], [ci["ci_high"] - ci["mean"]]],
                        fmt="D", color="black", capsize=4, markersize=5, lw=1.5)
    ax.set_xticks(range(1, len(labels) + 1)); ax.set_xticklabels(labels)
    ax.set_xlabel(xlabel); ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_distribution(series, xlabel, out_path, title=None, bins="auto") -> str:
    """直方图 + 核密度曲线。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    x = pd.to_numeric(series, errors="coerce").dropna().to_numpy(dtype=float)
    fig, ax = plt.subplots(figsize=(5, 3.6), dpi=150)
    ax.hist(x, bins=bins, density=True, alpha=0.5, color="#4C72B0")
    try:
        from scipy import stats
        kde = stats.gaussian_kde(x); xs = np.linspace(x.min(), x.max(), 200)
        ax.plot(xs, kde(xs), color="#C44E52", lw=2)
    except Exception:
        pass
    ax.set_xlabel(xlabel); ax.set_ylabel("density")
    if title:
        ax.set_title(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_scatter(x, y, xlabel, ylabel, out_path, title=None) -> str:
    """散点图 + 线性拟合线（连续变量关系）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    xv = pd.to_numeric(pd.Series(x), errors="coerce"); yv = pd.to_numeric(pd.Series(y), errors="coerce")
    m = xv.notna() & yv.notna()
    xv = xv[m].to_numpy(dtype=float); yv = yv[m].to_numpy(dtype=float)
    fig, ax = plt.subplots(figsize=(5, 4), dpi=150)
    ax.scatter(xv, yv, s=16, alpha=0.55, edgecolors="none")
    try:
        coef = np.polyfit(xv, yv, 1); xs = np.linspace(xv.min(), xv.max(), 100)
        ax.plot(xs, coef[0] * xs + coef[1], color="#C44E52", lw=2)
    except Exception:
        pass
    ax.set_xlabel(xlabel); ax.set_ylabel(ylabel)
    if title:
        ax.set_title(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


# ---------------------------------------------------------------------------
# 12. result.json 组装
# ---------------------------------------------------------------------------

def build_result(case_id: str, *, status: str = "complete", input_meta=None, data_quality=None,
                 descriptive=None, assumptions=None, inference=None, effect_sizes=None,
                 confidence_intervals=None, interpretation=None, charts=None,
                 reproducibility=None, uncertainty=None, warnings=None,
                 needs_human_review=None, extra_contract=None) -> Dict:
    """按统一 schema 组装 result.json；extra_contract 用于合并题面 output_contract 的额外字段。"""
    r = {
        "case_id": case_id,
        "status": status,
        "input": input_meta or {},
        "data_quality": data_quality or {},
        "descriptive": descriptive or {},
        "assumptions": assumptions or {},
        "inference": inference or {},
        "effect_sizes": effect_sizes or {},
        "confidence_intervals": confidence_intervals or {},
        "interpretation": interpretation or {},
        "charts": charts or [],
        "reproducibility": reproducibility or {},
        "evidence": [],
        "uncertainty": uncertainty or [],
        "warnings": warnings or [],
        "needs_human_review": needs_human_review or [],
        "change_log": (data_quality or {}).get("change_log", []),
    }
    if extra_contract:
        for k, v in extra_contract.items():
            r.setdefault(k, v)
    return r


def write_result(result: Dict, out_path: str) -> str:
    """写 result.json（UTF-8，无 ASCII 转义），并返回路径。"""
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2, default=str)
    return out_path
