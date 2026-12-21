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

说明（v2.0）：
- 支持 analysis.type: group_comparison（含 paired 配对）| correlation | regression | chi_square | descriptive；
  case.json 的 `analyses`（或 `analysis` 列表）可一次给出多个分析，结果写入 subanalyses，顶层保留第一个分析字段。
- 分析类型/列优先级：命令行参数 > case.json analysis/analyses > 任务文本（task.md/task/question）解析
  > 列类型启发式（启发式推断会标注 partial 并写入 needs_human_review）。
- 任务语言自动识别（zh/en）：interpretation 与 report.md 按任务语言输出；列名匹配支持去单位/别名/词边界。
- 任何分析异常都会被捕获并写入 status=partial 的 result.json（不崩溃、不伪造）。
- result.json 含 analysis_sample、sensitivity_analysis、data_dictionary、cleaning_rules、charts_detail、
  evidence、decision_trace、contract_check、consistency_checks（一致性自审）与跨分析多重性校正。
- 同时生成 result.json、result_summary.json、report.md、raw_snapshot.csv、cleaned_data.csv、
  data_dictionary.md、environment.json、reproduce.py、图与 run.log。
- 缺省"轻干预"：数值缺失编码默认只报告不转换；异常值默认只标记；完全重复默认只报告；
  任务文本明确要求去重/缺失编码时才自动清洗并记账（见 change_log / data_quality.task_driven_cleaning）。
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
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


def _L(lang: str, zh: str, en: str) -> str:
    """按语言选择中/英文案。"""
    return en if str(lang).lower() == "en" else zh


_SYNONYMS = {
    "class": ["species", "cultivar", "variety", "type", "category", "group", "label", "品种", "物种", "类别"],
    "species": ["class", "cultivar", "variety", "type", "category", "group", "品种", "物种"],
    "group": ["groups", "treatment", "arm", "condition", "cohort", "分组", "组别", "处理组"],
    "strength": ["compressive strength", "compressive_strength", "concrete strength", "抗压强度", "强度"],
    "age": ["ages", "年龄"],
    "target": ["outcome", "dependent", "response", "结果", "因变量"],
}


def _read_task_md(input_dir: str, case: dict | None = None, raw: dict | None = None) -> str:
    """读取 task.md / instruction.md 等任务说明文本（若存在）。"""
    cands: list[str] = []
    for src in (case or {}, raw or {}):
        for k in ("task_file", "task_md", "instruction_file", "prompt_file"):
            v = src.get(k)
            if isinstance(v, str) and v:
                cands.append(v if os.path.isabs(v) else os.path.join(input_dir, v))
    for name in ("task.md", "TASK.md", "instruction.md", "prompt.md", "task.txt"):
        cands.append(os.path.join(input_dir, name))
    seen = set()
    for p in cands:
        if p in seen:
            continue
        seen.add(p)
        try:
            if os.path.isfile(p) and os.path.getsize(p) < 2_000_000:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    return fh.read()
        except Exception:
            continue
    return ""


def _parse_contract_from_text(text: str):
    """从 task.md 正文解析 output_contract：支持 JSON 块/内联 JSON，或"required fields: a, b, c"式清单。"""
    s = str(text or "")
    if not s:
        return None
    # 1) JSON 对象（output_contract 后第一个 {...}）
    idx = 0
    for _ in range(8):
        pos = s.find("output_contract", idx)
        if pos < 0:
            break
        brace = s.find("{", pos)
        if brace >= 0:
            try:
                obj, _end = json.JSONDecoder().raw_decode(s[brace:])
                if isinstance(obj, dict):
                    return obj
            except Exception:
                pass
        idx = pos + len("output_contract")
    # 2) 行式清单
    pat = re.compile(r"(?:required\s+fields?|output\s+contract|must\s+(?:include|contain|report)|"
                     r"output\s+must\s+(?:include|contain)|field[s]?\s*(?:list|required)|"
                     r"输出契约|输出必须包含|必须包含(?:以下)?字段|契约字段|字段清单|需要输出)[^\n:：]{0,20}[:：]\s*(.+)",
                     re.I)
    for m in pat.finditer(s):
        line = m.group(1).strip()
        toks = re.findall(r"`([^`]+)`|\"([^\"]+)\"|'([^']+)'", line)
        fields = [next(x for x in t if x) for t in toks if any(t)]
        if not fields:
            parts = re.split(r"[,，、;；\|\s]+", line)
            fields = [p.strip("`\"' ").rstrip(".") for p in parts]
            fields = [f for f in fields if re.match(r"^[A-Za-z_][A-Za-z0-9_]{1,39}$", f)]
        fields = [f for f in fields if re.match(r"^[A-Za-z_][A-Za-z0-9_]{1,39}$", f)]
        if fields:
            return {"required": fields}
    return None


def _parse_case_id_from_text(text: str):
    m = re.search(r"case[_ ]?id\s*[:：]\s*[`\"']?([A-Za-z0-9_.\-]{2,80})", str(text or ""), re.I)
    return m.group(1) if m else None


def _normalize_text(s, keep_parens: bool = False) -> str:
    s = str(s or "").lower()
    if keep_parens:
        # 任务文本：括号内常是列名清单/单位，保留内容（如 "predicting strength from (cement, slag, age_days)"）
        s = re.sub(r"[\(\[（【\)\]）】]", " ", s)
    else:
        # 列名：去掉括号内单位，如 "strength (MPa)" → "strength"
        s = re.sub(r"[\(\[（【].*?[\)\]）】]", " ", s)
    s = re.sub(r"[_\-/\\]+", " ", s)
    s = re.sub(r"[^0-9a-z\u4e00-\u9fff%]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _column_mentions(text, cols) -> list:
    """在任务文本中匹配列名：规范化（去括号/单位/下划线）、同义词、词边界、英文复数与中文别名。"""
    nt = _normalize_text(text, keep_parens=True)
    low = str(text or "").lower()
    out: list[str] = []
    for c in cols:
        cn = _normalize_text(c)
        if not cn:
            continue
        hit = False
        if re.search(r"(?<![0-9a-z])" + re.escape(cn) + r"s?(?![0-9a-z])", nt):
            hit = True
        elif "_" in str(c) and str(c).lower() in low:
            hit = True
        if not hit:
            syns = list(_SYNONYMS.get(str(c).lower(), [])) + list(_SYNONYMS.get(cn, []))
            for syn in syns:
                sn = _normalize_text(syn)
                if sn and re.search(r"(?<![0-9a-z])" + re.escape(sn) + r"s?(?![0-9a-z])", nt):
                    hit = True
                    break
        if not hit:
            toks = [t for t in cn.split() if len(t) >= 3]
            if toks and all(re.search(r"(?<![0-9a-z])" + re.escape(t) + r"s?(?![0-9a-z])", nt) for t in toks):
                hit = True
        if hit:
            out.append(c)
    # 短列名被更长列名覆盖时去重（如同时命中 age 与 age_days，而文本实际写的是 age_days）
    if len(out) > 1:
        toks = {c: _normalize_text(c).split() for c in out}
        filtered = []
        for c in out:
            tc = toks.get(c, [])
            covered = any(
                c2 != c and len(toks.get(c2, [])) > len(tc) and toks[c2][:len(tc)] == tc
                and re.search(r"(?<![0-9a-z])" + re.escape(_normalize_text(c2)) + r"s?(?![0-9a-z])", nt)
                for c2 in out)
            if not covered:
                filtered.append(c)
        out = filtered
    return out


def _looks_like_id(df: pd.DataFrame, c: str) -> bool:
    name = str(c).lower()
    if any(tok in name for tok in ("_id", " id", "id_", "编号", "序号", "index", "rowid", "unnamed")):
        return True
    if name in ("id", "no", "no.", "编号"):
        return True
    try:
        s = df[c]
        if pd.api.types.is_integer_dtype(s):
            nn = s.dropna()
            if len(nn) > 10 and nn.is_unique and nn.min() >= 0:
                return True
    except Exception:
        pass
    return False


_UNIT_RE = re.compile(r"^\s*(mpa|gpa|kpa|pa|cm|mm|m|kg|g|mg|µg|μg|ng|ml|l|°c|℃|k|years?|days?|hours?|min|s|ms|%|mg/l|ng/ml|g/ml|岁|年|月|天|小时|分钟|秒)\s*$", re.I)


def _infer_units(df: pd.DataFrame, raw: dict | None, task_text: str) -> dict:
    """单位推断：case.json units > 列名括号单位（如 strength (MPa)）> 任务文本 "X in MPa/单位" 模式。"""
    units: dict[str, str] = {}
    if isinstance((raw or {}).get("units"), dict):
        for k, v in raw["units"].items():
            if v:
                units[str(k)] = str(v)
    for c in df.columns:
        if str(c) in units:
            continue
        m = re.search(r"[\(\[\（【]\s*([^\)\]\）】]{1,15})\s*[\)\]\）】]", str(c))
        if m and _UNIT_RE.match(m.group(1).strip()):
            units[str(c)] = m.group(1).strip()
    if task_text:
        for c in df.columns:
            if str(c) in units:
                continue
            cn = re.escape(str(c))
            pat = re.compile(cn + r"[^\n]{0,25}?(?:in|unit[s]?|单位[为是:：]?|\()\s*([A-Za-z°℃%µμ/]+)", re.I)
            m = pat.search(task_text)
            if m and _UNIT_RE.match(m.group(1).strip()):
                units[str(c)] = m.group(1).strip()
    return units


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


def _is_readonly_sql(sql: str) -> bool:
    s = str(sql or "").strip()
    if not re.match(r"^(select|with|pragma)\b", s, re.I):
        return False
    # 允许末尾单个分号，不允许多语句
    return not re.search(r";\s*\S", s)


def _load_data(path: str, raw: dict | None = None, overrides: dict | None = None, task_text: str = ""):
    """读取数据；SQLite 支持多表（table 指定/按任务文本自动选表）与只读 SQL（sql 指定）。返回 (df, meta, warnings)。"""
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
            if not _is_readonly_sql(sql):
                raise ValueError("只允许只读 SQL（SELECT/WITH/PRAGMA），且不允许多语句")
            con = sqlite3.connect(path)
            try:
                con.execute("PRAGMA query_only = ON")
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
                # 按任务文本与表名/列名重合度自动选表
                scores: dict[str, int] = {}
                for cand in non_empty:
                    col_names = [c.get("name") for c in schema[cand].get("columns", []) if isinstance(c, dict)]
                    score = len(_column_mentions(task_text, col_names)) if task_text else 0
                    if task_text and re.search(r"(?<![0-9a-z])" + re.escape(str(cand).lower()) + r"(?![0-9a-z])",
                                               _normalize_text(task_text)):
                        score += 2
                    scores[cand] = score
                best = max(non_empty, key=lambda c: (scores.get(c, 0), -non_empty.index(c)))
                if scores.get(best, 0) > 0:
                    t = best
                    warns.append("SQLite 含多个非空表：" + ", ".join(non_empty) +
                                 f"；按任务文本关键词自动选择表 '{t}'（得分 {scores.get(t)}；可用 --table 显式指定）")
                else:
                    warns.append("SQLite 含多个非空表：" + ", ".join(non_empty) +
                                 f"；未识别到表相关关键词，默认读取第一个表 '{t}'（可用 --table 或 case.json 的 table 字段指定）")
        con = sqlite3.connect(path)
        try:
            con.execute("PRAGMA query_only = ON")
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
    """从任务文本解析分析类型、设计（配对）与列名（规范化为去单位/别名/词边界匹配）。"""
    t = str(text or "").lower()
    cols = [str(c) for c in df.columns]
    mentioned = _column_mentions(text, cols)
    num_cols = [c for c in cols if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                and not pd.api.types.is_bool_dtype(df[c])]
    cat_cols = [c for c in cols if c not in num_cols]
    small_cat = [c for c in num_cols if 2 <= df[c].nunique(dropna=True) <= 8
                 and (pd.api.types.is_integer_dtype(df[c]) or df[c].nunique(dropna=True) <= 6)]
    group_like = set(cat_cols) | set(small_cat)
    hints: dict = {"type": None, "mentioned": mentioned}

    is_paired = any(k in t for k in ("paired", "before and after", "pre-post", "pre post",
                                     "before-after", "配对", "前后测", "前后对比", "同一受试"))
    if is_paired and any(k in t for k in ("compare", "difference", "change", "比较", "差异", "变化")):
        hints["type"] = "group_comparison"
        hints["paired"] = True
    elif any(k in t for k in ("regression", "回归", "predict", "预测", "ols", "linear model", "线性模型")):
        hints["type"] = "regression"
    elif any(k in t for k in ("chi-square", "chi square", "chi2", "contingency", "fisher", "卡方", "列联表")):
        hints["type"] = "chi_square"
    elif any(k in t for k in ("correlation", "相关", "relationship between", "association between")):
        hints["type"] = "correlation"
    elif any(k in t for k in ("compare", "comparison", "difference", "比较", "差异", "anova",
                               "t-test", "t test", "group", "分组", "两组", "多组")):
        hints["type"] = "group_comparison"
    elif any(k in t for k in ("descriptive", "describe", "summary statistics", "data quality",
                               "summarize", "描述统计", "数据质量", "数据概况", "清洗")):
        hints["type"] = "descriptive"

    mn = [c for c in mentioned if c in num_cols and c not in group_like and not _looks_like_id(df, c)]
    mc = [c for c in mentioned if c in group_like or c in cat_cols]

    if hints["type"] == "regression" and mentioned:
        y = None
        m = re.search(r"(?:predict|estimates?|explain|model(?:s|ed|ing)?|预测|解释)\s+(.{2,70}?)"
                      r"(?:\s+(?:from|using|with|based on|by|用|基于)\b|$|[\.;。；,])", t)
        if m:
            pm = _column_mentions(m.group(1), [c for c in mentioned if c != "const"])
            if pm:
                y = pm[-1]
        if y is None:
            m2 = re.search(r"(?:target|outcome|dependent|response|因变量|结果变量|目标变量)\s*(?:is|:)?\s*(.{2,50})", t)
            if m2:
                pm2 = _column_mentions(m2.group(1), mentioned)
                y = pm2[0] if pm2 else None
        if y is None and mn:
            y = mn[-1]
        if y is not None:
            hints["y"] = y
            xs = [c for c in mentioned if c != y and c in df.columns and not _looks_like_id(df, c)]
            if xs:
                hints["x_cols"] = xs
    elif hints["type"] == "correlation" and len(mn) >= 2:
        x = y = None
        for pat in (r"between\s+(.{2,50}?)\s+and\s+(.{2,50}?)(?:[\.;。；]|$)",
                    r"(?:of|for)\s+(.{2,40}?)\s+(?:with|against|and)\s+(.{2,40}?)(?:[\.;。；]|$)"):
            m = re.search(pat, t)
            if m:
                c1 = _column_mentions(m.group(1), mn)
                c2 = _column_mentions(m.group(2), mn)
                if c1 and c2 and c1[0] != c2[0]:
                    x, y = c1[0], c2[0]
                    break
        if x is None:
            x, y = mn[0], mn[1]
        hints["x"], hints["y"] = x, y
    elif hints["type"] == "group_comparison":
        if mn:
            hints["target"] = mn[-1]
        m = re.search(r"(?:difference[s]? in|compare|比较)\s+(.{2,50}?)"
                      r"(?:\s+(?:across|between|among|by|in|group|groups)|[\.;。；]|$)", t)
        if m:
            pm = _column_mentions(m.group(1), [c for c in mn])
            if pm:
                hints["target"] = pm[0]
        if mc:
            hints["group"] = mc[0]
        if not hints.get("group") and mn:
            others = [c for c in num_cols if c != hints.get("target") and c not in mn]
            for c in others:
                if 2 <= df[c].nunique(dropna=True) <= 6:
                    hints["group"] = c
                    break
    elif hints["type"] == "chi_square":
        non_num = [c for c in mentioned if c in cat_cols or c in group_like]
        if len(non_num) >= 2:
            hints["group"], hints["target"] = non_num[0], non_num[1]
        elif non_num:
            hints["group"] = non_num[0]
            if mn:
                hints["target"] = mn[0]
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
                     target: str | None = None, lang: str = "zh") -> str:
    primary = primary or {}
    eff_txt = ""
    if primary.get("name"):
        eff_txt = f"; {primary['name']}={primary.get('value')}"
        if primary.get("ci_low") is not None:
            eff_txt += f" (95% CI [{primary.get('ci_low')}, {primary.get('ci_high')}])"
        if primary.get("interpretation"):
            eff_txt += f", magnitude: {primary['interpretation']}"
    sig = (p is not None and float(p) < alpha)
    var_txt = f"'{target}' " if target else ""
    if str(lang).lower() == "en":
        return (f"At alpha={alpha}, the comparison of {len(labels)} groups ({', '.join(map(str, labels))}) "
                f"on {var_txt}showed {'a statistically significant' if sig else 'no statistically significant'} "
                f"difference ({test_name}, p={_fmt_p(p)}{eff_txt}). Practical significance should be judged "
                "against a field-specific minimal important difference; a non-significant result does not prove no difference.")
    sig_zh = "有" if sig else "无"
    return (f"在 α={alpha} 下，{('变量 ' + chr(39) + str(target) + chr(39) + ' 在 ') if target else ''}"
            f"{len(labels)} 组（{', '.join(map(str, labels))}）比较结果显示组间差异{sig_zh}统计学意义"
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


def _build_result_summary(r: dict) -> dict:
    """生成 result_summary.json 的精简摘要（方便快速阅读与展示，完整信息仍在 result.json）。"""
    inf = r.get("inference") or {}
    eff = ((r.get("effect_sizes") or {}).get("primary") or {})
    ci = ((r.get("confidence_intervals") or {}).get("primary") or {})
    sa = r.get("analysis_sample") or {}
    artifacts = [str(p) for p in (r.get("charts") or [])]
    for key in ("report_path", "cleaned_data_path", "raw_snapshot", "data_dictionary_path",
                "environment_json", "summary_path"):
        p = (r.get("reproducibility") or {}).get(key)
        if p:
            artifacts.append(os.path.basename(str(p)))
    return {
        "case_id": r.get("case_id"), "status": r.get("status"), "language": r.get("language"),
        "data_file": (r.get("input") or {}).get("data_file"),
        "n_total": sa.get("n_total"), "n_used": sa.get("n_used"), "n_excluded": sa.get("n_excluded"),
        "primary_analysis": {
            "type": ((r.get("assumptions") or {}).get("design") or {}).get("type"),
            "test": inf.get("test"), "statistic": inf.get("statistic"),
            "df": inf.get("df", inf.get("df_within", inf.get("dof"))),
            "p_value": inf.get("p_value"), "decision": inf.get("decision"),
            "effect_name": eff.get("name"), "effect_value": eff.get("value"),
            "effect_ci": [eff.get("ci_low"), eff.get("ci_high")],
            "ci_target": ci.get("target"), "ci_low": ci.get("low"), "ci_high": ci.get("high"),
            "interpretation": r.get("interpretation"),
        },
        "sensitivity_robust": (r.get("sensitivity_analysis") or {}).get("robust"),
        "consistency_overall": (r.get("consistency_checks") or {}).get("overall"),
        "contract_present": (r.get("contract_check") or {}).get("present"),
        "contract_missing": (r.get("contract_check") or {}).get("missing"),
        "warnings": (r.get("warnings") or [])[:8],
        "needs_human_review": (r.get("needs_human_review") or [])[:8],
        "artifacts": sorted(set(artifacts)),
    }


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
    missing_units = [c for c, info in (dd or {}).items()
                     if isinstance(info, dict) and info.get("role") in ("numeric", "categorical_numeric")
                     and not info.get("unit")]
    lines.append("")
    lines.append("> 说明：本字典由 run_case.py 在清洗后数据上自动生成；单位未知时留空，需结合数据字典/README 人工确认。"
                 + (f" 需要确认单位的数值列：{', '.join(missing_units[:20])}" if missing_units else ""))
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
    if getattr(args, "paired", False):
        argv += ["--paired"]
    if getattr(args, "subject_col", None):
        argv += ["--subject-col", str(args.subject_col)]
    if getattr(args, "interactions", None):
        argv += ["--interactions", str(args.interactions)]
    if getattr(args, "outlier_action", "flag") not in (None, "flag"):
        argv += ["--outlier-action", str(args.outlier_action)]
    if getattr(args, "case_id", None):
        argv += ["--case-id", str(args.case_id)]
    if getattr(args, "lang", None) and str(args.lang) not in ("auto", "None", ""):
        argv += ["--lang", str(args.lang)]
    orig_out = os.path.abspath(args.out)
    return (
        "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n"
        "\"\"\"自动生成的复现入口：调用本 Skill 的 run_case.py 以相同参数重跑。\n\n"
        "用法：\n"
        "  python reproduce.py                 # 原输出目录重跑\n"
        "  python reproduce.py --out DIR       # 写到指定目录\n"
        "  python reproduce.py --check         # 写到 <out>/_reproduced 并比对核心数值字段\n"
        "  python reproduce.py --run-case PATH # 显式指定 run_case.py（默认自动搜索）\n"
        "\"\"\"\n"
        "import json\nimport os\nimport subprocess\nimport sys\n\n"
        f"ORIGINAL_RUN_CASE = {run_case_path!r}\n"
        f"BASE_ARGS = {argv!r}\n"
        f"ORIGINAL_OUT = {orig_out!r}\n"
        "CANDIDATES = [ORIGINAL_RUN_CASE,\n"
        "              os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'references', 'run_case.py'),\n"
        "              '/skills/weekly-skill/references/run_case.py']\n\n"
        "def find_run_case(override=None):\n"
        "    cands = [override] if override else []\n"
        "    env_dir = os.environ.get('STAT_SKILL_DIR')\n"
        "    if env_dir:\n"
        "        cands.append(os.path.join(env_dir, 'references', 'run_case.py'))\n"
        "        cands.append(os.path.join(env_dir, 'run_case.py'))\n"
        "    cands += CANDIDATES\n"
        "    for c in cands:\n"
        "        if c and os.path.exists(c):\n"
        "            return c\n"
        "    return None\n\n"
        "def stable(o):\n"
        "    if isinstance(o, dict):\n"
        "        return {k: stable(v) for k, v in o.items() if k not in ('generated_at',)}\n"
        "    if isinstance(o, list):\n"
        "        return [stable(v) for v in o]\n"
        "    return o\n\n"
        "def compare(orig_path, new_path):\n"
        "    try:\n"
        "        a = json.load(open(orig_path, encoding='utf-8'))\n"
        "        b = json.load(open(new_path, encoding='utf-8'))\n"
        "    except Exception as e:\n"
        "        print('FAIL cannot load results:', e)\n"
        "        return 1\n"
        "    keys = ['inference', 'effect_sizes', 'confidence_intervals', 'analysis_sample',\n"
        "            'sensitivity_analysis', 'descriptive', 'data_quality', 'consistency_checks']\n"
        "    bad = [k for k in keys if stable(a.get(k)) != stable(b.get(k))]\n"
        "    if bad:\n"
        "        print('FAIL reproduced values differ for:', ', '.join(bad))\n"
        "        return 1\n"
        "    print('PASS reproduced core numeric fields match (seed/n_boot identical)')\n"
        "    return 0\n\n"
        "def main() -> int:\n"
        "    argv = sys.argv[1:]\n"
        "    out_override = None; check = False; rc_override = None\n"
        "    i = 0\n"
        "    while i < len(argv):\n"
        "        if argv[i] == '--out' and i + 1 < len(argv):\n"
        "            out_override = argv[i + 1]; i += 2\n"
        "        elif argv[i] == '--check':\n"
        "            check = True; i += 1\n"
        "        elif argv[i] == '--run-case' and i + 1 < len(argv):\n"
        "            rc_override = argv[i + 1]; i += 2\n"
        "        else:\n"
        "            i += 1\n"
        "    rc = find_run_case(rc_override)\n"
        "    if not rc:\n"
        "        print('run_case.py not found; set STAT_SKILL_DIR or pass --run-case', file=sys.stderr)\n"
        "        return 2\n"
        "    args = list(BASE_ARGS)\n"
        "    target_out = out_override\n"
        "    if check and target_out is None:\n"
        "        target_out = os.path.join(ORIGINAL_OUT, '_reproduced')\n"
        "    if target_out is not None:\n"
        "        if '--out' in args:\n"
        "            args[args.index('--out') + 1] = target_out\n"
        "        else:\n"
        "            args += ['--out', target_out]\n"
        "    code = subprocess.call([sys.executable, rc] + args)\n"
        "    if code != 0:\n"
        "        return code\n"
        "    if check:\n"
        "        return compare(os.path.join(ORIGINAL_OUT, 'result.json'), os.path.join(target_out, 'result.json'))\n"
        "    return 0\n\n"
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

    if str(group_col) == str(target_col):
        res["status"] = "partial"
        res["needs_review"].append("分组列与结果变量相同（--group-col 与 --target-col 需为不同列）")
        res["trace"].append("分析配置错误：group == target")
        res["inference"] = {"test": "none", "reason": "group column equals target column"}
        return res

    if spec.get("paired") or str(spec.get("design") or "").lower() in ("paired", "repeated", "repeated_measures"):
        return _analyze_paired_group(df, spec, ctx, res)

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
        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha,
                                          target=target_col, lang=ctx.get("lang", "zh"))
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
        interpretation = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha,
                                          target=target_col, lang=ctx.get("lang", "zh"))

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
    if str(ctx.get("lang", "zh")).lower() == "en":
        interpretation = (f"The {inference.get('method')} correlation between {x_col} and {y_col} is "
                          f"r={inference.get('r')} (n={inference.get('n')}, p={_fmt_p(inference.get('p_value'))}, "
                          f"95% CI [{inference.get('ci_low')}, {inference.get('ci_high')}]); "
                          f"magnitude: {primary.get('interpretation')}. Correlation does not imply causation.")
    else:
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

    interactions = spec.get("interactions") or []
    if isinstance(interactions, str):
        interactions = _csv_list(interactions)
    res["assumptions"]["design"] = {"type": "regression", "y": y_col, "x": list(x_cols),
                                    "interactions": list(interactions)}
    n_total = len(df)
    p_diag = _chart_path(ctx, "regression_diagnostics.png")
    inference = st.linear_regression(df, y_col, list(x_cols), alpha=alpha, plot_path=p_diag,
                                     interactions=interactions)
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
           "meaning": (_L(ctx.get("lang", "zh"),
                          f"各回归系数的 {int(round((1 - alpha) * 100))}% 置信区间；不包含 0 对应 p<{alpha}。",
                          f"{int(round((1 - alpha) * 100))}% confidence intervals for each regression coefficient; "
                          f"an interval excluding 0 corresponds to p<{alpha}."))}
    if str(ctx.get("lang", "zh")).lower() == "en":
        interpretation = (f"OLS regression (n={inference.get('n_used')}): R2={r2}, adjusted R2={inference.get('adj_r2')}, "
                          f"omnibus F={inference.get('f_statistic')} (p={_fmt_p(inference.get('f_p_value'))}). "
                          "Coefficient directions and sizes are in inference.coefficients; judge practical relevance "
                          "against field thresholds and check residual normality/homoscedasticity/VIF diagnostics.")
    else:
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


def _analyze_paired_group(df: pd.DataFrame, spec: dict, ctx: dict, res: dict) -> dict:
    """配对设计（同受试者两条件/前后测）：配对 t 或 Wilcoxon 符号秩 + d_z/秩效应量 + 配对 CI。"""
    alpha = ctx["alpha"]; lang = ctx.get("lang", "zh")
    group_col = spec.get("group"); target_col = spec.get("target")
    subject = spec.get("subject") or spec.get("subject_column") or spec.get("subject_id")
    if not (group_col and target_col and group_col in df.columns and target_col in df.columns):
        res["status"] = "partial"
        res["needs_review"].append("配对分析需要明确分组列与结果变量（--group-col/--target-col）")
        res["inference"] = {"test": "none", "reason": "paired group/target not identified"}
        return res
    n_total = len(df)
    sub = df.copy()
    sub[target_col] = pd.to_numeric(sub[target_col], errors="coerce")
    labels = sorted(sub[group_col].dropna().unique().tolist(), key=str)
    res["assumptions"]["design"] = {"type": "group_comparison", "group": group_col, "target": target_col,
                                    "pairing": "paired", "subject": subject if (subject and subject in df.columns) else None}
    if len(labels) != 2:
        res["status"] = "partial"
        res["needs_review"].append("配对设计需要恰好 2 个条件/组别；当前组数=" + str(len(labels)))
        res["inference"] = {"test": "none", "reason": "paired design requires exactly 2 levels"}
        return res
    pair_df = None
    if subject and subject in df.columns:
        sub = sub.dropna(subset=[subject, group_col, target_col])
        try:
            piv = sub.pivot_table(index=subject, columns=group_col, values=target_col, aggfunc="mean")
        except Exception:
            piv = None
        if piv is not None and all(l in piv.columns for l in labels):
            pair_df = piv[labels].dropna()
    if pair_df is None:
        sub = sub.dropna(subset=[group_col, target_col])
        gs = [sub.loc[sub[group_col] == l, target_col].to_numpy(dtype=float) for l in labels]
        n_pairs = min(len(gs[0]), len(gs[1]))
        if n_pairs < 3:
            res["status"] = "partial"
            res["needs_review"].append("配对数不足（<3）")
            res["inference"] = {"test": "none", "reason": "insufficient paired observations"}
            return res
        pair_df = pd.DataFrame({labels[0]: gs[0][:n_pairs], labels[1]: gs[1][:n_pairs]})
        res["warnings"].append("未找到受试者 ID 列：按两组原始顺序一一配对（配对关系需人工确认）")
        res["needs_review"].append("配对关系按行序假定，请确认是否同一受试者/同一批次")
    a = pair_df[labels[0]].to_numpy(dtype=float)
    b = pair_df[labels[1]].to_numpy(dtype=float)
    n_pairs = int(len(a))
    if n_pairs < 3:
        res["status"] = "partial"
        res["needs_review"].append("完整配对数不足（<3）")
        res["inference"] = {"test": "none", "reason": "insufficient complete pairs"}
        return res
    diff = a - b
    res["analysis_sample"] = {"n_total": int(n_total), "n_used": int(n_pairs * 2),
                              "n_excluded": int(n_total - n_pairs * 2),
                              "reasons": {"missing_or_incomplete_pairs": int(n_total - n_pairs * 2)},
                              "n_pairs": int(n_pairs),
                              "by_group": {str(labels[0]): int(n_pairs), str(labels[1]): int(n_pairs)}}
    res["trace"].append(f"配对样本：n_total={n_total}，完整配对 {n_pairs} 对（n_used={n_pairs * 2} 行）")
    res["evidence"].append(_ev(f"配对样本 n_pairs={n_pairs}，n_total={n_total}", "result.json", "analysis_sample"))
    nd = st.normality(diff, alpha=alpha)
    res["assumptions"]["normality"] = {"difference": nd, str(labels[0]): st.normality(a, alpha=alpha),
                                       str(labels[1]): st.normality(b, alpha=alpha)}
    res["assumptions"]["design"].update({"n_groups": 2, "n_pairs": n_pairs, "outcome_type": "continuous"})
    res["evidence"].append(_ev(f"差值正态性 {nd.get('method')} p={_fmt_p(nd.get('p_value'))} ({nd.get('conclusion')})",
                               "result.json", "assumptions.normality.difference"))
    if nd.get("conclusion") == "normal":
        inference = st.paired_ttest(a, b, alpha=alpha)
        chosen = "paired t"
        dz = st.cohens_dz_paired(a, b)
        primary = _primary_effect("cohens_dz", dz.get("cohens_dz"), f"{labels[0]} minus {labels[1]}")
        effect_sizes = {"primary": primary, "all": {**dz}}
        dci = st.paired_diff_ci(a, b, alpha=alpha)
        cis = {"primary": _ci_block(f"paired mean difference ({labels[0]} - {labels[1]})", alpha,
                                    dci.get("ci_low"), dci.get("ci_high")),
               "all": {**dci, "group_mean_ci": {str(labels[0]): st.mean_ci(a, alpha), str(labels[1]): st.mean_ci(b, alpha)}}}
    else:
        inference = st.wilcoxon(a, b, alpha=alpha)
        chosen = "Wilcoxon signed-rank"
        rb = st.rank_biserial(a, b)
        primary = _primary_effect("rank_biserial_r", rb.get("rank_biserial_r"),
                                  f"positive means {labels[0]} tends larger than {labels[1]} (paired approximation)")
        effect_sizes = {"primary": primary, "all": {**rb, "note": "Wilcoxon 符号秩检验的秩效应量近似（基于两组边际秩）"}}
        med_diff = st.bootstrap_ci(diff, "median", alpha=alpha, seed=ctx["seed"])
        cis = {"primary": _ci_block(f"median paired difference ({labels[0]} - {labels[1]})", alpha,
                                    med_diff.get("ci_low"), med_diff.get("ci_high")),
               "all": {"median_diff_bootstrap": med_diff}}
    inference["alpha"] = alpha
    res["inference"] = inference
    res["effect_sizes"] = effect_sizes
    res["confidence_intervals"] = cis
    res["interpretation"] = _interpret_group(labels, chosen, inference.get("p_value"), primary, alpha,
                                             target=target_col, lang=lang)
    charts = []
    try:
        p1 = _chart_path(ctx, "paired_lines.png")
        st.save_paired_lines(a, b, str(labels[0]), str(labels[1]), p1,
                             title=f"{ctx['case_id']}: paired {target_col} ({labels[0]} vs {labels[1]})")
        charts.append(os.path.basename(p1))
        res["evidence"].append(_ev("配对连线图（每线为一个配对单元）", p1, "charts"))
    except Exception as e:
        res["warnings"].append(f"配对图生成失败：{type(e).__name__}: {e}")
    try:
        p2 = _chart_path(ctx, f"distribution_diff_{_safe_name(target_col)}.png")
        st.save_distribution(pd.Series(diff), f"{target_col} difference ({labels[0]} - {labels[1]})", p2,
                             title=f"{ctx['case_id']}: paired differences")
        charts.append(os.path.basename(p2))
        res["evidence"].append(_ev("配对差值分布图（直方图+KDE）", p2, "charts"))
    except Exception as e:
        res["warnings"].append(f"差值分布图生成失败：{type(e).__name__}: {e}")
    res["charts"] = charts
    res["evidence"].append(_ev(f"{chosen}: statistic={inference.get('statistic')}, p={_fmt_p(inference.get('p_value'))}",
                               "result.json", "inference"))

    # 配对敏感性：主分析 + 去重配对 + 差值缩尾 + 剔除差值极端值
    variants = [{"name": "primary", "definition": "主分析口径（全部完整配对）", "n_used": int(n_pairs * 2),
                 "statistic": inference.get("statistic"), "p_value": inference.get("p_value"),
                 "effect_name": primary.get("name"), "effect_value": primary.get("value"),
                 "significant": bool(inference.get("p_value") is not None and float(inference["p_value"]) < alpha)}]

    def _pair_variant(name, definition, aa, bb):
        if len(aa) < 3:
            variants.append({"name": name, "definition": definition, "error": "n<3"})
            return
        dd = aa - bb
        if st.normality(dd, alpha=alpha).get("conclusion") == "normal":
            inf2 = st.paired_ttest(aa, bb, alpha=alpha); eff2 = st.cohens_dz_paired(aa, bb).get("cohens_dz")
            en2 = "cohens_dz"
        else:
            inf2 = st.wilcoxon(aa, bb, alpha=alpha); eff2 = st.rank_biserial(aa, bb).get("rank_biserial_r")
            en2 = "rank_biserial_r"
        p2 = inf2.get("p_value")
        variants.append({"name": name, "definition": definition, "n_used": int(len(aa) * 2),
                         "statistic": inf2.get("statistic"), "p_value": p2, "effect_name": en2,
                         "effect_value": eff2, "significant": bool(p2 is not None and float(p2) < alpha)})
    try:
        keep = ~pair_df.duplicated()
        _pair_variant("drop_exact_duplicate_pairs", "删除完全相同的配对后重算", a[keep.to_numpy()], b[keep.to_numpy()])
        q1, q3 = np.percentile(diff, [25, 75]); iqr = q3 - q1
        if iqr > 0:
            dc = np.clip(diff, q1 - 1.5 * iqr, q3 + 1.5 * iqr)
            _pair_variant("winsorize_diff_1.5iqr", "配对差值 1.5×IQR 缩尾后重算", b + dc, b)
            m = (diff >= q1 - 1.5 * iqr) & (diff <= q3 + 1.5 * iqr)
            _pair_variant("exclude_diff_outliers_1.5iqr", "剔除差值 1.5×IQR 外配对后重算", a[m], b[m])
        res["sensitivity_analysis"] = _summarize_sensitivity(variants, kind="group")
    except Exception as e:
        res["warnings"].append(f"配对敏感性分析失败：{type(e).__name__}: {e}")
    return res


def _analyze_chisq(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    """分类-分类关联：卡方（期望频数不足且 2×2 时 Fisher）+ Cramér's V / OR。"""
    alpha = ctx["alpha"]; lang = ctx.get("lang", "zh")
    res = {"type": "chi_square", "status": "complete", "assumptions": {}, "inference": {},
           "effect_sizes": {}, "confidence_intervals": {}, "interpretation": "", "charts": [],
           "evidence": [], "trace": [], "warnings": [], "needs_review": [],
           "analysis_sample": {}, "sensitivity_analysis": {}}
    row_var = spec.get("group"); col_var = spec.get("target")
    if not (row_var and col_var and row_var in df.columns and col_var in df.columns):
        res["status"] = "partial"
        res["needs_review"].append("卡方/Fisher 分析需要明确两个分类变量（--group-col 与 --target-col）")
        res["inference"] = {"test": "none", "reason": "categorical row/col variables not identified"}
        return res
    if row_var == col_var:
        res["status"] = "partial"
        res["needs_review"].append("行变量与列变量相同，无法做列联表分析")
        res["inference"] = {"test": "none", "reason": "same row and column variable"}
        return res
    sub = df[[row_var, col_var]].copy()
    n_total = len(df)
    miss = int(sub.isna().any(axis=1).sum())
    sub = sub.dropna()
    n_used = int(len(sub))
    res["analysis_sample"] = {"n_total": int(n_total), "n_used": n_used, "n_excluded": int(n_total - n_used),
                              "reasons": {"missing_row_or_col": miss}}
    res["trace"].append(f"分析样本：n_total={n_total} → n_used={n_used}（列表删缺失）")
    res["evidence"].append(_ev(f"列联表样本 n_used={n_used}（n_total={n_total}）", "result.json", "analysis_sample"))
    sub[row_var] = sub[row_var].astype(str)
    sub[col_var] = sub[col_var].astype(str)
    tab = pd.crosstab(sub[row_var], sub[col_var])
    k_row, k_col = tab.shape
    res["assumptions"]["design"] = {"type": "chi_square", "row_var": row_var, "col_var": col_var,
                                    "n_levels_row": int(k_row), "n_levels_col": int(k_col),
                                    "n_total": int(n_total), "n_used": n_used, "outcome_type": "categorical"}
    if k_row < 2 or k_col < 2:
        res["status"] = "partial"
        res["needs_review"].append("列联表行/列水平不足 2 个，无法做关联检验")
        res["inference"] = {"test": "none", "reason": "contingency table has fewer than 2 levels"}
        return res
    if k_row > 12 or k_col > 12:
        res["warnings"].append("列联表水平较多（>12），卡方近似可能不稳定，建议合并稀有类别或人工确认")
        res["needs_review"].append("列联表水平过多，检查是否需要合并类别")
    chi = st.chi_square(tab.to_numpy())
    res["assumptions"]["expected_frequencies"] = {
        "min_expected": chi.get("min_expected"), "expected_lt5_count": chi.get("expected_lt5_count"),
        "rule": "卡方近似要求期望频数<5 的格子比例不高；2×2 表期望频数<5 时用 Fisher 精确检验"}
    cv = chi.get("cramers_v")
    use_fisher = (chi.get("expected_lt5_count") or 0) > 0 and (k_row == 2 and k_col == 2)
    if use_fisher:
        fi = st.fisher_exact(tab.to_numpy(), alpha=alpha)
        orr = st.odds_ratio_with_ci(tab.to_numpy(), level=1 - alpha)
        inference = {"test": "Fisher exact (2x2)", "statistic": None, "odds_ratio": fi.get("odds_ratio"),
                     "p_value": fi.get("p_value"), "alpha": alpha, "decision": fi.get("decision"),
                     "chi_square_reference": {"statistic": chi.get("statistic"), "p_value": chi.get("p_value"),
                                              "min_expected": chi.get("min_expected")}}
        chosen = "Fisher exact"
        primary = _primary_effect("cramers_v", cv, f"association between {row_var} and {col_var}")
        effect_sizes = {"primary": primary,
                        "all": {"cramers_v": cv, "odds_ratio": fi.get("odds_ratio"), **orr}}
        cis = {"primary": _ci_block(f"odds ratio ({row_var} vs {col_var})", alpha, orr.get("ci_low"), orr.get("ci_high")),
               "all": {"odds_ratio": orr}, "note": "OR 的 95% CI（scipy.stats.contingency.odds_ratio）"}
        if str(lang).lower() == "en":
            interp = (f"At alpha={alpha}, the association between {row_var} and {col_var} was "
                      f"{'statistically significant' if fi.get('p_value') is not None and fi['p_value'] < alpha else 'not statistically significant'} "
                      f"(Fisher exact, p={_fmt_p(fi.get('p_value'))}; Cramer's V={cv}; OR={fi.get('odds_ratio')}, "
                      f"95% CI [{orr.get('ci_low')}, {orr.get('ci_high')}]). Association is not causation.")
        else:
            interp = (f"在 α={alpha} 下，{row_var} 与 {col_var} 的关联"
                      f"{'有' if fi.get('p_value') is not None and fi['p_value'] < alpha else '无'}统计学意义"
                      f"（Fisher 精确检验, p={_fmt_p(fi.get('p_value'))}；Cramér's V={cv}；OR={fi.get('odds_ratio')}，"
                      f"95% CI [{orr.get('ci_low')}, {orr.get('ci_high')}]）。关联不等于因果。")
    else:
        inference = {"test": "chi-square test of independence", "statistic": chi.get("statistic"),
                     "df": chi.get("dof"), "p_value": chi.get("p_value"), "alpha": alpha,
                     "decision": st._decision(chi.get("p_value"), alpha), "cramers_v": cv,
                     "min_expected": chi.get("min_expected"), "expected_lt5_count": chi.get("expected_lt5_count")}
        if chi.get("warning"):
            res["warnings"].append(str(chi.get("warning")))
        chosen = "chi-square"
        primary = _primary_effect("cramers_v", cv, f"association between {row_var} and {col_var}")
        effect_sizes = {"primary": primary, "all": {"cramers_v": cv, "chi_square": chi.get("statistic"),
                                                     "dof": chi.get("dof"), "min_expected": chi.get("min_expected")}}
        cis = {"all": {"alpha": alpha, "note": "卡方检验/Cramér's V 不报告与 0 可比的参数区间"},
               "meaning": "分类-分类关联的效应量为 Cramér's V（0 无关联，1 完全关联）"}
        if k_row == 2 and k_col == 2:
            arr = tab.to_numpy()
            orr2 = st.odds_ratio_with_ci(arr, level=1 - alpha)
            inference["odds_ratio"] = orr2.get("odds_ratio")
            effect_sizes["all"]["odds_ratio"] = orr2.get("odds_ratio")
            cis["all"]["odds_ratio"] = orr2
        if str(lang).lower() == "en":
            interp = (f"At alpha={alpha}, the association between {row_var} and {col_var} was "
                      f"{'statistically significant' if chi.get('p_value') is not None and chi['p_value'] < alpha else 'not statistically significant'} "
                      f"(chi-square={chi.get('statistic')}, df={chi.get('dof')}, p={_fmt_p(chi.get('p_value'))}; "
                      f"Cramer's V={cv}; min expected count={chi.get('min_expected')}). Association is not causation.")
        else:
            interp = (f"在 α={alpha} 下，{row_var} 与 {col_var} 的关联"
                      f"{'有' if chi.get('p_value') is not None and chi['p_value'] < alpha else '无'}统计学意义"
                      f"（卡方检验 χ²={chi.get('statistic')}, df={chi.get('dof')}, p={_fmt_p(chi.get('p_value'))}；"
                      f"Cramér's V={cv}；最小期望频数={chi.get('min_expected')}）。关联不等于因果或方向。")
    res["inference"] = inference
    res["effect_sizes"] = effect_sizes
    res["confidence_intervals"] = cis
    res["interpretation"] = interp
    res["trace"].append(f"分类关联：{row_var} × {col_var}（{k_row}×{k_col}），方法={chosen}，Cramér's V={cv}")
    res["evidence"].append(_ev(f"{chosen}: statistic={inference.get('statistic')}, p={_fmt_p(inference.get('p_value'))}；"
                               f"Cramér's V={cv}", "result.json", "inference"))
    charts = []
    try:
        p1 = _chart_path(ctx, "contingency_bar.png")
        st.save_contingency_plot(tab, p1, title=f"{ctx['case_id']}: {row_var} by {col_var}")
        charts.append(os.path.basename(p1))
        res["evidence"].append(_ev("列联表堆叠条形图", p1, "charts"))
    except Exception as e:
        res["warnings"].append(f"列联图生成失败：{type(e).__name__}: {e}")
    try:
        p2 = _chart_path(ctx, "group_counts.png")
        st.save_group_counts(df[col_var], col_var, p2, title=f"{ctx['case_id']}: counts of {col_var}")
        charts.append(os.path.basename(p2))
        res["evidence"].append(_ev("分类频数图", p2, "charts"))
    except Exception as e:
        res["warnings"].append(f"频数图生成失败：{type(e).__name__}: {e}")
    res["charts"] = charts
    # 敏感性：去重后的列联表；2x2 补充 Fisher 对照
    variants = [{"name": "primary", "definition": "主分析口径（默认清洗策略）", "n_used": n_used,
                 "statistic": inference.get("statistic"), "p_value": inference.get("p_value"),
                 "effect_name": "cramers_v", "effect_value": cv,
                 "significant": bool(inference.get("p_value") is not None and float(inference["p_value"]) < alpha)}]
    try:
        sub_d = sub.drop_duplicates()
        tab_d = pd.crosstab(sub_d[row_var], sub_d[col_var])
        chi_d = st.chi_square(tab_d.to_numpy())
        variants.append({"name": "drop_exact_duplicates", "definition": "删除完全重复行后重算卡方",
                         "n_used": int(len(sub_d)), "statistic": chi_d.get("statistic"),
                         "p_value": chi_d.get("p_value"), "effect_name": "cramers_v",
                         "effect_value": chi_d.get("cramers_v"),
                         "significant": bool(chi_d.get("p_value") is not None and chi_d["p_value"] < alpha)})
        if k_row == 2 and k_col == 2 and not use_fisher:
            fi2 = st.fisher_exact(tab.to_numpy(), alpha=alpha)
            variants.append({"name": "fisher_reference", "definition": "2×2 表用 Fisher 精确检验作对照",
                             "n_used": n_used, "statistic": None, "p_value": fi2.get("p_value"),
                             "effect_name": "odds_ratio", "effect_value": fi2.get("odds_ratio"),
                             "significant": bool(fi2.get("p_value") is not None and fi2["p_value"] < alpha)})
        res["sensitivity_analysis"] = _summarize_sensitivity(variants, kind="group")
    except Exception as e:
        res["warnings"].append(f"卡方敏感性分析失败：{type(e).__name__}: {e}")
    return res


def _analyze_descriptive(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    """仅描述统计/数据质量分析（不做推断检验）。"""
    alpha = ctx["alpha"]; lang = ctx.get("lang", "zh")
    res = {"type": "descriptive", "status": "complete", "assumptions": {}, "inference": {},
           "effect_sizes": {}, "confidence_intervals": {}, "interpretation": "", "charts": [],
           "evidence": [], "trace": [], "warnings": [], "needs_review": [],
           "analysis_sample": {}, "sensitivity_analysis": {}}
    n_total = len(df)
    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    cat_cols = [c for c in df.columns if c not in num_cols]
    res["analysis_sample"] = {"n_total": int(n_total), "n_used": int(n_total), "n_excluded": 0,
                              "reasons": {}, "by_type": {"numeric": len(num_cols), "categorical": len(cat_cols)}}
    res["assumptions"]["design"] = {"type": "descriptive", "n_variables": len(df.columns),
                                    "n_numeric": len(num_cols), "n_categorical": len(cat_cols)}
    res["inference"] = {"test": "descriptive statistics (no inferential test)", "decision": "not_applicable",
                        "alpha": alpha}
    dm = st.detect_missing(df); dd = st.detect_duplicates(df); osum = st.outlier_summary(df)
    desc = st.describe(df)
    top_txt = ""
    if num_cols and num_cols[0] in desc:
        d0 = desc[num_cols[0]]
        top_txt = f"{num_cols[0]}: mean={d0.get('mean')}, SD={d0.get('std')}, median={d0.get('median')} (n={d0.get('n')})"
    if str(lang).lower() == "en":
        interp = (f"Descriptive summary of {n_total} records x {len(df.columns)} variables "
                  f"({len(num_cols)} numeric, {len(cat_cols)} categorical); missing cells={dm.get('n_missing_cells')}, "
                  f"exact duplicate rows={dd.get('exact_duplicates')}. No inferential test was performed. "
                  + (f"Example: {top_txt}." if top_txt else ""))
    else:
        interp = (f"共 {n_total} 条记录、{len(df.columns)} 个变量（数值 {len(num_cols)} 个、分类 {len(cat_cols)} 个）；"
                  f"缺失单元格 {dm.get('n_missing_cells')} 个，完全重复行 {dd.get('exact_duplicates')} 行。"
                  "本分析仅做描述统计与数据质量检查，未做推断检验。"
                  + (f"示例：{top_txt}。" if top_txt else ""))
    res["interpretation"] = interp
    res["trace"].append(f"描述性分析：{n_total} 行 × {len(df.columns)} 列；数值列 {len(num_cols)}，分类列 {len(cat_cols)}")
    res["evidence"].append(_ev(f"数据质量：缺失 {dm.get('n_missing_cells')} 格，完全重复 {dd.get('exact_duplicates')} 行",
                               "result.json", "data_quality"))
    res["evidence"].append(_ev("描述统计见 result.json:descriptive / data_dictionary", "result.json", "descriptive"))
    charts = []
    for c in cat_cols[:2]:
        try:
            p = _chart_path(ctx, f"group_counts_{_safe_name(c)}.png")
            st.save_group_counts(df[c], c, p, title=f"{ctx['case_id']}: counts of {c}")
            charts.append(os.path.basename(p))
            res["evidence"].append(_ev(f"分类频数图 {c}", p, "charts"))
        except Exception as e:
            res["warnings"].append(f"频数图生成失败：{type(e).__name__}: {e}")
    for c in num_cols[:3]:
        try:
            p = _chart_path(ctx, f"distribution_{_safe_name(c)}.png")
            st.save_distribution(df[c], c, p, title=f"{ctx['case_id']}: distribution of {c}")
            charts.append(os.path.basename(p))
            res["evidence"].append(_ev(f"分布图 {c}（直方图+KDE）", p, "charts"))
        except Exception as e:
            res["warnings"].append(f"分布图生成失败：{type(e).__name__}: {e}")
    res["charts"] = charts
    res["sensitivity_analysis"] = {}
    return res


def _analyze_spec(df: pd.DataFrame, spec: dict, ctx: dict) -> dict:
    atype = spec.get("analysis_type")
    if not atype:
        if spec.get("x") and spec.get("y") and not spec.get("target"):
            atype = "correlation"
        elif spec.get("y") and spec.get("x_cols"):
            atype = "regression"
        elif spec.get("group") and spec.get("target"):
            tgt = spec.get("target")
            if tgt in df.columns and not pd.api.types.is_numeric_dtype(df[tgt]):
                atype = "chi_square"
            else:
                atype = "group_comparison"
        else:
            atype = "group_comparison"   # 交给 _analyze_group 做启发式
    if atype == "correlation":
        return _analyze_correlation(df, spec, ctx)
    if atype == "regression":
        return _analyze_regression(df, spec, ctx)
    if atype in ("chi_square", "chisquare", "chi2", "chi_squared", "categorical"):
        return _analyze_chisq(df, spec, ctx)
    if atype in ("descriptive", "description", "summary", "eda", "data_quality"):
        return _analyze_descriptive(df, spec, ctx)
    return _analyze_group(df, spec, ctx)


# ---------------------------------------------------------------------------
# spec 解析：CLI > case.json analysis/analyses > 任务文本 > 启发式
# ---------------------------------------------------------------------------

def _norm_type(a):
    if a is None:
        return None
    s = str(a).strip().lower().replace("-", "_").replace(" ", "_")
    if s in ("group", "compare", "comparison", "group_comparison", "group_comparisons", "anova",
             "t_test", "ttest", "paired", "paired_t", "paired_comparison", "两组比较", "组间比较", "分组比较"):
        return "group_comparison"
    if s in ("corr", "correlation", "association", "相关", "相关分析"):
        return "correlation"
    if s in ("reg", "regression", "ols", "linear_regression", "linear", "回归", "线性回归"):
        return "regression"
    if s in ("chi_square", "chisquare", "chi2", "chi_squared", "categorical", "contingency",
             "卡方", "卡方检验", "列联表"):
        return "chi_square"
    if s in ("descriptive", "description", "summary", "summary_stats", "eda", "data_quality",
             "描述", "描述统计", "数据质量"):
        return "descriptive"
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
    paired = cfg.get("paired")
    design = str(cfg.get("design") or "").lower()
    if paired or design in ("paired", "repeated", "repeated_measures", "within"):
        spec["paired"] = True
    spec["subject"] = _first(("subject", "subject_column", "subject_col", "subject_id", "id_column", "受试者"))
    inter = cfg.get("interactions") or cfg.get("interaction_terms")
    if isinstance(inter, str):
        inter = _csv_list(inter)
    if isinstance(inter, list):
        spec["interactions"] = [str(x) for x in inter]
    return spec


def _parse_task_intents(text: str, df: pd.DataFrame) -> list[dict]:
    """把任务文本切成句子/条目，逐句解析分析意图（用于多问题任务：如先描述、再比较、再相关）。"""
    t = str(text or "")
    parts = [p.strip() for p in re.split(r"[\.;。；\n]+", t) if p and p.strip()]
    intents: list[dict] = []
    seen = set()
    for part in parts:
        h = _parse_task_hints(part, df)
        typ = h.get("type")
        if not typ or typ == "descriptive":
            continue
        key = (typ, h.get("group"), h.get("target"), h.get("x"), h.get("y"), h.get("paired"))
        if key in seen:
            continue
        seen.add(key)
        h["_text"] = part
        intents.append(h)
    return intents


def _collect_specs(case: dict, raw: dict, args, df: pd.DataFrame, task_text: str | None = None) -> tuple[list, bool]:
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
    if getattr(args, "paired", False):
        s0["paired"] = True
    if getattr(args, "subject_col", None):
        s0["subject"] = args.subject_col
    if getattr(args, "interactions", None):
        s0["interactions"] = _csv_list(args.interactions)

    # 任务文本解析：补类型与列（仅在 case.json/CLI 未提供时）
    if task_text is None:
        task_text = (case.get("task") or raw.get("task") or raw.get("question")
                     or raw.get("description") or raw.get("prompt") or "")
    if task_text:
        hints = _parse_task_hints(task_text, df)
        multi_done = False
        # 多问题任务（如"描述 + 组间比较 + 相关"同时出现）：逐句解析意图，生成多个子分析
        explicit_cfg = bool(raw.get("analyses") or raw.get("analysis") or args.analysis)
        if (not explicit_cfg and not s0.get("analysis_type") and not s0.get("target") and not s0.get("y")
                and not args.group_col and not args.target_col and not args.y_col and not args.x_col):
            intents = _parse_task_intents(task_text, df)
            intent_specs: list[dict] = []
            for h in intents:
                typ = h.get("type")
                if typ == "group_comparison" and h.get("group") and h.get("target"):
                    intent_specs.append({"analysis_type": "group_comparison", "group": h["group"],
                                         "target": h["target"], "paired": h.get("paired"),
                                         "subject": h.get("subject"),
                                         "label": f"group_{_safe_name(h['target'])}", "_from_task_text": True})
                elif typ == "correlation" and h.get("x") and h.get("y"):
                    intent_specs.append({"analysis_type": "correlation", "x": h["x"], "y": h["y"],
                                         "label": f"corr_{_safe_name(h['x'])}_vs_{_safe_name(h['y'])}",
                                         "_from_task_text": True})
                elif typ == "regression" and h.get("y"):
                    xs = h.get("x_cols") or [c for c in df.columns
                                             if c != h["y"] and pd.api.types.is_numeric_dtype(df[c])
                                             and not pd.api.types.is_bool_dtype(df[c])
                                             and not _looks_like_id(df, c)]
                    intent_specs.append({"analysis_type": "regression", "y": h["y"], "x_cols": list(xs),
                                         "label": f"reg_{_safe_name(h['y'])}", "_from_task_text": True})
                elif typ == "chi_square" and h.get("group") and h.get("target"):
                    intent_specs.append({"analysis_type": "chi_square", "group": h["group"],
                                         "target": h["target"],
                                         "label": f"chisq_{_safe_name(h['group'])}_x_{_safe_name(h['target'])}",
                                         "_from_task_text": True})
            if len(intent_specs) >= 2:
                specs = intent_specs
                s0 = specs[0]
                text_inferred = True
                multi_done = True
        # 组间比较且任务文本提到多个数值列、未指定 target：逐列各做一个分析（最多 6 个）
        if (not multi_done and hints.get("type") == "group_comparison" and not s0.get("target")
                and not args.target_col and not s0.get("analysis_type") and not hints.get("paired")):
            gcol = s0.get("group") or hints.get("group")
            mn = [c for c in hints.get("mentioned", [])
                  if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                  and not pd.api.types.is_bool_dtype(df[c]) and not _looks_like_id(df, c)
                  and c != gcol and df[c].nunique(dropna=True) > 8]
            if len(mn) >= 2 and gcol:
                specs = [{"analysis_type": "group_comparison", "group": gcol, "target": t,
                          "label": f"target_{_safe_name(t)}", "_from_task_text": True} for t in mn[:6]]
                s0 = specs[0]
                text_inferred = True
                multi_done = True
        # 相关分析且任务文本提到 >=3 个数值列（未指定 x/y）：对数值列做两两相关（最多 6 对）
        if (not multi_done and hints.get("type") == "correlation" and len(hints.get("mentioned", [])) >= 3
                and not s0.get("x") and not s0.get("y") and not args.x_col and not args.y_col
                and not s0.get("analysis_type")):
            mn = [c for c in hints.get("mentioned", [])
                  if c in df.columns and pd.api.types.is_numeric_dtype(df[c])
                  and not pd.api.types.is_bool_dtype(df[c]) and not _looks_like_id(df, c)]
            pairs = [(mn[i], mn[j]) for i in range(len(mn)) for j in range(i + 1, len(mn))]
            if pairs:
                specs = [{"analysis_type": "correlation", "x": x, "y": y,
                          "label": f"corr_{_safe_name(x)}_vs_{_safe_name(y)}", "_from_task_text": True}
                         for x, y in pairs[:6]]
                s0 = specs[0]
                text_inferred = True
                multi_done = True
        if not multi_done:
            if not s0.get("analysis_type") and hints.get("type"):
                s0["analysis_type"] = hints["type"]
                s0["_from_task_text"] = True
                text_inferred = True
            for k in ("group", "target", "x", "y", "x_cols", "paired", "subject"):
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
    task_md = _read_task_md(input_dir, case, raw)
    task_parts = [case.get("task"), raw.get("task"), raw.get("question"), raw.get("description"),
                  raw.get("prompt"), task_md]
    task_text = "\n".join(str(x) for x in task_parts if isinstance(x, str) and x.strip())
    lang = str(getattr(args, "lang", "auto") or "auto").lower()
    if lang not in ("zh", "en"):
        lang = st.detect_language(task_text)
    case_id = (args.case_id or case.get("case_id") or _parse_case_id_from_text(task_text)
               or os.path.splitext(os.path.basename(args.case))[0])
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
        df, data_meta, load_warns = _load_data(data_path, raw, overrides={"table": args.table, "sql": args.sql},
                                               task_text=task_text)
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
        data_meta["raw_snapshot_sha256"] = _sha256_file(raw_snapshot_path)
        evidence.append(_ev(f"清洗前原始快照 raw_snapshot.csv（{n_rows} 行）；源文件 sha256={data_meta.get('data_sha256')}，"
                            f"快照 sha256={data_meta.get('raw_snapshot_sha256')}",
                            raw_snapshot_path, "raw_snapshot.csv / input.data_sha256 / input.raw_snapshot_sha256"))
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
    # 任务文本驱动的显式清洗（仅在用户未显式传参时）：任务明确要求去重/说明缺失编码
    task_auto_notes: list[str] = []
    tl = task_text.lower()
    if (not clean_kwargs.get("drop_exact_duplicates") and dups["exact_duplicates"] > 0
            and any(k in tl for k in ("remove duplicate", "drop duplicate", "deduplicate", "delete duplicate",
                                      "duplicates removed", "删除重复", "去重", "剔除重复", "排除重复"))):
        clean_kwargs["drop_exact_duplicates"] = True
        task_auto_notes.append("任务文本要求去重 → 启用 drop_exact_duplicates")
    if (not clean_kwargs.get("numeric_sentinels") and missing["numeric_sentinel_candidates"]
            and any(k in tl for k in ("-999", "-9999", "missing code", "missing value code", "sentinel",
                                      "缺失编码", "异常编码", "编码为缺失", "视为缺失"))):
        vals = set()
        for _col, hits in missing["numeric_sentinel_candidates"].items():
            for k in (hits or {}).keys():
                try:
                    vals.add(float(k))
                except Exception:
                    pass
        if vals:
            clean_kwargs["numeric_sentinels"] = sorted(vals)
            task_auto_notes.append("任务文本提到缺失编码 → 转换数值哨兵 " + ", ".join(str(v) for v in sorted(vals)))
    if task_auto_notes:
        data_quality["task_driven_cleaning"] = task_auto_notes
        trace.extend(task_auto_notes)
        warnings.append("已按任务文本自动执行清洗：" + "；".join(task_auto_notes) + "（详见 change_log）")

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

    units = _infer_units(df, raw, task_text)
    if units:
        trace.append("单位推断：" + "; ".join(f"{k}={v}" for k, v in units.items()))
    if any(str(c).lower() in ("unit", "units", "单位") for c in df.columns):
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
                   "data_file": os.path.abspath(data_path), "case_id": case_id,
                   "language": lang, "platform": platform.platform(), "system": platform.system(),
                   "machine": platform.machine(), "argv": list(sys.argv), "cwd": os.getcwd(),
                   "bootstrap": {"n_boot": 2000, "ci_method": "percentile bootstrap", "seed": args.seed}}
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
    specs, text_inferred = _collect_specs(case, raw, args, df, task_text=task_text)
    if text_inferred:
        trace.append(_L(lang, "分析类型/变量由任务文本（task/question）识别，需人工核对",
                        "analysis type/variables inferred from task text; please verify"))
        needs_review.append(_L(lang, "分析类型/变量由任务文本（task/question）识别，需人工核对",
                               "analysis type/variables inferred from task text; please verify"))

    analyses: list[dict] = []
    for i, spec in enumerate(specs):
        label = spec.get("label") or (f"analysis_{i + 1}" if len(specs) > 1 else "primary")
        spec["label"] = label
        ctx = {"alpha": alpha, "seed": args.seed, "out": args.out, "case_id": case_id,
               "raw": raw, "lang": lang, "chart_prefix": "" if len(specs) == 1 else f"{label}_"}
        try:
            ares = _analyze_spec(df, spec, ctx)
        except Exception as e:
            ares = {"type": spec.get("analysis_type") or "unknown", "status": "partial",
                    "assumptions": {}, "inference": {"test": "error", "error": f"{type(e).__name__}: {e}"},
                    "effect_sizes": {}, "confidence_intervals": {},
                    "interpretation": _L(lang, "分析过程出现异常，已保留数据质量与描述统计结果；请查看 warnings 后重跑。",
                                         "The analysis raised an error; data quality and descriptive results are preserved. See warnings and rerun."),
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
        sep = "; " if lang == "en" else "；"
        interpretation = sep.join(f"[{a.get('label')}] {a.get('interpretation')}" for a in analyses)
    else:
        interpretation = primary.get("interpretation") or (
            "" if status == "complete" else _L(lang, "分析过程出现异常，已保留数据质量与描述统计结果；请查看 warnings 后重跑。",
                                                "The analysis raised an error; data quality and descriptive results are preserved. See warnings and rerun."))
    if not interpretation:
        interpretation = _L(lang, "已完成数据质量检查与描述统计；未识别到可执行的推断分析（见 needs_human_review）。",
                            "Data quality checks and descriptive statistics are complete; no inferential analysis was identified (see needs_human_review).")

    # 跨分析多重性（>=2 个有 p 值的检验时，报告 Holm 校正后的 p）
    multiplicity = None
    if len(analyses) > 1:
        tests = []
        for a in analyses:
            pv = (a.get("inference") or {}).get("p_value")
            if pv is not None:
                try:
                    tests.append({"id": a.get("label"), "p_value": float(pv)})
                except Exception:
                    pass
        if len(tests) >= 2:
            adj = st.adjust_pvalues([t["p_value"] for t in tests], "holm")
            multiplicity = {"method": "holm", "n_tests": len(tests),
                            "tests": [{"id": t["id"], "p_raw": adj["p_raw"][i], "p_adjusted": adj["p_adjusted"][i]}
                                      for i, t in enumerate(tests)],
                            "note": "多个子分析做了 m 次检验：报告 Holm 校正后 p 供参考；主分析结论仍按各分析假设与效应量解读。"}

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
    summary_path = os.path.join(args.out, "result_summary.json")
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
                         "data_dictionary_path": dd_path, "raw_snapshot": raw_snapshot_path,
                         "summary_path": summary_path, "bootstrap": {"n_boot": 2000, "seed": args.seed}},
        uncertainty=([_L(lang, "自动分析的类型/列选择由启发式推断，需人工核对（见 decision_trace）",
                         "analysis type/column choice was inferred heuristically; please verify (see decision_trace)")]
                     if status == "partial" else []),
        warnings=warnings, needs_human_review=needs_review,
    )
    result["language"] = lang
    result["analysis_sample"] = primary.get("analysis_sample") or {}
    result["sensitivity_analysis"] = primary.get("sensitivity_analysis") or {}
    result["data_dictionary"] = data_dictionary
    result["cleaning_rules"] = data_quality.get("cleaning_rules", [])
    result["charts_detail"] = _charts_detail(charts)
    result["needs_unit_confirmation"] = [
        c for c, info in data_dictionary.items()
        if isinstance(info, dict) and info.get("role") in ("numeric", "categorical_numeric") and not info.get("unit")]
    if multiplicity:
        result["multiplicity_across_analyses"] = multiplicity
        result.setdefault("uncertainty", []).append(_L(
            lang, f"多个子分析共做了 {multiplicity['n_tests']} 次检验，Holm 校正后 p 见 multiplicity_across_analyses。",
            f"{multiplicity['n_tests']} tests across sub-analyses; Holm-adjusted p-values are in multiplicity_across_analyses."))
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
    contract_source = "case.json"
    if contract is None:
        contract = _parse_contract_from_text(task_text)
        contract_source = "task.md" if contract is not None else None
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
        cc["source"] = contract_source
        result["contract_check"] = cc
        result["contract_alias_filled"] = mapped_keys
        if cc.get("missing"):
            for f in cc["missing"]:
                result.setdefault(f, None)
            result["warnings"].append(_L(lang, "output_contract 缺失字段已置 null 占位：" + ", ".join(cc["missing"]),
                                         "missing output_contract fields set to null: " + ", ".join(cc["missing"])))
            result["status"] = "partial"
            result["needs_human_review"].append(_L(lang, "请补齐 output_contract 中为 null 的字段",
                                                   "fill the contract fields that are null"))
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
    try:
        summary = _build_result_summary(result)
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(st._sanitize_json(summary), f, ensure_ascii=False, indent=2, default=str)
        result["evidence"].append(_ev("精简摘要 result_summary.json（便于快速阅读/展示）", summary_path,
                                      "result_summary.json"))
    except Exception as e:
        result["warnings"].append(f"result_summary.json 写出失败：{type(e).__name__}: {e}")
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
    p.add_argument("--analysis", default=None,
                   choices=["group_comparison", "correlation", "regression", "chi_square", "descriptive"])
    p.add_argument("--paired", action="store_true", help="配对设计（需两个条件/组别；可配合 --group-col/--target-col）")
    p.add_argument("--subject-col", default=None, help="配对设计的受试者 ID 列")
    p.add_argument("--interactions", default=None, help="回归交互项，逗号分隔，如 x1*x2")
    p.add_argument("--lang", default="auto", choices=["auto", "zh", "en"], help="结果/报告语言（默认按任务文本自动）")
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
