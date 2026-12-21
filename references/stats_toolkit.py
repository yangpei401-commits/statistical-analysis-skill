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
推断检验依赖 scipy、回归/后验依赖 statsmodels；缺包时相关函数会抛出 ImportError
或返回 {"error": ...}，调用方须把错误写入 warnings/status，不得伪造计算结果。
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


def _num(x, nd: int = 6):
    """数值安全格式化：非有限值（NaN/inf）返回 None。"""
    if x is None:
        return None
    try:
        v = float(x)
    except Exception:
        return x
    if not np.isfinite(v):
        return None
    return round(v, nd) if nd is not None else v


def detect_language(text: str) -> str:
    """粗略判断任务文本语言：含 CJK 字符返回 'zh'，否则含拉丁字母返回 'en'，空文本默认 'zh'。"""
    s = str(text or "")
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in s if ("a" <= ch.lower() <= "z"))
    if cjk == 0 and latin == 0:
        return "zh"
    return "en" if latin > cjk * 2 else "zh"


def _decision(p, alpha: float = 0.05) -> str:
    """根据 p 值给出检验决策；p 缺失/非有限时返回 undefined。"""
    if p is None:
        return "undefined"
    try:
        pv = float(p)
    except Exception:
        return "undefined"
    if not np.isfinite(pv):
        return "undefined"
    return "reject_H0" if pv < alpha else "fail_to_reject_H0"


def _sanitize_json(obj):
    """递归清洗 JSON 输出：NaN/inf -> None；numpy 标量/数组 -> 原生 Python 类型。"""
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if np.isfinite(v) else None
    if isinstance(obj, float):
        return obj if np.isfinite(obj) else None
    if isinstance(obj, np.ndarray):
        return [_sanitize_json(v) for v in obj.tolist()]
    return obj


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
    by_col = {c: {"n": int(v), "pct": round(float(v) / n, 4) if n else 0.0}
              for c, v in per_col.items() if v > 0}
    high_cols = [c for c, d in by_col.items() if d["pct"] > 0.30]
    any_miss_rows = int(work.isna().any(axis=1).sum()) if n else 0
    rows_any_pct = round(any_miss_rows / n, 4) if n else 0.0
    rows_all_pct = round(float(work.isna().all(axis=1).mean()), 4) if n else 0.0
    flags = {
        "columns_over_30pct": high_cols,
        "rows_any_missing_pct": rows_any_pct,
        "rows_all_missing_pct": rows_all_pct,
        "rows_any_missing_over_50pct": bool(rows_any_pct > 0.50),
        "high_missing_warning": bool(high_cols or rows_any_pct > 0.50),
    }
    return {
        "n_records": n,
        "n_missing_cells": int(work.isna().sum().sum()),
        "by_column": by_col,
        "rows_with_any_missing": any_miss_rows,
        "flags": flags,
        "numeric_sentinel_candidates": suspects,
        "note": "numeric_sentinel_candidates 是疑似缺失编码，需结合数据字典确认后"
                " 通过 clean_table(numeric_sentinels=[...]) 显式转换为缺失；"
                "flags 标记单列缺失 >30% 或含缺失行 >50% 的高缺失情况",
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
        res["levene"] = {"statistic": _num(W), "p_value": _pval(p),
                         "homogeneous": bool(np.isfinite(p) and p >= alpha), "alpha": alpha}
    except Exception as e:
        res["levene_error"] = str(e)
    try:
        T, p2 = stats.bartlett(*g)
        res["bartlett"] = {"statistic": _num(T), "p_value": _pval(p2),
                           "homogeneous": bool(np.isfinite(p2) and p2 >= alpha), "alpha": alpha,
                           "valid_only_if_normal": True}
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
    return {"test": "Student t", "statistic": _num(t), "p_value": _pval(p),
            "df": int(len(a) + len(b) - 2), "alpha": alpha,
            "decision": _decision(p, alpha),
            "equal_var_assumed": True}


def welch_ttest(a, b, alpha: float = 0.05) -> Dict:
    """两独立组 Welch t（不需方差齐，默认推荐）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    t, p = stats.ttest_ind(a, b, equal_var=False)
    return {"test": "Welch t", "statistic": _num(t), "p_value": _pval(p),
            "df": _num(_welch_df(a, b), 4), "alpha": alpha,
            "decision": _decision(p, alpha),
            "equal_var_assumed": False}


def paired_ttest(a, b, alpha: float = 0.05) -> Dict:
    """配对 t 检验（同一对象的两次测量；先检查差值正态性）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    t, p = stats.ttest_rel(a, b)
    d = a - b
    return {"test": "paired t", "statistic": round(float(t), 6), "p_value": _pval(p),
            "df": int(len(d) - 1), "alpha": alpha,
            "decision": _decision(p, alpha),
            "mean_diff": round(float(d.mean()), 6),
            "diff_normality": normality(pd.Series(d), alpha=alpha)["conclusion"]}


def mannwhitney(a, b, alpha: float = 0.05) -> Dict:
    """两独立组 Mann-Whitney U（非正态/有序数据）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    u, p = stats.mannwhitneyu(a, b, alternative="two-sided")
    return {"test": "Mann-Whitney U", "statistic": round(float(u), 6), "p_value": _pval(p),
            "alpha": alpha, "decision": _decision(p, alpha)}


def wilcoxon(a, b, alpha: float = 0.05) -> Dict:
    """配对 Wilcoxon 符号秩检验（配对差值非正态时）。"""
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    res = stats.wilcoxon(a, b)
    return {"test": "Wilcoxon signed-rank", "statistic": round(float(res.statistic), 6),
            "p_value": _pval(res.pvalue), "alpha": alpha,
            "decision": _decision(res.pvalue, alpha)}


def oneway_anova(groups: List[Sequence[float]], alpha: float = 0.05) -> Dict:
    """单因素 ANOVA（≥3 组独立、正态、方差齐）。"""
    from scipy import stats
    f, p = stats.f_oneway(*[np.asarray(g, dtype=float) for g in groups])
    return {"test": "one-way ANOVA", "statistic": round(float(f), 6), "p_value": _pval(p),
            "df_between": len(groups) - 1, "df_within": int(sum(len(g) for g in groups) - len(groups)),
            "alpha": alpha, "decision": _decision(p, alpha)}


def kruskal_wallis(groups: List[Sequence[float]], alpha: float = 0.05) -> Dict:
    """Kruskal-Wallis H（≥3 组独立、非正态/方差齐不满足）。"""
    from scipy import stats
    h, p = stats.kruskal(*[np.asarray(g, dtype=float) for g in groups])
    return {"test": "Kruskal-Wallis H", "statistic": round(float(h), 6), "p_value": _pval(p),
            "df": len(groups) - 1, "alpha": alpha,
            "decision": _decision(p, alpha)}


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
            "decision": _decision(p, alpha)}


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
            "decision": _decision(p, alpha)}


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
        out = {"method": "Spearman", "r": _num(r, 6), "p_value": _pval(p), "n": n}
    elif method == "kendall":
        r, p = stats.kendalltau(xv, yv)
        out = {"method": "Kendall tau", "r": _num(r, 6), "p_value": _pval(p), "n": n}
    else:
        r, p = stats.pearsonr(xv, yv)
        out = {"method": "Pearson", "r": _num(r, 6), "p_value": _pval(p), "n": n}
    out["selection_reason"] = reason
    out["alpha"] = alpha
    if n > 3:
        out.update(corr_ci(r, n, alpha=alpha))
    return out


def linear_regression(df: pd.DataFrame, y: str, x_cols: Sequence[str], alpha: float = 0.05,
                      dummy_encode: bool = True, plot_path: Optional[str] = None,
                      interactions: Optional[Sequence[str]] = None) -> Dict:
    """多元线性回归（OLS，statsmodels）。

    - 仅使用 y 与 x_cols 涉及的列，按列表删缺失（报告删除行数）
    - 分类/布尔预测变量自动 one-hot（drop_first=True），并记录在 dummy_encoded
    - interactions: 形如 "x1*x2" 的交互项（数值变量乘积，加入项名 "x1:x2"）
    - 返回：系数表（coef、std_err、t、p、95% CI、标准化系数）、R²、调整 R²、F 检验、
      残差诊断（Shapiro 正态性、Durbin-Watson、Breusch-Pagan 异方差）、VIF、
      HC3 稳健标准误、Cook 距离/杠杆值、条件数
    """
    try:
        import statsmodels.api as sm
        from statsmodels.stats.outliers_influence import variance_inflation_factor
        from statsmodels.stats.stattools import durbin_watson
        from statsmodels.stats.diagnostic import het_breuschpagan
    except Exception as e:
        return {"test": "OLS multiple linear regression", "error": f"{type(e).__name__}: {e}",
                "note": "需要 statsmodels"}
    x_cols = list(x_cols)
    cols = [y] + x_cols
    missing_cols = [c for c in cols if c not in df.columns]
    if missing_cols:
        return {"test": "OLS multiple linear regression", "error": f"missing columns: {missing_cols}"}
    sub = df[cols].copy()
    n0 = len(sub)
    sub = sub.dropna()
    n_used = len(sub)
    if n_used <= len(x_cols) + 1:
        return {"test": "OLS multiple linear regression", "error": "有效样本量不足（n <= 预测变量数 + 1）",
                "n_records": int(n0), "n_used": int(n_used)}
    X = sub[x_cols].copy()
    cat_cols = [c for c in x_cols
                if (not pd.api.types.is_numeric_dtype(sub[c])) or pd.api.types.is_bool_dtype(sub[c])]
    if dummy_encode and cat_cols:
        X = pd.get_dummies(X, columns=cat_cols, drop_first=True, dtype=float)
    inter_terms: List[str] = []
    for item in (interactions or []):
        parts = [p.strip() for p in str(item).replace(":", "*").split("*") if p.strip()]
        if len(parts) < 2 or any(p not in sub.columns for p in parts):
            continue
        if not all(pd.api.types.is_numeric_dtype(sub[p]) and not pd.api.types.is_bool_dtype(sub[p])
                   for p in parts):
            continue
        name = ":".join(parts)
        if name in X.columns:
            continue
        prod = np.ones(len(sub), dtype=float)
        for p in parts:
            prod = prod * pd.to_numeric(sub[p], errors="coerce").to_numpy(dtype=float)
        if np.isfinite(prod).all():
            X[name] = prod
            inter_terms.append(name)
    X = X.astype(float)
    X = sm.add_constant(X, has_constant="add")
    yv = pd.to_numeric(sub[y], errors="coerce").astype(float)
    model = sm.OLS(yv, X).fit()
    ci = model.conf_int(alpha=alpha)
    sd_y = float(np.std(yv.to_numpy(dtype=float), ddof=1)) if len(yv) > 1 else 0.0
    coef = []
    for name in X.columns:
        std_coef = None
        if name != "const" and sd_y > 0:
            try:
                sd_x = float(np.std(X[name].to_numpy(dtype=float), ddof=1))
                std_coef = _num(float(model.params[name]) * sd_x / sd_y, 4)
            except Exception:
                std_coef = None
        coef.append({"term": str(name), "coef": _num(model.params[name]),
                     "std_err": _num(model.bse[name]), "t": _num(model.tvalues[name]),
                     "p_value": _pval(model.pvalues[name]),
                     "ci_low": _num(ci.loc[name, 0]), "ci_high": _num(ci.loc[name, 1]),
                     "std_coef": std_coef})
    out: Dict[str, Any] = {
        "test": "OLS multiple linear regression", "dependent": y, "predictors": [str(c) for c in X.columns],
        "n_records": int(n0), "n_used": int(n_used), "n_dropped_missing": int(n0 - n_used),
        "dummy_encoded": cat_cols, "interaction_terms": inter_terms, "alpha": alpha, "r2": _num(model.rsquared, 4),
        "adj_r2": _num(model.rsquared_adj, 4), "f_statistic": _num(model.fvalue),
        "f_p_value": _pval(model.f_pvalue), "decision": _decision(model.f_pvalue, alpha),
        "coefficients": coef, "residual_tests": {},
    }
    try:
        resid0 = np.asarray(model.resid, dtype=float)
        out["rmse"] = _num(float(np.sqrt(np.mean(resid0 ** 2))), 4)
        out["mae"] = _num(float(np.mean(np.abs(resid0))), 4)
        out["residual_std_error"] = _num(float(np.sqrt(model.mse_resid)), 4)
        out["aic"] = _num(float(model.aic), 2)
        out["bic"] = _num(float(model.bic), 2)
    except Exception:
        pass
    try:
        rob = model.get_robustcov_results(cov_type="HC3")
        rci = rob.conf_int(alpha=alpha)
        rob_coef = []
        for i, name in enumerate(X.columns):
            rob_coef.append({"term": str(name), "coef": _num(rob.params[i]),
                             "std_err": _num(rob.bse[i]), "t": _num(rob.tvalues[i]),
                             "p_value": _pval(rob.pvalues[i]),
                             "ci_low": _num(rci[i, 0]), "ci_high": _num(rci[i, 1])})
        out["robust_hc3"] = {"coefficients": rob_coef,
                             "note": "HC3 异方差稳健标准误；Breusch-Pagan p<alpha 时以本表 CI/p 为准"}
    except Exception as e:
        out["robust_hc3_error"] = f"{type(e).__name__}: {e}"
    try:
        infl = model.get_influence()
        cooks = np.asarray(infl.cooks_distance[0], dtype=float)
        lev = np.asarray(infl.hat_matrix_diag, dtype=float)
        thr = 4.0 / max(len(yv), 1)
        order = np.argsort(-cooks)[:5]
        idx_vals = list(sub.index)
        out["influence"] = {
            "cooks_d_max": _num(float(np.nanmax(cooks)), 4), "cooks_d_threshold": _num(thr, 4),
            "n_high_cooks": int(np.nansum(cooks > thr)),
            "top": [{"index": str(idx_vals[i]), "cooks_d": _num(float(cooks[i]), 4),
                     "leverage": _num(float(lev[i]), 4)} for i in order]}
    except Exception as e:
        out["influence_error"] = f"{type(e).__name__}: {e}"
    try:
        out["condition_number"] = _num(float(np.linalg.cond(X.to_numpy(dtype=float))), 2)
    except Exception:
        pass
    resid = model.resid
    try:
        out["residual_tests"]["shapiro"] = normality(pd.Series(resid), alpha=alpha)
        out["residual_tests"]["durbin_watson"] = _num(durbin_watson(resid), 4)
        lm, lmp, _, _ = het_breuschpagan(resid, X)
        out["residual_tests"]["breusch_pagan"] = {
            "statistic": _num(lm), "p_value": _pval(lmp),
            "homoscedastic": bool(np.isfinite(lmp) and lmp >= alpha) if lmp is not None else None,
            "note": "H0=同方差；p<alpha 提示异方差，系数 CI 应使用稳健标准误 (HC3)"}
    except Exception as e:
        out["residual_tests_error"] = f"{type(e).__name__}: {e}"
    try:
        Xv = X.drop(columns=[c for c in ["const"] if c in X.columns])
        if Xv.shape[1] >= 2:
            vifs = [{"term": str(c), "vif": _num(variance_inflation_factor(Xv.values.astype(float), i), 3)}
                    for i, c in enumerate(Xv.columns)]
            out["vif"] = vifs
            out["vif_note"] = "VIF>10 提示严重共线性，>5 需关注"
    except Exception as e:
        out["vif_error"] = f"{type(e).__name__}: {e}"
    if plot_path:
        try:
            out["charts"] = [save_residual_plots(np.asarray(resid, dtype=float),
                                                 np.asarray(model.fittedvalues, dtype=float), plot_path)]
        except Exception as e:
            out["plot_error"] = f"{type(e).__name__}: {e}"
    return out


# ---------------------------------------------------------------------------
# 8. 效应量（与设计匹配，带方向）
# ---------------------------------------------------------------------------

def cohens_d(a, b, hedges: bool = True) -> Dict:
    """两独立组 Cohen's d（合并 SD）；hedges=True 同时给 Hedges g 小样本校正。方向 a-b。

    合并 SD = 0（组内零方差）时效应量无定义，返回 None 并附 note。
    """
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    n1, n2 = len(a), len(b)
    v1, v2 = np.var(a, ddof=1), np.var(b, ddof=1)
    sp = np.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2)) if (n1 + n2 - 2) > 0 else np.nan
    if not np.isfinite(sp) or sp == 0:
        return {"cohens_d": None, "direction": "a_minus_b",
                "note": "pooled SD = 0（组内方差为 0），Cohen's d 无定义"}
    d = (a.mean() - b.mean()) / sp
    out = {"cohens_d": _num(d, 4), "direction": "a_minus_b"}
    if hedges:
        corr = 1 - 3 / (4 * (n1 + n2) - 9)
        out["hedges_g"] = _num(d * corr, 4)
    return out


def cohens_dz_paired(a, b) -> Dict:
    """配对设计的效应量 d_z（基于差值 SD）。差值 SD=0 时返回 None + note。"""
    d = np.asarray(a, dtype=float) - np.asarray(b, dtype=float)
    sd = d.std(ddof=1)
    if not np.isfinite(sd) or sd == 0:
        return {"cohens_dz": None, "note": "差值 SD = 0，d_z 无定义"}
    return {"cohens_dz": _num(d.mean() / sd, 4)}


def eta_squared(groups) -> Dict:
    """ANOVA 的 eta^2 = SS_between / SS_total。"""
    groups = [np.asarray(g, dtype=float) for g in groups]
    allv = np.concatenate(groups); grand = allv.mean()
    ss_b = sum(len(g) * (g.mean() - grand) ** 2 for g in groups)
    ss_t = ((allv - grand) ** 2).sum()
    return {"eta_squared": _num(ss_b / ss_t, 6) if ss_t else None}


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
    return {"omega_squared": _num(om, 6)}


def _bootstrap_group_effect_ci(groups, fn_name: str, alpha: float = 0.05,
                               n_boot: int = 2000, seed: int = 0) -> Dict:
    """组间效应量（omega_squared / eta_squared）的 bootstrap CI：各组内有放回重抽样。"""
    rng = np.random.default_rng(seed)
    gs = [np.asarray(g, dtype=float) for g in groups]
    fn = omega_squared if fn_name == "omega_squared" else eta_squared
    est = []
    for _ in range(n_boot):
        bg = [rng.choice(g, size=len(g), replace=True) for g in gs]
        v = fn(bg).get(fn_name)
        if v is not None and np.isfinite(v):
            est.append(v)
    if not est:
        return {"ci_low": None, "ci_high": None, "n_boot": n_boot, "alpha": alpha,
                "note": "bootstrap 无有效估计（可能组内方差为 0）"}
    lo, hi = np.percentile(est, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return {"ci_low": _num(lo, 4), "ci_high": _num(hi, 4), "n_boot": n_boot, "alpha": alpha}


def omega_squared_ci(groups, alpha: float = 0.05, n_boot: int = 2000, seed: int = 0) -> Dict:
    """omega^2 的 bootstrap 置信区间。"""
    return _bootstrap_group_effect_ci(groups, "omega_squared", alpha=alpha, n_boot=n_boot, seed=seed)


def eta_squared_ci(groups, alpha: float = 0.05, n_boot: int = 2000, seed: int = 0) -> Dict:
    """eta^2 的 bootstrap 置信区间。"""
    return _bootstrap_group_effect_ci(groups, "eta_squared", alpha=alpha, n_boot=n_boot, seed=seed)


def epsilon_squared(groups) -> Dict:
    """Kruskal-Wallis 对应的效应量 epsilon^2 = H / (n - 1)（0~1，越大组间差异越强）。"""
    from scipy import stats
    arrs = [np.asarray(g, dtype=float) for g in groups]
    h, _ = stats.kruskal(*arrs)
    n = sum(len(g) for g in arrs)
    return {"epsilon_squared": _num(h / (n - 1), 6) if n > 1 else None}


def interpret_effect_size(name: str, value) -> Optional[str]:
    """按常用阈值把效应量翻译为 negligible / small / medium / large。"""
    if value is None:
        return None
    try:
        v = abs(float(value))
    except Exception:
        return None
    if not np.isfinite(v):
        return None
    n = (name or "").lower()
    if n in ("cohens_d", "hedges_g", "cohens_dz", "rank_biserial_r", "r", "rho", "spearman_r", "pearson_r"):
        cuts = (0.2, 0.5, 0.8)
    elif n in ("eta_squared", "omega_squared", "epsilon_squared", "r_squared"):
        cuts = (0.01, 0.06, 0.14)
    elif n in ("cramers_v",):
        cuts = (0.1, 0.3, 0.5)
    else:
        return None
    if v < cuts[0]:
        return "negligible"
    if v < cuts[1]:
        return "small"
    if v < cuts[2]:
        return "medium"
    return "large"


def rank_biserial(a, b) -> Dict:
    """Mann-Whitney 对应的秩双列相关（效应量，范围约 [-1, 1]）。

    符号约定：正值表示 a 组倾向于更大（与 a-b 方向一致）。
    公式 r = 2*U1/(n1*n2) - 1，U1 为 a 组的 Mann-Whitney U 统计量。
    """
    from scipy import stats
    a = np.asarray(a, dtype=float); b = np.asarray(b, dtype=float)
    n1, n2 = len(a), len(b)
    u, _ = stats.mannwhitneyu(a, b, alternative="two-sided")
    if n1 == 0 or n2 == 0:
        return {"rank_biserial_r": None}
    return {"rank_biserial_r": _num(2.0 * u / (n1 * n2) - 1.0, 4)}


def cramers_v(table) -> Dict:
    """分类关联强度 Cramér's V（0=独立，1=完全关联）。"""
    from scipy import stats
    arr = np.asarray(table, dtype=float)
    chi2, p, dof, _ = stats.chi2_contingency(arr)
    n = arr.sum()
    k = min(arr.shape) - 1
    v = np.sqrt(chi2 / (n * k)) if n > 0 and k > 0 else np.nan
    return {"cramers_v": _num(v, 4), "chi2": _num(chi2), "p_value": _pval(p)}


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
    if len(est) == 0:
        return {"cohens_d_ci_low": None, "cohens_d_ci_high": None, "n_boot": n_boot, "alpha": alpha,
                "note": "bootstrap 无有效估计（可能组内方差为 0）"}
    lo, hi = np.percentile(est, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return {"cohens_d_ci_low": _num(lo, 4), "cohens_d_ci_high": _num(hi, 4),
            "n_boot": n_boot, "alpha": alpha}


def corr_ci(r: float, n: int, alpha: float = 0.05) -> Dict:
    """相关系数的 Fisher z 变换 CI。"""
    from scipy import stats
    if r is None or not np.isfinite(r) or n <= 3:
        return {"ci_low": None, "ci_high": None, "alpha": alpha,
                "note": "r 非有限或 n<=3，无法计算 CI"}
    r = max(min(float(r), 0.999999), -0.999999)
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

def posthoc_tukey(groups, labels, alpha: float = 0.05) -> Dict:
    """ANOVA 显著后的 Tukey HSD（控制 FWER）。返回结构化 pairs（含校正 p、CI、配对效应量）。"""
    try:
        from statsmodels.stats.multicomp import pairwise_tukeyhsd
        vals = np.concatenate([np.asarray(g, dtype=float) for g in groups])
        grp = np.concatenate([[str(lab)] * len(g) for g, lab in zip(groups, labels)])
        res = pairwise_tukeyhsd(vals, grp, alpha=alpha)
        summary = res.summary()
        pairs = []
        for r in summary.data[1:]:
            # 行格式: group1, group2, meandiff, p-adj, lower, upper, reject
            rej = r[6]
            if isinstance(rej, str):
                rej = rej.strip().lower() == "true"
            pairs.append({"group1": str(r[0]), "group2": str(r[1]),
                          "mean_diff": _num(r[2]), "p_adjusted": _pval(r[3]),
                          "ci_low": _num(r[4]), "ci_high": _num(r[5]), "reject": bool(rej)})
        by_label = {str(l): np.asarray(g, dtype=float) for l, g in zip(labels, groups)}
        for pr in pairs:
            a = by_label.get(pr["group1"]); b = by_label.get(pr["group2"])
            if a is not None and b is not None:
                pr["effect_size"] = cohens_d(a, b, hedges=True)
        return {"method": "Tukey HSD", "alpha": alpha, "pairs": pairs, "table": str(summary)}
    except Exception as e:
        return {"method": "Tukey HSD", "error": f"{type(e).__name__}: {e}"}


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

_CJK_FONT = None


def _configure_matplotlib():
    """统一设置 Agg 与中文字体回退（有 CJK 字体则用，否则退回 DejaVu Sans 并禁用 unicode minus）。"""
    global _CJK_FONT
    try:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import font_manager
        if _CJK_FONT is None:
            candidates = ["Noto Sans CJK SC", "Noto Sans CJK JP", "Noto Sans SC", "Source Han Sans SC",
                          "WenQuanYi Zen Hei", "WenQuanYi Micro Hei", "SimHei", "Microsoft YaHei",
                          "PingFang SC", "Arial Unicode MS"]
            try:
                avail = {f.name for f in font_manager.fontManager.ttflist}
            except Exception:
                avail = set()
            _CJK_FONT = next((c for c in candidates if c in avail), "DejaVu Sans")
        matplotlib.rcParams["font.family"] = "sans-serif"
        matplotlib.rcParams["font.sans-serif"] = [_CJK_FONT, "DejaVu Sans", "Arial"]
        matplotlib.rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


def save_group_comparison(groups, labels, xlabel, ylabel, out_path, title=None) -> str:
    """小提琴 + 抖动散点 + 均值 95% CI 误差棒；保存 PNG（150 dpi）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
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
    _configure_matplotlib()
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
    _configure_matplotlib()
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


def save_residual_plots(residuals, fitted, out_path, title=None) -> str:
    """回归诊断两联图：残差 vs 拟合值（含 0 线与 LOWESS 趋势）、残差 QQ 图。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
    from scipy import stats as _stats
    r = np.asarray(residuals, dtype=float); f = np.asarray(fitted, dtype=float)
    fig, axes = plt.subplots(1, 2, figsize=(9, 4), dpi=150)
    axes[0].scatter(f, r, s=14, alpha=0.55, edgecolors="none")
    axes[0].axhline(0, color="#C44E52", lw=1.2)
    axes[0].set_xlabel("fitted"); axes[0].set_ylabel("residual")
    axes[0].set_title("Residuals vs fitted")
    (osm, osr), _ = _stats.probplot(r, dist="norm")
    axes[1].scatter(osm, osr, s=14, alpha=0.55, edgecolors="none")
    lim = [min(osm.min(), osr.min()), max(osm.max(), osr.max())]
    axes[1].plot(lim, lim, color="#C44E52", lw=1.2)
    axes[1].set_xlabel("theoretical quantiles"); axes[1].set_ylabel("sample quantiles")
    axes[1].set_title("Normal Q-Q")
    if title:
        fig.suptitle(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_correlation_matrix(df, cols=None, out_path="correlation_matrix.png",
                            method="pearson", title=None) -> str:
    """相关矩阵热图（数值列；含显著星号标注）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
    num = df.select_dtypes(include=[np.number])
    if cols:
        cols = [c for c in cols if c in num.columns]
    else:
        cols = list(num.columns)
    if len(cols) < 2:
        raise ValueError("至少需要 2 个数值列才能画相关矩阵")
    sub = num[cols].apply(pd.to_numeric, errors="coerce").dropna()
    corr = sub.corr(method=method)
    n = len(sub)
    fig, ax = plt.subplots(figsize=(max(4, 0.6 * len(cols) + 1.5), max(3.5, 0.55 * len(cols) + 1.5)), dpi=150)
    im = ax.imshow(corr.to_numpy(dtype=float), vmin=-1, vmax=1, cmap="RdBu_r")
    ax.set_xticks(range(len(cols))); ax.set_xticklabels(cols, rotation=45, ha="right")
    ax.set_yticks(range(len(cols))); ax.set_yticklabels(cols)
    for i in range(len(cols)):
        for j in range(len(cols)):
            v = corr.iat[i, j]
            ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=8,
                    color="white" if abs(v) > 0.6 else "black")
    fig.colorbar(im, ax=ax, shrink=0.8)
    ax.set_title(title or f"{method} correlation matrix (n={n})")
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_group_counts(series, xlabel, out_path="group_counts.png", title=None, top=15) -> str:
    """分类变量频数条形图（最多展示前 top 个取值）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
    vc = pd.Series(series).astype("object").fillna("<missing>").value_counts().head(top)
    fig, ax = plt.subplots(figsize=(max(4, 0.55 * len(vc) + 1.5), 3.8), dpi=150)
    ax.bar(range(len(vc)), vc.to_numpy(), color="#4C72B0", alpha=0.85)
    ax.set_xticks(range(len(vc))); ax.set_xticklabels([str(x) for x in vc.index], rotation=30, ha="right")
    ax.set_xlabel(xlabel); ax.set_ylabel("count")
    if title:
        ax.set_title(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_paired_lines(a, b, label_a, label_b, out_path, title=None) -> str:
    """配对设计：前后/两组配对连线图（每条线为一个配对单元）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
    av = np.asarray(a, dtype=float); bv = np.asarray(b, dtype=float)
    fig, ax = plt.subplots(figsize=(4.5, 4), dpi=150)
    for x0, x1, y0, y1 in zip(np.zeros(len(av)), np.ones(len(bv)), av, bv):
        ax.plot([0, 1], [y0, y1], color="#4C72B0", alpha=0.35, lw=1)
    ax.scatter(np.zeros(len(av)), av, s=14, color="#4C72B0", alpha=0.7)
    ax.scatter(np.ones(len(bv)), bv, s=14, color="#C44E52", alpha=0.7)
    ax.set_xticks([0, 1]); ax.set_xticklabels([str(label_a), str(label_b)])
    ax.set_ylabel("value")
    if title:
        ax.set_title(title)
    fig.tight_layout(); fig.savefig(out_path); plt.close(fig)
    return out_path


def save_contingency_plot(table: pd.DataFrame, out_path, title=None) -> str:
    """列联表堆叠条形图（行变量为 x，列变量各水平堆叠）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _configure_matplotlib()
    tab = pd.DataFrame(table)
    fig, ax = plt.subplots(figsize=(max(4, 0.5 * len(tab) + 2), 4), dpi=150)
    bottom = np.zeros(len(tab), dtype=float)
    for col in tab.columns:
        vals = tab[col].to_numpy(dtype=float)
        ax.bar(range(len(tab)), vals, bottom=bottom, label=str(col), alpha=0.85)
        bottom = bottom + vals
    ax.set_xticks(range(len(tab))); ax.set_xticklabels([str(i) for i in tab.index], rotation=30, ha="right")
    ax.set_ylabel("count"); ax.legend(fontsize=8, frameon=False)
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
    """写 result.json（UTF-8，无 ASCII 转义，严格 JSON：NaN/inf 转 None，numpy 标量转原生类型）。"""
    clean = _sanitize_json(result)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2, default=str, allow_nan=False)
    return out_path


# ---------------------------------------------------------------------------
# 13. 一致性自审（交付前门禁）与契约别名映射
# ---------------------------------------------------------------------------

def audit_result(result: Dict) -> Dict:
    """对 result.json 做统计一致性与完整性自审，返回 {overall, n_pass, n_warn, n_fail, checks}。

    检查项覆盖常见统计误用：p 与 95% CI 结论一致性、检验方法与组数匹配、
    多组比较是否多重校正、参数检验前是否报告假设检验、效应量与区间是否齐备、
    样本量核算是否自洽、change_log 账目、output_contract 字段齐全、严格 JSON。
    """
    import math as _math
    checks: List[Dict[str, Any]] = []

    def add(cid: str, desc: str, status: str, detail: str = "") -> None:
        checks.append({"id": cid, "description": desc, "status": status, "detail": detail})

    r = result or {}
    add("case_id_present", "结果包含 case_id", "pass" if r.get("case_id") else "fail")

    def has_nonfinite(o: Any) -> bool:
        if isinstance(o, float):
            return not _math.isfinite(o)
        if isinstance(o, dict):
            return any(has_nonfinite(v) for v in o.values())
        if isinstance(o, (list, tuple)):
            return any(has_nonfinite(v) for v in o)
        return False

    add("json_finite", "JSON 中无 NaN/Infinity", "fail" if has_nonfinite(r) else "pass")

    inf = r.get("inference") or {}
    test = inf.get("test")
    if not test and inf.get("method") and inf.get("r") is not None:
        test = f"{inf.get('method')} correlation"
    tl = str(test or "").lower()
    design = ((r.get("assumptions") or {}).get("design") or {})
    k = design.get("n_groups") or design.get("k") or design.get("n_levels")
    is_error = (not test) or tl in ("none", "error", "") or bool(inf.get("error"))
    add("test_reported", "报告了所选检验方法", "warn" if is_error else "pass",
        "" if not is_error else str(inf.get("error", test)))

    is_nonparam = any(x in tl for x in ("kruskal", "mann", "wilcoxon", "friedman", "dunn",
                                        "spearman", "kendall"))
    is_corr = any(x in tl for x in ("correlation", "pearson", "spearman", "kendall"))
    is_ttest = any(x in tl for x in ("student t", "welch t", "paired t", "t-test", "t test"))
    is_anova = ("anova" in tl) and ("kruskal" not in tl)
    is_reg = ("regression" in tl) or ("ols" in tl)
    design_type = str(design.get("type", "")).lower()
    is_descriptive = ("descriptive" in tl) or design_type in ("descriptive", "data_quality")
    is_chisq = any(x in tl for x in ("chi-square", "chi square", "chi2", "fisher"))
    is_paired = ("paired" in tl) or ("wilcoxon signed" in tl)

    eff = ((r.get("effect_sizes") or {}).get("primary") or {})
    if is_descriptive:
        add("effect_size_reported", "报告主效应量（含方向/解释）", "na", "描述性分析不要求效应量")
    else:
        add("effect_size_reported", "报告主效应量（含方向/解释）",
            "pass" if eff.get("name") and eff.get("value") is not None else "warn",
            f"{eff.get('name')}={eff.get('value')}" if eff else "缺少 effect_sizes.primary")

    ci_wrap = r.get("confidence_intervals") or {}
    ci = ci_wrap.get("primary") if isinstance(ci_wrap.get("primary"), dict) else None
    has_ci = bool(ci and ci.get("low") is not None and ci.get("high") is not None) or bool(
        ci_wrap.get("coefficients") or ci_wrap.get("all"))
    if is_descriptive:
        add("confidence_interval_reported", "报告关键估计的置信区间", "na", "描述性分析不要求")
    else:
        add("confidence_interval_reported", "报告关键估计的置信区间", "pass" if has_ci else "warn")

    p = inf.get("p_value")
    alpha = inf.get("alpha", 0.05)
    comparable = is_ttest or is_corr
    if is_descriptive or is_chisq:
        add("p_ci_consistency", "p<α 与 (1-α) CI 不含 0 一致", "na",
            "描述性分析/卡方/OR 不使用与 0 可比的均值差区间")
    elif (comparable and p is not None and ci
            and ci.get("low") is not None and ci.get("high") is not None):
        excludes_zero = not (float(ci["low"]) <= 0 <= float(ci["high"]))
        if bool(float(p) < float(alpha)) != excludes_zero:
            add("p_ci_consistency", "p<α 与 (1-α) CI 不含 0 一致", "warn",
                f"p={p}, CI=[{ci.get('low')}, {ci.get('high')}]")
        else:
            add("p_ci_consistency", "p<α 与 (1-α) CI 不含 0 一致", "pass")
    else:
        add("p_ci_consistency", "p<α 与 (1-α) CI 不含 0 一致", "na", "该检验/效应量无与 0 可比的区间")

    ph = inf.get("posthoc") or {}
    if is_descriptive or is_chisq:
        add("multiple_comparison_correction", "多组比较做了多重比较校正", "na", "描述性分析/卡方不适用")
    elif k is not None and k > 2:
        method = str(ph.get("method", ""))
        corrected = bool(method) and any(w in method.lower() for w in
                                         ["tukey", "dunn", "holm", "bonferroni", "fdr", "bh"])
        add("multiple_comparison_correction", "多组比较做了多重比较校正",
            "pass" if corrected else "fail", f"k={k}, posthoc={method or 'none'}")
    else:
        add("multiple_comparison_correction", "多组比较做了多重比较校正", "na", "非多组比较")

    parametric = (is_ttest or is_anova) and not is_nonparam
    ass = r.get("assumptions") or {}
    if is_descriptive:
        add("assumptions_checked", "参数检验前报告正态性/方差齐性检验", "na", "描述性分析")
    elif is_chisq:
        has_exp = bool(ass.get("expected_frequencies"))
        add("assumptions_checked", "参数检验前报告正态性/方差齐性检验",
            "pass" if has_exp else "warn", "卡方要求期望频数检查" if not has_exp else "已报告期望频数")
    elif parametric:
        has_ass = bool(ass.get("normality")) and bool(
            ass.get("variance_homogeneity") or is_paired)
        add("assumptions_checked", "参数检验前报告正态性/方差齐性检验", "pass" if has_ass else "fail")
    else:
        add("assumptions_checked", "参数检验前报告正态性/方差齐性检验", "na",
            "回归" if is_reg else ("相关" if is_corr else "非参数/描述"))

    if is_ttest and k is not None and k > 2:
        add("test_design_match", "检验方法与组数匹配（未用两样本 t 检验比较 >2 组）", "fail",
            f"test={test}, k={k}")
    elif is_chisq:
        n_r = design.get("n_levels_row") or design.get("n_levels")
        n_c = design.get("n_levels_col")
        ok_design = n_r is not None and n_c is not None and int(n_r) >= 2 and int(n_c) >= 2
        add("test_design_match", "检验方法与组数匹配", "pass" if ok_design else "warn",
            f"row_levels={n_r}, col_levels={n_c}")
    elif test and not is_error:
        add("test_design_match", "检验方法与组数匹配", "pass")
    else:
        add("test_design_match", "检验方法与组数匹配", "na")

    sa = r.get("analysis_sample") or {}
    if sa.get("n_total") is not None and sa.get("n_used") is not None and sa.get("n_excluded") is not None:
        ok = int(sa["n_used"]) + int(sa["n_excluded"]) == int(sa["n_total"])
        add("sample_accounting", "样本量核算：n_used + n_excluded = n_total",
            "pass" if ok else "fail", f"n_total={sa.get('n_total')}, n_used={sa.get('n_used')}, "
                                      f"n_excluded={sa.get('n_excluded')}")
    else:
        add("sample_accounting", "样本量核算：n_used + n_excluded = n_total", "na", "未提供 analysis_sample")

    dq = r.get("data_quality") or {}
    cl = r.get("change_log") or dq.get("change_log") or []
    clean_data = (int(dq.get("missing", {}).get("n_missing_cells", 0) or 0) == 0
                  and int(dq.get("duplicates", {}).get("exact_duplicates", 0) or 0) == 0)
    add("cleaning_logged", "缺失/重复/异常检测与清洗留有记录",
        "pass" if (cl or clean_data) else "warn", f"change_log_entries={len(cl)}")

    summary = [c for c in cl if isinstance(c, dict) and c.get("step") == "summary"]
    if summary and summary[-1].get("n_removed_total") is not None:
        s = summary[-1]
        ok = (int(s.get("n_before", 0)) - int(s.get("n_after", 0))) == int(s.get("n_removed_total", 0))
        add("change_log_accounting", "change_log 汇总账目（n_before - n_after = n_removed_total）",
            "pass" if ok else "fail")
    else:
        add("change_log_accounting", "change_log 汇总账目", "na", "无汇总条目")

    sens = r.get("sensitivity_analysis") or {}
    if sens.get("variants"):
        add("sensitivity_checked", "对去重/异常值处理做了敏感性分析",
            "pass" if sens.get("robust") in (True, False) else "warn", f"robust={sens.get('robust')}")
    else:
        add("sensitivity_checked", "对去重/异常值处理做了敏感性分析", "na")

    cc = r.get("contract_check")
    if cc and cc.get("checked"):
        add("contract_fields", "output_contract 字段齐全",
            "pass" if cc.get("present") else "fail", str(cc.get("missing")))
    else:
        add("contract_fields", "output_contract 字段齐全", "na", "无结构化 contract")

    # 效应量取值范围
    ev = eff.get("value") if eff else None
    if is_descriptive or ev is None:
        add("effect_size_range", "效应量在合理范围内", "na")
    else:
        en = str(eff.get("name", "")).lower()
        bad_range = False
        try:
            v = float(ev)
            # R²/η²/Cramér's V 理论上 ∈ [0,1]；adj R²、ω²、ε² 为样本估计量可为负（效应接近 0 时），允许 [-1,1]
            if en in ("r_squared", "eta_squared") or "cramer" in en:
                bad_range = not (0.0 <= v <= 1.0)
            elif en in ("adj_r2", "pearson_r", "spearman_rho", "kendall_tau", "rank_biserial_r") \
                    or any(x in en for x in ("omega", "epsilon")):
                bad_range = not (-1.0 <= v <= 1.0)
        except Exception:
            bad_range = False
        add("effect_size_range", "效应量在合理范围内", "fail" if bad_range else "pass",
            f"{eff.get('name')}={ev}")

    # 回归系数 CI 与 p 一致性
    if is_reg and inf.get("coefficients"):
        bad = []
        for c in inf.get("coefficients", []):
            if not isinstance(c, dict):
                continue
            try:
                coef, lo, hi = float(c.get("coef")), float(c.get("ci_low")), float(c.get("ci_high"))
                pv = c.get("p_value")
                if not (lo <= coef <= hi):
                    bad.append(f"{c.get('term')}: coef {coef} outside CI [{lo},{hi}]")
                if pv is not None and bool(float(pv) < float(alpha)) == (lo <= 0 <= hi):
                    bad.append(f"{c.get('term')}: p={pv} inconsistent with CI [{lo},{hi}]")
            except Exception:
                continue
        add("regression_ci_consistency", "回归系数落在 CI 内且 p<α 与 CI 不含 0 一致",
            "warn" if bad else "pass", "; ".join(bad[:6]))
    else:
        add("regression_ci_consistency", "回归系数落在 CI 内且 p<α 与 CI 不含 0 一致", "na")

    # posthoc 校正后 p 与原始 p 一致性
    pairs = ph.get("pairs") if isinstance(ph, dict) else None
    if pairs:
        bad = []
        for pr in pairs:
            if isinstance(pr, dict) and pr.get("p_raw") is not None and pr.get("p_adjusted") is not None:
                try:
                    if float(pr["p_adjusted"]) + 1e-9 < float(pr["p_raw"]):
                        bad.append(str(pr.get("pair") or pr.get("group1")))
                except Exception:
                    continue
        add("posthoc_p_consistent", "校正后 p 不小于原始 p", "warn" if bad else "pass",
            ", ".join(bad[:6]))
    else:
        add("posthoc_p_consistent", "校正后 p 不小于原始 p", "na")

    add("interpretation_present", "包含结果解读文本",
        "pass" if str(r.get("interpretation") or "").strip() else "warn")

    n_fail = sum(1 for c in checks if c["status"] == "fail")
    n_warn = sum(1 for c in checks if c["status"] == "warn")
    n_pass = sum(1 for c in checks if c["status"] == "pass")
    overall = "fail" if n_fail else ("warn" if n_warn else "pass")
    return {"overall": overall, "n_pass": n_pass, "n_warn": n_warn, "n_fail": n_fail, "checks": checks}


def map_contract_aliases(result: Dict, missing_fields: Sequence[str]) -> Dict[str, Any]:
    """把题面 output_contract 的常见字段名（别名）映射到 result 中的已有内容。"""
    import re as _re
    inf = result.get("inference") or {}
    eff = ((result.get("effect_sizes") or {}).get("primary") or {})
    ci_wrap = result.get("confidence_intervals") or {}
    ci = ci_wrap.get("primary") if isinstance(ci_wrap.get("primary"), dict) else {}
    sa = result.get("analysis_sample") or {}
    dq = result.get("data_quality") or {}
    ass = result.get("assumptions") or {}
    desc = result.get("descriptive") or {}

    def _n_used():
        if sa.get("n_used") is not None:
            return sa.get("n_used")
        for d in desc.values():
            if isinstance(d, dict) and d.get("n") is not None:
                return d.get("n")
        return inf.get("n_used")

    def _p_value():
        v = inf.get("p_value")
        if v is not None:
            return v
        for k in ("f_p_value", "p_value_adjusted", "p_raw"):
            if inf.get(k) is not None:
                return inf.get(k)
        return None

    def _test_stat():
        v = inf.get("statistic")
        if v is not None:
            return v
        for k in ("f_statistic", "r", "chi_square", "t_statistic"):
            if inf.get(k) is not None:
                return inf.get(k)
        if inf.get("odds_ratio") is not None and "fisher" in str(inf.get("test", "")).lower():
            return inf.get("odds_ratio")
        return None

    aliases: Dict[str, Any] = {
        "test": inf.get("test"), "test_used": inf.get("test"), "statistical_test": inf.get("test"),
        "method": inf.get("test"), "analysis_method": inf.get("test"),
        "statistic": _test_stat(), "test_statistic": _test_stat(), "stat": _test_stat(),
        "p_value": _p_value(), "p_value_corrected": inf.get("p_value_adjusted"),
        "pvalue": _p_value(), "p": _p_value(),
        "rmse": inf.get("rmse"), "mae": inf.get("mae"), "rse": inf.get("residual_std_error"),
        "aic": inf.get("aic"), "bic": inf.get("bic"),
        "df": inf.get("df", inf.get("df_within")), "degrees_of_freedom": inf.get("df", inf.get("df_within")),
        "alpha": inf.get("alpha", 0.05),
        "effect_size": eff.get("value"), "effect_size_name": eff.get("name"),
        "effect_size_interpretation": eff.get("interpretation"),
        "odds_ratio": inf.get("odds_ratio", ((result.get("effect_sizes") or {}).get("all") or {}).get("odds_ratio")),
        "or": inf.get("odds_ratio", ((result.get("effect_sizes") or {}).get("all") or {}).get("odds_ratio")),
        "n_pairs": sa.get("n_pairs"), "pairs": sa.get("n_pairs"), "paired": (ass.get("design") or {}).get("pairing"),
        "confidence_interval": ({"low": ci.get("low"), "high": ci.get("high"), "alpha": ci.get("alpha")}
                                if ci.get("low") is not None else None),
        "ci": ([ci.get("low"), ci.get("high")] if ci.get("low") is not None else None),
        "ci_95": ([ci.get("low"), ci.get("high")] if ci.get("low") is not None else None),
        "n": _n_used(), "n_used": _n_used(), "sample_size": _n_used(), "n_total": sa.get("n_total"),
        "n_excluded": sa.get("n_excluded"),
        "missing_count": (dq.get("missing") or {}).get("n_missing_cells"),
        "missing_cells": (dq.get("missing") or {}).get("n_missing_cells"),
        "duplicates": (dq.get("duplicates") or {}).get("exact_duplicates"),
        "cleaning_log": result.get("change_log"), "change_log": result.get("change_log"),
        "normality": ass.get("normality"), "normality_test": ass.get("normality"),
        "variance_homogeneity": ass.get("variance_homogeneity"),
        "homogeneity_test": ass.get("variance_homogeneity"),
        "design": ass.get("design"),
        "interpretation": result.get("interpretation"), "conclusion": result.get("interpretation"),
        "summary": result.get("interpretation"),
        "warnings": result.get("warnings"), "needs_human_review": result.get("needs_human_review"),
        "evidence": result.get("evidence"), "decision_trace": result.get("decision_trace"),
        "sensitivity_analysis": result.get("sensitivity_analysis"),
        "consistency_checks": result.get("consistency_checks"),
        "analysis_sample": result.get("analysis_sample"),
        "charts": result.get("charts"), "reproducibility": result.get("reproducibility"),
        "status": result.get("status"), "case_id": result.get("case_id"),
    }
    out: Dict[str, Any] = {}
    inp = result.get("input") or {}

    def _fuzzy(key: str, toks: set):
        # 单字/词按 token 精确匹配（避免 "descriptive" 命中 "script" 之类的子串误配）；
        # 含下划线的组合词按子串匹配（如 "p_value"、"cleaned_data"）。
        def has(*words):
            for w in words:
                if "_" in w:
                    if w in key:
                        return True
                elif w in toks:
                    return True
            return False

        if has("case") and has("id"):
            return result.get("case_id")
        if has("status",):
            return result.get("status")
        if has("data_dictionary", "dictionary", "dictionaries", "schema", "field_list", "variable_list"):
            return result.get("data_dictionary")
        if has("unit", "units"):
            return result.get("data_dictionary")
        if has("clean", "cleaned") and has("path", "file", "dataset", "data"):
            return (result.get("reproducibility") or {}).get("cleaned_data_path")
        if has("raw") and has("path", "file", "snapshot"):
            return (result.get("input") or {}).get("raw_snapshot")
        if has("report") and has("path", "file"):
            return (result.get("reproducibility") or {}).get("report_path")
        if has("missing",):
            return dq.get("missing")
        if has("duplicate", "duplicates", "dup", "dups"):
            return dq.get("duplicates")
        if has("outlier", "outliers"):
            return dq.get("outliers")
        if has("change_log", "changelog", "cleaning", "clean_log", "preprocess", "wrangling", "wrangl"):
            return result.get("change_log")
        if has("quality",):
            return {"missing": dq.get("missing"), "duplicates": dq.get("duplicates"),
                    "outliers": dq.get("outliers"), "change_log": result.get("change_log")}
        if has("normal", "normality", "shapiro", "dagostino"):
            return ass.get("normality")
        if has("homogen", "homogeneity", "levene", "bartlett", "variance", "variances"):
            return ass.get("variance_homogeneity")
        if has("assumption", "assumptions", "hypothesis", "precondition"):
            return ass
        if has("design",):
            return ass.get("design")
        if has("odds", "oddsratio"):
            return inf.get("odds_ratio", ((result.get("effect_sizes") or {}).get("all") or {}).get("odds_ratio"))
        if has("pair", "pairs", "paired", "n_pairs"):
            return sa.get("n_pairs", inf.get("n_pairs"))
        if has("p_value", "pvalue", "p_val", "pval", "pvalues") or "p" in toks or key in ("sig", "significance"):
            return _p_value()
        if has("posthoc", "post_hoc", "pairwise"):
            return inf.get("posthoc")
        if has("coef", "coefficients", "beta", "betas", "parameter", "parameters"):
            return inf.get("coefficients")
        if has("r2", "r_squared", "adj_r2", "goodness"):
            return {"r2": inf.get("r2"), "adj_r2": inf.get("adj_r2"),
                    "f_statistic": inf.get("f_statistic"), "f_p_value": inf.get("f_p_value")}
        if has("df", "degree", "degrees"):
            return inf.get("df", inf.get("df_within"))
        if ("test" in toks or "tests" in toks or "method" in toks or "technique" in toks
                or "approach" in toks) and "statistic" not in toks:
            return inf.get("test")
        if "statistic" in toks or "stat" in toks or "stats" in toks or key.endswith("_statistic"):
            return _test_stat()
        if key in ("rmse", "mae", "rse", "residual_standard_error", "aic", "bic"):
            return {"rmse": inf.get("rmse"), "mae": inf.get("mae"), "rse": inf.get("residual_std_error"),
                    "aic": inf.get("aic"), "bic": inf.get("bic")}
        if has("confidence", "interval", "intervals") or "ci" in toks:
            return result.get("confidence_intervals")
        if has("effect", "effects"):
            return result.get("effect_sizes")
        if has("excluded", "sample_size", "sample", "samples", "n_total", "n_used") or "n" in toks:
            return result.get("analysis_sample")
        if has("practical", "interpretation", "interpretations", "conclusion", "conclusions",
               "finding", "findings", "narrative", "answer", "summary_text"):
            return result.get("interpretation")
        if has("uncertainty", "uncertain", "limitation", "limitations", "caveat", "caveats", "risk"):
            return result.get("uncertainty")
        if has("warning", "warnings", "issue", "issues", "problem", "problems"):
            return result.get("warnings")
        if has("review", "manual", "human", "todo", "confirm", "confirmation"):
            return result.get("needs_human_review")
        if has("evidence", "source", "sources", "provenance", "location", "citation", "citations",
               "reference", "references"):
            return result.get("evidence")
        if has("chart", "charts", "figure", "figures", "image", "images", "plot", "plots",
               "visual", "visualization", "visualisation"):
            if has("rationale", "detail", "details", "explain", "explanation", "why", "reason",
                   "reasons", "select", "selection"):
                return result.get("charts_detail")
            return result.get("charts")
        if has("sensitivity", "sensitive", "robust", "robustness"):
            return result.get("sensitivity_analysis")
        if has("audit", "consistency", "quality_check", "gate"):
            return result.get("consistency_checks")
        if has("reproducibility", "reproducible", "reproduce", "seed", "version", "environment",
               "code", "script", "scripts", "log", "logs", "command", "commands"):
            return result.get("reproducibility")
        if has("descriptive", "description", "summary_stat", "summary_statistics", "basic_stat"):
            return result.get("descriptive")
        if has("subanalyses", "subanalysis", "sub_analyses", "per_question"):
            return result.get("subanalyses")
        if has("sql", "query", "queries", "table", "tables", "database", "db"):
            return inp
        if has("input", "data_file", "dataset", "path", "paths", "file", "files"):
            return inp
        return None

    for f in (missing_fields or []):
        key = _re.sub(r"[^a-z0-9]+", "_", str(f).strip().lower()).strip("_")
        toks = {t for t in key.split("_") if t}
        if key in aliases and aliases[key] is not None:
            out[f] = aliases[key]
            continue
        val = _fuzzy(key, toks)
        if val is not None:
            out[f] = val
    return out


# ---------------------------------------------------------------------------
# 14. 数据字典 / 异常值汇总（用于结果完整性与评审核验）
# ---------------------------------------------------------------------------

def data_dictionary(df: pd.DataFrame, columns: Optional[Sequence[str]] = None,
                    units: Optional[Dict[str, str]] = None, sample_values: int = 3,
                    max_categories: int = 10) -> Dict[str, Dict[str, Any]]:
    """自动生成数据字典：列名、dtype、非空/缺失数、唯一值数、角色、范围/高频取值、单位、示例值。"""
    out: Dict[str, Dict[str, Any]] = {}
    units = units or {}
    cols = list(columns) if columns is not None else list(df.columns)
    for c in cols:
        if c not in df.columns:
            continue
        s = df[c]
        info: Dict[str, Any] = {"dtype": str(s.dtype),
                                "n_non_null": int(s.notna().sum()),
                                "n_missing": int(s.isna().sum()),
                                "n_unique": int(s.nunique(dropna=True))}
        try:
            if pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
                info["role"] = "numeric"
                info["min"] = _num(s.min())
                info["max"] = _num(s.max())
                if info["n_unique"] <= max_categories:
                    info["role"] = "categorical_numeric"
                    info["top_values"] = [str(x) for x in s.dropna().value_counts().head(max_categories).index.tolist()]
            else:
                info["role"] = "categorical"
                info["top_values"] = [str(x) for x in s.dropna().astype(str).value_counts().head(max_categories).index.tolist()]
        except Exception:
            info["role"] = "other"
        if str(c) in units:
            info["unit"] = str(units[str(c)])
        elif str(c).lower() in units:
            info["unit"] = str(units[str(c).lower()])
        info["unit_confirmed"] = bool(info.get("unit"))
        try:
            info["sample_values"] = [str(x) for x in s.dropna().head(sample_values).tolist()]
        except Exception:
            pass
        out[str(c)] = info
    return out


def outlier_summary(df: pd.DataFrame, columns: Optional[Sequence[str]] = None,
                    method: str = "iqr", max_columns: int = 40) -> Dict[str, Dict[str, Any]]:
    """对数值列做 IQR/MAD 异常值汇总（仅识别与计数，不修改数据）。"""
    out: Dict[str, Dict[str, Any]] = {}
    num_cols = [c for c in (columns if columns is not None else list(df.columns))
                if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                and not pd.api.types.is_bool_dtype(df[c])][:max_columns]
    for c in num_cols:
        s = pd.to_numeric(df[c], errors="coerce")
        try:
            d = detect_outliers(s, method)
            n = int(d.get("n", 0) or 0)
            n_valid = int(s.notna().sum())
            out[str(c)] = {"method": "IQR (1.5×IQR)" if method == "iqr" else str(method),
                           "n": n, "pct": round(100.0 * n / max(n_valid, 1), 2),
                           "lower": d.get("lower"), "upper": d.get("upper")}
        except Exception as e:
            out[str(c)] = {"method": method, "error": f"{type(e).__name__}: {e}"}
    return out


# ---------------------------------------------------------------------------
# 15. 人类可读报告（Markdown）
# ---------------------------------------------------------------------------

def render_report_md(result: Dict) -> str:
    """把 result.json 渲染为可读的 Markdown 报告（方法、结果、解释、限制、证据）。

    result['language'] == 'en' 时渲染英文报告，否则渲染中文报告。
    """
    r = result or {}
    if str(r.get("language") or "").lower() == "en":
        return _render_report_md_en(r)

    def _f(x, nd: int = 4) -> str:
        if x is None:
            return "—"
        if isinstance(x, bool):
            return str(x)
        try:
            if isinstance(x, (int, float)):
                ax = abs(float(x))
                if ax != 0 and (ax < 1e-4 or ax >= 1e6):
                    return f"{float(x):.{nd-1}e}"
                return f"{float(x):.{nd}g}"
        except Exception:
            pass
        return str(x)

    lines: List[str] = []
    cid = r.get("case_id", "case")
    lines.append(f"# 统计分析报告：{cid}")
    lines.append("")
    lines.append(f"- 状态：`{r.get('status', 'unknown')}`")
    if r.get("generated_at"):
        lines.append(f"- 生成时间：{r.get('generated_at')}")
    inp = r.get("input") or {}
    if inp.get("data_file") or inp.get("path"):
        lines.append(f"- 数据文件：`{inp.get('data_file') or inp.get('path')}`")
    if inp.get("source"):
        lines.append(f"- 数据源：{inp.get('source')}")
    if inp.get("table"):
        lines.append(f"- 数据表：`{inp.get('table')}`")
    lines.append("")
    lines.append("## 1. 结论摘要")
    lines.append("")
    interp = r.get("interpretation")
    lines.append(str(interp) if interp else "（见下方结构化结果）")
    lines.append("")

    lines.append("## 2. 数据质量与清洗")
    lines.append("")
    dq = r.get("data_quality") or {}
    miss = dq.get("missing") or {}
    dup = dq.get("duplicates") or {}
    lines.append(f"- 记录数：{miss.get('n_records', '—')}；缺失单元格：{miss.get('n_missing_cells', '—')}")
    if dup:
        lines.append(f"- 完全重复行：{dup.get('exact_duplicates', '—')}（额外行 {dup.get('exact_duplicate_rows_extra', '—')}）")
    sa = r.get("analysis_sample") or {}
    if sa:
        lines.append(f"- 分析样本：n_total={sa.get('n_total', '—')}，n_used={sa.get('n_used', '—')}，"
                     f"n_excluded={sa.get('n_excluded', '—')}")
    cl = r.get("change_log") or []
    if cl:
        lines.append("")
        lines.append("| step | n_before | n_after | n_removed | 说明 |")
        lines.append("|-|-|-|-|-|")
        for c in cl:
            if not isinstance(c, dict):
                continue
            note = c.get("rule") or c.get("action") or c.get("note") or ""
            lines.append(f"| {c.get('step', '')} | {c.get('n_before', '')} | {c.get('n_after', '')} | "
                         f"{c.get('n_removed', '')} | {note} |")
    lines.append("")

    desc = r.get("descriptive") or {}
    if desc:
        lines.append("## 3. 描述统计")
        lines.append("")
        lines.append("| 变量 | n | 均值 | 标准差 | 中位数 | Q1 | Q3 | 最小值 | 最大值 | 单位 |")
        lines.append("|-|-|-|-|-|-|-|-|-|-|")
        for col, d in desc.items():
            if not isinstance(d, dict):
                continue
            lines.append(f"| {col} | {d.get('n', '')} | {_f(d.get('mean'))} | {_f(d.get('std'))} | "
                         f"{_f(d.get('median'))} | {_f(d.get('q1'))} | {_f(d.get('q3'))} | "
                         f"{_f(d.get('min'))} | {_f(d.get('max'))} | {d.get('unit', '') or ''} |")
        lines.append("")

    ass = r.get("assumptions") or {}
    if ass:
        lines.append("## 4. 假设检验")
        lines.append("")
        design = ass.get("design") or {}
        if design:
            lines.append(f"- 设计：type={design.get('type')}；因变量={design.get('target') or design.get('y')}；"
                         f"分组={design.get('group')}；n_groups={design.get('n_groups')}")
        norm = ass.get("normality") or {}
        for name, v in norm.items():
            if isinstance(v, dict):
                lines.append(f"- 正态性（{name}）：{v.get('method', '')} p={_f(v.get('p_value'))} → {v.get('conclusion')}")
        vh = ass.get("variance_homogeneity") or {}
        for name, v in vh.items():
            if isinstance(v, dict):
                lines.append(f"- 方差齐性（{name}）：stat={_f(v.get('statistic'))} p={_f(v.get('p_value'))} → "
                             f"homogeneous={v.get('homogeneous')}")
        lines.append("")

    inf = r.get("inference") or {}
    if inf:
        lines.append("## 5. 推断结果")
        lines.append("")
        lines.append(f"- 检验：{inf.get('test', '—')}")
        if inf.get("statistic") is not None:
            lines.append(f"- 统计量：{_f(inf.get('statistic'))}")
        dfval = inf.get("df", inf.get("df_within"))
        if dfval is not None:
            lines.append(f"- 自由度：{_f(dfval)}")
        if inf.get("p_value") is not None:
            lines.append(f"- p 值：{_f(inf.get('p_value'))}（α={inf.get('alpha', 0.05)}）→ {inf.get('decision')}")
        if inf.get("r2") is not None:
            lines.append(f"- 拟合：R²={_f(inf.get('r2'))}，调整 R²={_f(inf.get('adj_r2'))}，"
                         f"F={_f(inf.get('f_statistic'))}，p={_f(inf.get('f_p_value'))}")
        coefs = inf.get("coefficients") or []
        if coefs:
            lines.append("")
            lines.append("| 项 | 系数 | SE | t | p | 95% CI |")
            lines.append("|-|-|-|-|-|-|")
            for c in coefs:
                lines.append(f"| {c.get('term')} | {_f(c.get('coef'))} | {_f(c.get('std_err'))} | "
                             f"{_f(c.get('t'))} | {_f(c.get('p_value'))} | "
                             f"[{_f(c.get('ci_low'))}, {_f(c.get('ci_high'))}] |")
        rt = inf.get("residual_tests") or {}
        if rt:
            lines.append("")
            sh = rt.get("shapiro") or {}
            lines.append(f"- 残差诊断：Shapiro p={_f(sh.get('p_value'))}（{sh.get('conclusion')}）；"
                         f"Durbin-Watson={_f(rt.get('durbin_watson'))}；"
                         f"Breusch-Pagan p={_f((rt.get('breusch_pagan') or {}).get('p_value'))}")
        vif = inf.get("vif") or []
        if vif:
            lines.append("- VIF：" + "，".join(f"{v.get('term')}={_f(v.get('vif'), 3)}" for v in vif))
        ph = inf.get("posthoc") or {}
        if ph.get("pairs"):
            lines.append("")
            lines.append(f"### 后验比较（{ph.get('method', '')}）")
            lines.append("")
            lines.append("| 组对 | 均值差/说明 | 校正后 p | 95% CI | 显著 |")
            lines.append("|-|-|-|-|-|")
            for pr in ph.get("pairs", [])[:20]:
                if isinstance(pr, dict):
                    pair = pr.get("pair") or f"{pr.get('group1')} vs {pr.get('group2')}"
                    lines.append(f"| {pair} | {_f(pr.get('mean_diff'))} | {_f(pr.get('p_adjusted'))} | "
                                 f"[{_f(pr.get('ci_low'))}, {_f(pr.get('ci_high'))}] | {pr.get('reject')} |")
        lines.append("")

    eff = ((r.get("effect_sizes") or {}).get("primary") or {})
    ci_wrap = r.get("confidence_intervals") or {}
    ci = ci_wrap.get("primary") if isinstance(ci_wrap.get("primary"), dict) else {}
    if eff or ci:
        lines.append("## 6. 效应量与置信区间")
        lines.append("")
        if eff:
            lines.append(f"- 主效应量：{eff.get('name')} = {_f(eff.get('value'))}"
                         f"（方向：{eff.get('direction', '—')}；级别：{eff.get('interpretation', '—')}）")
        if ci:
            lines.append(f"- 置信区间（{ci.get('target', '')}，α={ci.get('alpha', 0.05)}）："
                         f"[{_f(ci.get('low'))}, {_f(ci.get('high'))}]")
            if ci.get("meaning"):
                lines.append(f"- 解释：{ci.get('meaning')}")
        lines.append("")

    sens = r.get("sensitivity_analysis") or {}
    if sens.get("variants"):
        lines.append("## 7. 敏感性分析")
        lines.append("")
        lines.append("| 变体 | n_used | 统计量 | p | 效应量 | 结论 |")
        lines.append("|-|-|-|-|-|-|")
        for v in sens.get("variants", []):
            lines.append(f"| {v.get('name')} | {v.get('n_used', '—')} | {_f(v.get('statistic'))} | "
                         f"{_f(v.get('p_value'))} | {_f(v.get('effect_value'))} | {v.get('conclusion', '—')} |")
        lines.append("")
        lines.append(f"- 稳健性：{'结论对去重/异常值处理稳健' if sens.get('robust') else '结论对去重/异常值处理敏感（需谨慎报告）'}。"
                     f"{sens.get('note', '')}")
        lines.append("")

    chart_det = r.get("charts_detail") or []
    if chart_det:
        lines.append("## 8. 图表与选择理由")
        lines.append("")
        lines.append("| 文件 | 图型 | 用途 | 选择理由 |")
        lines.append("|-|-|-|-|")
        for c in chart_det:
            lines.append(f"| {c.get('file')} | {c.get('chart_type')} | {c.get('purpose')} | {c.get('why_this_chart')} |")
        lines.append("")

    cc = r.get("consistency_checks") or {}
    if cc.get("checks"):
        lines.append("## 9. 一致性自审")
        lines.append("")
        lines.append(f"- 总体：{cc.get('overall')}（pass={cc.get('n_pass')}，warn={cc.get('n_warn')}，fail={cc.get('n_fail')}）")
        lines.append("")
        lines.append("| 检查项 | 状态 | 说明 |")
        lines.append("|-|-|-|")
        for c in cc.get("checks", []):
            lines.append(f"| {c.get('description')} | {c.get('status')} | {c.get('detail', '')} |")
        lines.append("")

    mult = r.get("multiplicity_across_analyses") or {}
    if mult.get("tests"):
        lines.append("## 10. 跨分析多重性")
        lines.append("")
        lines.append(f"- 方法：{mult.get('method')}；共 {mult.get('n_tests')} 个检验；校正后 p 见 `result.json:multiplicity_across_analyses`。")
        lines.append("")

    ev = r.get("evidence") or []
    if ev:
        lines.append("## 11. 证据定位")
        lines.append("")
        for e in ev[:40]:
            if isinstance(e, dict):
                lines.append(f"- {e.get('claim')}（来源：`{e.get('source')}` → {e.get('location')}）")
        lines.append("")

    for title, key in [("警告", "warnings"), ("需要人工确认", "needs_human_review"),
                       ("剩余不确定性", "uncertainty")]:
        items = r.get(key) or []
        if items:
            lines.append(f"## {title}")
            lines.append("")
            for it in items:
                lines.append(f"- {it}")
            lines.append("")

    repro = r.get("reproducibility") or {}
    if repro:
        lines.append("## 可复现性")
        lines.append("")
        for k in ("seed", "python", "script_path", "cleaned_data_path", "log_path", "report_path",
                  "raw_snapshot", "data_dictionary_path", "environment_json", "summary_path"):
            if k in repro:
                lines.append(f"- {k}：{repro.get(k)}")
        if repro.get("packages"):
            lines.append("- packages：" + "，".join(f"{k}={v}" for k, v in repro.get("packages", {}).items()))
        lines.append("")
    return "\n".join(lines)


def _render_report_md_en(r: Dict) -> str:
    """英文版报告（任务语言为英文时使用）。"""
    def f(x, nd: int = 4) -> str:
        if x is None:
            return "—"
        if isinstance(x, bool):
            return str(x)
        try:
            if isinstance(x, (int, float)):
                ax = abs(float(x))
                if ax != 0 and (ax < 1e-4 or ax >= 1e6):
                    return f"{float(x):.{nd-1}e}"
                return f"{float(x):.{nd}g}"
        except Exception:
            pass
        return str(x)

    check_en = {
        "case_id_present": "case_id present", "json_finite": "strict JSON (no NaN/Infinity)",
        "test_reported": "test reported", "effect_size_reported": "effect size reported",
        "confidence_interval_reported": "confidence interval reported",
        "p_ci_consistency": "p<alpha consistent with CI excluding 0",
        "multiple_comparison_correction": "multiple-comparison correction",
        "assumptions_checked": "assumptions checked before parametric test",
        "test_design_match": "test matches design/k",
        "sample_accounting": "n_used + n_excluded = n_total",
        "cleaning_logged": "missing/duplicate/outlier handling logged",
        "change_log_accounting": "change_log totals consistent",
        "sensitivity_checked": "sensitivity analysis reported",
        "contract_fields": "output_contract fields complete",
        "effect_size_range": "effect size in valid range",
        "regression_ci_consistency": "regression coef within CI and p/CI consistent",
        "posthoc_p_consistent": "adjusted p >= raw p", "interpretation_present": "interpretation present",
    }
    lines: List[str] = []
    cid = r.get("case_id", "case")
    lines.append(f"# Statistical Analysis Report: {cid}")
    lines.append("")
    lines.append(f"- status: `{r.get('status', 'unknown')}`")
    if r.get("generated_at"):
        lines.append(f"- generated_at: {r.get('generated_at')}")
    inp = r.get("input") or {}
    if inp.get("data_file") or inp.get("path"):
        lines.append(f"- data file: `{inp.get('data_file') or inp.get('path')}`")
    if inp.get("source"):
        lines.append(f"- source: {inp.get('source')}")
    if inp.get("table"):
        lines.append(f"- table: `{inp.get('table')}`")
    if inp.get("data_sha256"):
        lines.append(f"- data sha256: `{inp.get('data_sha256')}`")
    lines.append("")
    lines.append("## 1. Executive summary")
    lines.append("")
    lines.append(str(r.get("interpretation") or "(see structured result)"))
    lines.append("")

    lines.append("## 2. Data quality and cleaning")
    lines.append("")
    dq = r.get("data_quality") or {}
    miss = dq.get("missing") or {}
    dup = dq.get("duplicates") or {}
    lines.append(f"- records: {miss.get('n_records', '—')}; missing cells: {miss.get('n_missing_cells', '—')}")
    if dup:
        lines.append(f"- exact duplicate rows: {dup.get('exact_duplicates', '—')} (extra rows {dup.get('exact_duplicate_rows_extra', '—')})")
    outl = dq.get("outliers") or {}
    if outl:
        n_out = sum(int(v.get("n", 0) or 0) for v in outl.values() if isinstance(v, dict))
        lines.append(f"- IQR-flagged outliers (flag-only): {n_out}")
    sa = r.get("analysis_sample") or {}
    if sa:
        lines.append(f"- analysis sample: n_total={sa.get('n_total', '—')}, n_used={sa.get('n_used', '—')}, "
                     f"n_excluded={sa.get('n_excluded', '—')}")
    lines.append("")

    desc = r.get("descriptive") or {}
    if desc:
        lines.append("## 3. Descriptive statistics")
        lines.append("")
        lines.append("| Variable | n | Mean | SD | Median | Q1 | Q3 | Min | Max | Unit |")
        lines.append("|-|-|-|-|-|-|-|-|-|-|")
        for col, d in desc.items():
            if not isinstance(d, dict):
                continue
            lines.append(f"| {col} | {d.get('n', '')} | {f(d.get('mean'))} | {f(d.get('std'))} | "
                         f"{f(d.get('median'))} | {f(d.get('q1'))} | {f(d.get('q3'))} | "
                         f"{f(d.get('min'))} | {f(d.get('max'))} | {d.get('unit', '') or ''} |")
        lines.append("")

    ass = r.get("assumptions") or {}
    if ass:
        lines.append("## 4. Assumption checks")
        lines.append("")
        design = ass.get("design") or {}
        if design:
            lines.append(f"- design: type={design.get('type')}; target={design.get('target') or design.get('y') or design.get('col_var')}; "
                         f"group={design.get('group') or design.get('row_var')}; n_groups={design.get('n_groups')}")
        for name, v in (ass.get("normality") or {}).items():
            if isinstance(v, dict):
                lines.append(f"- normality ({name}): {v.get('method', '')} p={f(v.get('p_value'))} -> {v.get('conclusion')}")
        vh = ass.get("variance_homogeneity") or {}
        for name, v in vh.items():
            if isinstance(v, dict):
                lines.append(f"- variance homogeneity ({name}): stat={f(v.get('statistic'))} p={f(v.get('p_value'))} -> "
                             f"homogeneous={v.get('homogeneous')}")
        if ass.get("expected_frequencies"):
            ef = ass["expected_frequencies"]
            lines.append(f"- expected frequencies: min={f(ef.get('min_expected'))}, cells<5={ef.get('expected_lt5_count')}")
        lines.append("")

    inf = r.get("inference") or {}
    if inf:
        lines.append("## 5. Inferential results")
        lines.append("")
        lines.append(f"- test: {inf.get('test', '—')}")
        if inf.get("statistic") is not None:
            lines.append(f"- statistic: {f(inf.get('statistic'))}")
        dfval = inf.get("df", inf.get("df_within", inf.get("dof")))
        if dfval is not None:
            lines.append(f"- df: {f(dfval)}")
        if inf.get("p_value") is not None:
            lines.append(f"- p-value: {f(inf.get('p_value'))} (alpha={inf.get('alpha', 0.05)}) -> {inf.get('decision')}")
        if inf.get("r2") is not None:
            lines.append(f"- fit: R2={f(inf.get('r2'))}, adj R2={f(inf.get('adj_r2'))}, "
                         f"F={f(inf.get('f_statistic'))}, p={f(inf.get('f_p_value'))}")
        coefs = inf.get("coefficients") or []
        if coefs:
            lines.append("")
            lines.append("| term | coef | SE | t | p | 95% CI | std_coef |")
            lines.append("|-|-|-|-|-|-|-|")
            for c in coefs:
                lines.append(f"| {c.get('term')} | {f(c.get('coef'))} | {f(c.get('std_err'))} | "
                             f"{f(c.get('t'))} | {f(c.get('p_value'))} | "
                             f"[{f(c.get('ci_low'))}, {f(c.get('ci_high'))}] | {f(c.get('std_coef'))} |")
        if inf.get("robust_hc3"):
            lines.append("")
            lines.append("- HC3 robust SE available in `inference.robust_hc3`.")
        rt = inf.get("residual_tests") or {}
        if rt:
            lines.append("")
            sh = rt.get("shapiro") or {}
            lines.append(f"- residual diagnostics: Shapiro p={f(sh.get('p_value'))} ({sh.get('conclusion')}); "
                         f"Durbin-Watson={f(rt.get('durbin_watson'))}; "
                         f"Breusch-Pagan p={f((rt.get('breusch_pagan') or {}).get('p_value'))}")
        if inf.get("influence"):
            infl = inf["influence"]
            lines.append(f"- influence: max Cook's D={f(infl.get('cooks_d_max'))} "
                         f"(threshold {f(infl.get('cooks_d_threshold'))}, n_high={infl.get('n_high_cooks')})")
        if inf.get("condition_number") is not None:
            lines.append(f"- condition number: {f(inf.get('condition_number'))}")
        vif = inf.get("vif") or []
        if vif:
            lines.append("- VIF: " + ", ".join(f"{v.get('term')}={f(v.get('vif'), 3)}" for v in vif))
        ph = inf.get("posthoc") or {}
        if ph.get("pairs"):
            lines.append("")
            lines.append(f"### Post-hoc comparisons ({ph.get('method', '')})")
            lines.append("")
            lines.append("| pair | mean diff/note | adjusted p | 95% CI | reject |")
            lines.append("|-|-|-|-|-|")
            for pr in ph.get("pairs", [])[:20]:
                if isinstance(pr, dict):
                    pair = pr.get("pair") or f"{pr.get('group1')} vs {pr.get('group2')}"
                    lines.append(f"| {pair} | {f(pr.get('mean_diff'))} | {f(pr.get('p_adjusted'))} | "
                                 f"[{f(pr.get('ci_low'))}, {f(pr.get('ci_high'))}] | {pr.get('reject')} |")
        lines.append("")

    eff = ((r.get("effect_sizes") or {}).get("primary") or {})
    ci_wrap = r.get("confidence_intervals") or {}
    ci = ci_wrap.get("primary") if isinstance(ci_wrap.get("primary"), dict) else {}
    if eff or ci:
        lines.append("## 6. Effect size and confidence intervals")
        lines.append("")
        if eff:
            lines.append(f"- primary effect size: {eff.get('name')} = {f(eff.get('value'))} "
                         f"(direction: {eff.get('direction', '—')}; magnitude: {eff.get('interpretation', '—')})")
        if ci:
            lines.append(f"- CI ({ci.get('target', '')}, alpha={ci.get('alpha', 0.05)}): "
                         f"[{f(ci.get('low'))}, {f(ci.get('high'))}]")
            if ci.get("meaning"):
                lines.append(f"- meaning: {ci.get('meaning')}")
        lines.append("")

    sens = r.get("sensitivity_analysis") or {}
    if sens.get("variants"):
        lines.append("## 7. Sensitivity analysis")
        lines.append("")
        lines.append("| variant | n_used | statistic | p | effect | conclusion |")
        lines.append("|-|-|-|-|-|-|")
        for v in sens.get("variants", []):
            lines.append(f"| {v.get('name')} | {v.get('n_used', '—')} | {f(v.get('statistic'))} | "
                         f"{f(v.get('p_value'))} | {f(v.get('effect_value'))} | {v.get('conclusion', '—')} |")
        lines.append("")
        lines.append(f"- robustness: {'robust to dedup/outlier handling' if sens.get('robust') else 'sensitive to dedup/outlier handling (report cautiously)'}. {sens.get('note', '')}")
        lines.append("")

    mult = r.get("multiplicity_across_analyses") or {}
    if mult.get("tests"):
        lines.append("## 8. Multiplicity across sub-analyses")
        lines.append("")
        lines.append(f"- method: {mult.get('method')}; n_tests={mult.get('n_tests')}; see `multiplicity_across_analyses`.")
        lines.append("")

    chart_det = r.get("charts_detail") or []
    if chart_det:
        lines.append("## 9. Charts and rationale")
        lines.append("")
        lines.append("| file | chart type | purpose | rationale |")
        lines.append("|-|-|-|-|")
        for c in chart_det:
            lines.append(f"| {c.get('file')} | {c.get('chart_type')} | {c.get('purpose')} | {c.get('why_this_chart')} |")
        lines.append("")

    cc = r.get("consistency_checks") or {}
    if cc.get("checks"):
        lines.append("## 10. Consistency self-audit")
        lines.append("")
        lines.append(f"- overall: {cc.get('overall')} (pass={cc.get('n_pass')}, warn={cc.get('n_warn')}, fail={cc.get('n_fail')})")
        lines.append("")
        lines.append("| check | status | detail |")
        lines.append("|-|-|-|")
        for c in cc.get("checks", []):
            cid_ = c.get("id")
            lines.append(f"| {check_en.get(cid_, c.get('description'))} | {c.get('status')} | {c.get('detail', '')} |")
        lines.append("")

    ev = r.get("evidence") or []
    if ev:
        lines.append("## 11. Evidence")
        lines.append("")
        for e in ev[:40]:
            if isinstance(e, dict):
                lines.append(f"- {e.get('claim')} (source: `{e.get('source')}` -> {e.get('location')})")
        lines.append("")

    for title, key in [("Warnings", "warnings"), ("Needs human review", "needs_human_review"),
                       ("Remaining uncertainty", "uncertainty")]:
        items = r.get(key) or []
        if items:
            lines.append(f"## {title}")
            lines.append("")
            for it in items:
                lines.append(f"- {it}")
            lines.append("")

    repro = r.get("reproducibility") or {}
    if repro:
        lines.append("## Reproducibility")
        lines.append("")
        for k in ("seed", "python", "script_path", "cleaned_data_path", "log_path", "report_path",
                  "raw_snapshot", "data_dictionary_path", "environment_json", "summary_path"):
            if k in repro:
                lines.append(f"- {k}: {repro.get(k)}")
        if repro.get("packages"):
            lines.append("- packages: " + ", ".join(f"{k}={v}" for k, v in repro.get("packages", {}).items()))
        lines.append("")
    return "\n".join(lines)
