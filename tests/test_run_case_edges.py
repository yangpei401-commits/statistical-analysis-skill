#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_case.py 边界场景测试（自包含合成数据，写入 tests/_tmp_edges 并在结束后清理）。

运行：
    python -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sqlite3
import sys
import unittest

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
if REF not in sys.path:
    sys.path.insert(0, REF)
import run_case  # noqa: E402

TMP = os.path.join(HERE, "_tmp_edges")


class TestRunCaseEdges(unittest.TestCase):
    def setUp(self):
        os.makedirs(TMP, exist_ok=True)

    def tearDown(self):
        if os.path.isdir(TMP):
            shutil.rmtree(TMP, ignore_errors=True)

    # ---- helpers ----
    def _run(self, case: dict, data_name: str, df: pd.DataFrame | None = None, extra_args=None):
        if df is not None:
            df.to_csv(os.path.join(TMP, data_name), index=False)
        case_path = os.path.join(TMP, "case.json")
        with open(case_path, "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        out = os.path.join(TMP, "out")
        argv = ["--case", case_path, "--input-dir", TMP, "--out", out] + list(extra_args or [])
        ns = run_case.build_parser().parse_args(argv)
        rc = run_case.run(ns)
        with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
            result = json.load(f)
        return rc, result, out

    # ---- tests ----
    def test_single_group_partial(self):
        df = pd.DataFrame({"g": ["a"] * 6, "y": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]})
        case = {"case_id": "single-group", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "g", "target_column": "y"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["inference"].get("test"), "none")
        self.assertTrue(os.path.exists(os.path.join(out, "report.md")))

    def test_all_missing_target(self):
        df = pd.DataFrame({"g": ["a"] * 5 + ["b"] * 5, "y": [np.nan] * 10})
        case = {"case_id": "all-missing", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "g", "target_column": "y"}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "partial")
        self.assertEqual(r["analysis_sample"]["n_used"], 0)

    def test_chinese_columns(self):
        df = pd.DataFrame({"组别": ["对照"] * 8 + ["处理"] * 8,
                           "指标": list(np.linspace(1, 2, 8)) + list(np.linspace(3, 4, 8))})
        case = {"case_id": "chinese-cols", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "组别", "target_column": "指标"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["assumptions"]["design"]["target"], "指标")
        self.assertIn("指标", r["interpretation"])
        self.assertFalse(any(("Glyph" in w) or ("findfont" in w) for w in r["warnings"]))
        with open(os.path.join(out, "report.md"), encoding="utf-8") as f:
            self.assertIn("指标", f.read())

    def test_multi_analyses(self):
        rng = np.random.default_rng(42)
        n = 40
        x = rng.uniform(1, 10, n)
        g = ["a"] * (n // 2) + ["b"] * (n // 2)
        y = 2.0 + 1.5 * x + np.where(np.array(g) == "b", 1.0, 0.0) + rng.normal(0, 0.5, n)
        df = pd.DataFrame({"g": g, "x": x, "y": y})
        case = {"case_id": "multi-edge", "data_file": "d.csv",
                "analyses": [{"id": "grp", "type": "group_comparison", "group_column": "g", "target_column": "y"},
                             {"id": "reg", "type": "regression", "y": "y", "x_cols": ["x"]}]}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(len(r["subanalyses"]), 2)
        self.assertEqual([s["id"] for s in r["subanalyses"]], ["grp", "reg"])
        self.assertTrue(any(c.startswith("grp_") for c in r["charts"]))
        self.assertTrue(any(c.startswith("reg_") for c in r["charts"]))

    def test_contract_alias(self):
        rng = np.random.default_rng(1)
        df = pd.DataFrame({"g": ["a"] * 10 + ["b"] * 10,
                           "y": list(rng.normal(1, 0.5, 10)) + list(rng.normal(2, 0.5, 10))})
        case = {"case_id": "alias", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "g", "target_column": "y"},
                "output_contract": {"required": ["case_id", "test_used", "p_value", "effect_size", "n_used"]}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertTrue(r["contract_check"]["present"])
        self.assertEqual(r["test_used"], r["inference"]["test"])
        self.assertIsNotNone(r["effect_size"])
        self.assertEqual(r["n_used"], r["analysis_sample"]["n_used"])

    def test_sqlite_multi_table_and_sql(self):
        db = os.path.join(TMP, "multi.sqlite")
        con = sqlite3.connect(db)
        rng = np.random.default_rng(5)
        for tb, mu in (("t_a", 1.0), ("t_b", 3.0)):
            con.execute(f"CREATE TABLE {tb} (id INTEGER PRIMARY KEY, grp TEXT, val REAL)")
            rows = [(i + 1, g, float(rng.normal(mu + (0.8 if g == "trt" else 0), 0.4)))
                    for i, g in enumerate(["ctrl"] * 10 + ["trt"] * 10)]
            con.executemany(f"INSERT INTO {tb} VALUES (?,?,?)", rows)
        con.commit(); con.close()
        case = {"case_id": "sqlite-edge", "data_file": db, "table": "t_b",
                "analysis": {"type": "group_comparison", "group_column": "grp", "target_column": "val"}}
        case_path = os.path.join(TMP, "case.json")
        with open(case_path, "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        out = os.path.join(TMP, "out_db")
        rc = run_case.run(run_case.build_parser().parse_args(
            ["--case", case_path, "--input-dir", TMP, "--out", out]))
        with open(os.path.join(out, "result.json"), encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual(rc, 0)
        self.assertEqual(r["input"]["table"], "t_b")
        self.assertEqual(r["input"]["tables"], ["t_a", "t_b"])
        # SQL 查询
        out2 = os.path.join(TMP, "out_sql")
        rc2 = run_case.run(run_case.build_parser().parse_args(
            ["--case", case_path, "--input-dir", TMP, "--out", out2,
             "--sql", "SELECT grp, val FROM t_a"]))
        with open(os.path.join(out2, "result.json"), encoding="utf-8") as f:
            r2 = json.load(f)
        self.assertEqual(rc2, 0)
        self.assertTrue(r2["input"]["query"].startswith("SELECT"))
        self.assertIsNone(r2["input"]["table"])

    def test_output_artifacts_and_fields(self):
        rng = np.random.default_rng(3)
        df = pd.DataFrame({"group": ["a"] * 12 + ["b"] * 12,
                           "y": list(rng.normal(1, 0.4, 12)) + list(rng.normal(2, 0.4, 12))})
        case = {"case_id": "artifacts", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "group", "target_column": "y"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        for name in ("result.json", "report.md", "cleaned_data.csv", "raw_snapshot.csv",
                     "data_dictionary.md", "environment.json", "reproduce.py", "run.log"):
            self.assertTrue(os.path.exists(os.path.join(out, name)), name)
        self.assertTrue(r["input"].get("data_sha256") and len(r["input"]["data_sha256"]) == 64)
        self.assertIn("raw_snapshot", r["input"])
        self.assertIn("data_dictionary", r)
        self.assertIn("y", r["data_dictionary"])
        self.assertTrue(r.get("cleaning_rules"))
        files = [c["file"] for c in r.get("charts_detail", [])]
        self.assertTrue(any("distribution_" in f for f in files))
        self.assertTrue(any(c["why_this_chart"] for c in r["charts_detail"]))
        self.assertTrue(r["reproducibility"]["script_path"].endswith("reproduce.py"))

    def test_multi_target_text(self):
        rng = np.random.default_rng(4)
        n = 24
        df = pd.DataFrame({"group": ["a"] * (n // 2) + ["b"] * (n // 2),
                           "x1": list(rng.normal(1, 0.5, n // 2)) + list(rng.normal(2, 0.5, n // 2)),
                           "x2": rng.normal(size=n)})
        case = {"case_id": "multi-target", "data_file": "d.csv",
                "task": "Compare x1 and x2 across group for differences."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        subs = r.get("subanalyses", [])
        self.assertEqual(len(subs), 2)
        self.assertEqual(sorted(s["id"] for s in subs), ["target_x1", "target_x2"])
        self.assertEqual(subs[0]["assumptions"]["design"]["type"], "group_comparison")

    def test_fuzzy_contract(self):
        rng = np.random.default_rng(8)
        df = pd.DataFrame({"group": ["a"] * 12 + ["b"] * 12,
                           "y": list(rng.normal(1, 0.4, 12)) + list(rng.normal(2, 0.4, 12))})
        case = {"case_id": "fuzzy", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "group", "target_column": "y"},
                "output_contract": {"required": ["statistical_test_used", "descriptive_statistics",
                                                  "missing_summary", "chart_rationale",
                                                  "raw_snapshot_path", "practical_interpretation"]}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertTrue(r["contract_check"]["present"], r["contract_check"])
        self.assertEqual(r["statistical_test_used"], r["inference"]["test"])
        self.assertIn("y", r["descriptive_statistics"])
        self.assertTrue(r["chart_rationale"])
        self.assertEqual(r["raw_snapshot_path"], r["input"]["raw_snapshot"])
        self.assertTrue(r["practical_interpretation"])

    def test_task_text_hints(self):
        rng = np.random.default_rng(7)
        n = 30
        x1 = rng.uniform(1, 10, n); x2 = rng.uniform(0, 5, n)
        y = 1.0 + 2.0 * x1 - 0.5 * x2 + rng.normal(0, 0.3, n)
        df = pd.DataFrame({"x1": x1, "x2": x2, "y": y})
        case = {"case_id": "task-text-edge", "data_file": "d.csv",
                "task": "Use x1 and x2 to predict y with a linear regression model."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["inference"]["test"], "OLS multiple linear regression")
        self.assertTrue(any(("任务文本" in x) or ("task text" in x) for x in r["needs_human_review"]))

    def test_english_language_report(self):
        rng = np.random.default_rng(11)
        df = pd.DataFrame({"group": ["a"] * 12 + ["b"] * 12,
                           "y": list(rng.normal(1, 0.4, 12)) + list(rng.normal(2, 0.4, 12))})
        case = {"case_id": "english-case", "data_file": "d.csv",
                "task": "Compare y between the two groups in column group.",
                "analysis": {"type": "group_comparison", "group_column": "group", "target_column": "y"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["language"], "en")
        self.assertIn("At alpha=", r["interpretation"])
        md = open(os.path.join(out, "report.md"), encoding="utf-8").read()
        self.assertIn("# Statistical Analysis Report: english-case", md)
        self.assertIn("## 10. Consistency self-audit", md)
        self.assertIn("## 9. Charts and rationale", md)

    def test_descriptive_mode(self):
        rng = np.random.default_rng(12)
        df = pd.DataFrame({"group": ["a", "b"] * 10, "x": rng.normal(size=20), "note": ["ok"] * 20})
        case = {"case_id": "desc-only", "data_file": "d.csv",
                "task": "Describe the dataset and check data quality.",
                "analysis": {"type": "descriptive"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["inference"]["test"], "descriptive statistics (no inferential test)")
        self.assertTrue(r["charts"])
        self.assertNotEqual(r["consistency_checks"]["overall"], "fail")
        self.assertIn("descriptive", open(os.path.join(out, "report.md"), encoding="utf-8").read().lower())

    def test_paired_design(self):
        rng = np.random.default_rng(13)
        subjects = [f"s{i}" for i in range(12)]
        before = rng.normal(10, 1.0, 12)
        after = before + rng.normal(1.5, 0.8, 12)
        df = pd.DataFrame({"subject": subjects + subjects,
                           "condition": ["before"] * 12 + ["after"] * 12,
                           "score": list(before) + list(after)})
        case = {"case_id": "paired-case", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "condition",
                             "target_column": "score", "paired": True, "subject_column": "subject"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["inference"]["test"], "paired t")
        self.assertEqual(r["assumptions"]["design"]["pairing"], "paired")
        self.assertEqual(r["analysis_sample"]["n_pairs"], 12)
        self.assertEqual(r["effect_sizes"]["primary"]["name"], "cohens_dz")
        self.assertTrue(any("paired_lines" in c for c in r["charts"]))
        self.assertTrue(os.path.exists(os.path.join(out, "report.md")))

    def test_chi_square(self):
        rng = np.random.default_rng(14)
        g = ["a"] * 40 + ["b"] * 40
        out_c = ["yes" if rng.random() < (0.3 if x == "a" else 0.75) else "no" for x in g]
        df = pd.DataFrame({"group": g, "outcome": out_c})
        case = {"case_id": "chisq-case", "data_file": "d.csv",
                "analysis": {"type": "chi_square", "group_column": "group", "target_column": "outcome"}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertIn("chi-square", r["inference"]["test"].lower() if r["inference"].get("test") else "")
        self.assertEqual(r["effect_sizes"]["primary"]["name"], "cramers_v")
        self.assertIsNotNone(r["effect_sizes"]["primary"]["value"])
        self.assertIn("expected_frequencies", r["assumptions"])
        self.assertTrue(any("contingency" in c for c in r["charts"]))

    def test_multi_correlation_text(self):
        rng = np.random.default_rng(15)
        n = 30
        x1 = rng.normal(size=n)
        df = pd.DataFrame({"x1": x1, "x2": x1 + rng.normal(0, 0.5, n),
                           "x3": rng.normal(size=n)})
        case = {"case_id": "multi-corr", "data_file": "d.csv",
                "task": "Examine the correlation among x1, x2, and x3."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        subs = r.get("subanalyses", [])
        self.assertEqual(len(subs), 3)
        self.assertTrue(all(s["type"] == "correlation" for s in subs))
        self.assertIn("multiplicity_across_analyses", r)
        self.assertEqual(r["multiplicity_across_analyses"]["method"], "holm")

    def test_task_md_contract_and_case_id(self):
        rng = np.random.default_rng(16)
        df = pd.DataFrame({"group": ["a"] * 12 + ["b"] * 12,
                           "y": list(rng.normal(1, 0.4, 12)) + list(rng.normal(2, 0.4, 12))})
        df.to_csv(os.path.join(TMP, "d.csv"), index=False)
        with open(os.path.join(TMP, "task.md"), "w", encoding="utf-8") as f:
            f.write("case_id: taskmd-case\n\nCompare y across group.\n\n"
                    "Output must include these fields: `case_id`, `statistical_test_used`, "
                    "`missing_summary`, `descriptive_statistics`.\n")
        case = {"data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "group", "target_column": "y"}}
        case_path = os.path.join(TMP, "case.json")
        with open(case_path, "w", encoding="utf-8") as f:
            json.dump(case, f)
        out = os.path.join(TMP, "out")
        ns = run_case.build_parser().parse_args(["--case", case_path, "--input-dir", TMP, "--out", out])
        rc = run_case.run(ns)
        r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        self.assertEqual(rc, 0)
        self.assertEqual(r["case_id"], "taskmd-case")
        self.assertTrue(r["contract_check"]["checked"])
        self.assertEqual(r["contract_check"]["source"], "task.md")
        self.assertTrue(r["contract_check"]["present"], r["contract_check"])
        self.assertEqual(r["statistical_test_used"], r["inference"]["test"])

    def test_task_driven_dedup(self):
        rng = np.random.default_rng(17)
        base = pd.DataFrame({"group": ["a"] * 10 + ["b"] * 10,
                             "y": list(rng.normal(1, 0.3, 10)) + list(rng.normal(2, 0.3, 10))})
        df = pd.concat([base, base.iloc[:4]], ignore_index=True)
        case = {"case_id": "dedup-task", "data_file": "d.csv",
                "task": "Remove duplicate rows, then compare y across group."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertTrue(any(c.get("step") == "drop_exact_duplicates" for c in r["change_log"]))
        self.assertTrue(r["data_quality"].get("task_driven_cleaning"))

    def test_sqlite_auto_table_selection(self):
        dbp = os.path.join(TMP, "auto.sqlite")
        con = sqlite3.connect(dbp)
        rng = np.random.default_rng(18)
        con.execute("CREATE TABLE patients (patient_id INTEGER, group_name TEXT, outcome REAL)")
        con.execute("CREATE TABLE biomarkers (subject_id INTEGER, group_name TEXT, biomarker REAL)")
        con.executemany("INSERT INTO patients VALUES (?,?,?)",
                        [(i, g, float(rng.normal(1, 0.5))) for i, g in enumerate(["a", "b"] * 8)])
        con.executemany("INSERT INTO biomarkers VALUES (?,?,?)",
                        [(i, g, float(rng.normal(2, 0.5))) for i, g in enumerate(["a", "b"] * 8)])
        con.commit(); con.close()
        case = {"case_id": "sqlite-auto-table", "data_file": "auto.sqlite",
                "task": "Compare biomarker across group_name using the biomarkers table.",
                "analysis": {"type": "group_comparison", "group_column": "group_name", "target_column": "biomarker"}}
        case_path = os.path.join(TMP, "case.json")
        with open(case_path, "w", encoding="utf-8") as f:
            json.dump(case, f)
        out = os.path.join(TMP, "out")
        ns = run_case.build_parser().parse_args(["--case", case_path, "--input-dir", TMP, "--out", out])
        rc = run_case.run(ns)
        r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
        self.assertEqual(rc, 0)
        self.assertEqual(r["input"]["table"], "biomarkers")
        self.assertTrue(any("自动选择表" in w for w in r["warnings"]))

    def test_reproduce_check(self):
        import subprocess
        rng = np.random.default_rng(19)
        df = pd.DataFrame({"group": ["a"] * 10 + ["b"] * 10,
                           "y": list(rng.normal(1, 0.4, 10)) + list(rng.normal(2, 0.4, 10))})
        case = {"case_id": "repro-check", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "group", "target_column": "y"}}
        rc, r, out = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        script = os.path.join(out, "reproduce.py")
        self.assertTrue(os.path.exists(script))
        proc = subprocess.run([sys.executable, script, "--check"], capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("PASS", proc.stdout)

    def test_regression_hc3_and_interactions(self):
        rng = np.random.default_rng(20)
        n = 60
        x1 = rng.normal(size=n); x2 = rng.normal(size=n)
        y = 1 + 2 * x1 - x2 + 0.5 * x1 * x2 + rng.normal(0, 0.3, n)
        df = pd.DataFrame({"x1": x1, "x2": x2, "y": y})
        case = {"case_id": "reg-hc3", "data_file": "d.csv",
                "analysis": {"type": "regression", "y_column": "y", "x_cols": ["x1", "x2"],
                             "interactions": ["x1*x2"]}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        inf = r["inference"]
        self.assertIn("robust_hc3", inf)
        self.assertIn("influence", inf)
        self.assertIn("condition_number", inf)
        self.assertIn("x1:x2", inf["interaction_terms"])
        terms = [c["term"] for c in inf["coefficients"]]
        self.assertIn("x1:x2", terms)
        self.assertTrue(all("std_coef" in c for c in inf["coefficients"]))

    def test_sqlite_readonly_sql_rejected(self):
        dbp = os.path.join(TMP, "ro.sqlite")
        con = sqlite3.connect(dbp)
        con.execute("CREATE TABLE t (id INTEGER, y REAL)")
        con.executemany("INSERT INTO t VALUES (?,?)", [(i, float(i)) for i in range(10)])
        con.commit()
        con.close()
        with self.assertRaises(ValueError):
            run_case._load_data(dbp, overrides={"sql": "DELETE FROM t"})
        with self.assertRaises(ValueError):
            run_case._load_data(dbp, overrides={"sql": "SELECT * FROM t; DROP TABLE t"})
        # 数据未被删除
        df, meta, _ = run_case._load_data(dbp, overrides={"sql": "SELECT * FROM t WHERE id < 3"})
        self.assertEqual(len(df), 3)
        self.assertEqual(meta.get("query"), "SELECT * FROM t WHERE id < 3")
        con = sqlite3.connect(dbp)
        n = con.execute("SELECT COUNT(*) FROM t").fetchone()[0]
        con.close()
        self.assertEqual(n, 10)

    def test_no_report_and_cli_overrides(self):
        rng = np.random.default_rng(21)
        df = pd.DataFrame({"grp": ["a"] * 12 + ["b"] * 12,
                           "val": list(rng.normal(1, 0.4, 12)) + list(rng.normal(2, 0.4, 12))})
        case = {"case_id": "no-report", "data_file": "d.csv"}
        rc, r, out = self._run(case, "d.csv", df, extra_args=[
            "--analysis", "group_comparison", "--group-col", "grp", "--target-col", "val", "--no-report"])
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertFalse(os.path.exists(os.path.join(out, "report.md")))
        self.assertTrue(os.path.exists(os.path.join(out, "result_summary.json")))

    def test_large_data_performance(self):
        import time
        rng = np.random.default_rng(22)
        n = 12000
        df = pd.DataFrame({"g": ["a"] * (n // 2) + ["b"] * (n // 2),
                           "y": np.concatenate([rng.normal(0, 1, n // 2), rng.normal(0.3, 1, n // 2)])})
        case = {"case_id": "large-n", "data_file": "d.csv",
                "analysis": {"type": "group_comparison", "group_column": "g", "target_column": "y"}}
        t0 = time.time()
        rc, r, _ = self._run(case, "d.csv", df)
        elapsed = time.time() - t0
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertLess(elapsed, 120)
        methods = [v.get("method") for v in (r["assumptions"].get("normality") or {}).values() if isinstance(v, dict)]
        self.assertTrue(any("D'Agostino" in str(m) or "K2" in str(m) or "K²" in str(m) for m in methods), methods)

    def test_excel_roundtrip_or_graceful(self):
        import importlib.util as iu
        rng = np.random.default_rng(23)
        df = pd.DataFrame({"group": ["a"] * 10 + ["b"] * 10,
                           "y": list(rng.normal(1, 0.3, 10)) + list(rng.normal(2, 0.3, 10))})
        xlsx = os.path.join(TMP, "d.xlsx")
        if iu.find_spec("openpyxl") is not None:
            df.to_excel(xlsx, index=False)
            try:
                got = __import__("stats_toolkit").load_table(xlsx)
            except Exception as e:
                self.skipTest(f"Excel engine unavailable: {e}")
            self.assertEqual(len(got), len(df))
        else:
            # 无 openpyxl 时：缺失文件/引擎失败必须被捕获为 failed 结果，不崩溃
            case = {"case_id": "excel-missing", "data_file": "d.xlsx"}
            case_path = os.path.join(TMP, "case.json")
            with open(case_path, "w", encoding="utf-8") as f:
                json.dump(case, f)
            out = os.path.join(TMP, "out")
            ns = run_case.build_parser().parse_args(["--case", case_path, "--input-dir", TMP, "--out", out])
            rc = run_case.run(ns)
            self.assertEqual(rc, 2)
            r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
            self.assertEqual(r["status"], "failed")

    def test_multi_intent_task(self):
        rng = np.random.default_rng(24)
        species = ["setosa"] * 18 + ["versicolor"] * 18 + ["virginica"] * 18
        shift = {"setosa": 0.0, "versicolor": 2.0, "virginica": 4.0}
        pl = np.array([shift[sp] + rng.normal(0, 0.3) for sp in species])
        pw = 0.4 * pl + rng.normal(0, 0.2, len(species))
        df = pd.DataFrame({"petal_length_cm": pl.round(2), "petal_width_cm": pw.round(2), "species": species})
        case = {"case_id": "multi-intent", "data_file": "d.csv",
                "task": "Describe the data. Compare petal length across species. "
                        "Examine the relationship between petal length and petal width."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["assumptions"]["design"]["type"], "group_comparison")
        self.assertEqual(r["assumptions"]["design"]["target"], "petal_length_cm")
        subs = r.get("subanalyses", [])
        self.assertEqual([s["type"] for s in subs], ["group_comparison", "correlation"])
        self.assertEqual(r["multiplicity_across_analyses"]["n_tests"], 2)

    def test_numeric_group_not_target(self):
        rng = np.random.default_rng(25)
        cult = [1, 2, 3] * 12
        alcohol = np.concatenate([rng.normal(13, 0.5, 12), rng.normal(12, 0.5, 12), rng.normal(13.5, 0.5, 12)])
        df = pd.DataFrame({"cultivar": cult, "alcohol": alcohol.round(2)})
        case = {"case_id": "numeric-group", "data_file": "d.csv",
                "task": "Compare alcohol content across the three cultivars, checking normality and "
                        "homogeneity of variance. Report effect size and confidence intervals."}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["assumptions"]["design"]["group"], "cultivar")
        self.assertEqual(r["assumptions"]["design"]["target"], "alcohol")
        self.assertNotIn("subanalyses", r)

    def test_regression_contract_aliases_and_parenthesized_predictors(self):
        rng = np.random.default_rng(26)
        n = 60
        x1 = rng.normal(size=n); x2 = rng.normal(size=n); age = rng.uniform(3, 90, n)
        y = 5 + 2 * x1 - x2 + 0.05 * age + rng.normal(0, 0.5, n)
        df = pd.DataFrame({"x1": x1, "x2": x2, "age": age, "age_days": age, "y": y})
        case = {"case_id": "reg-contract", "data_file": "d.csv",
                "task": "Build a regression predicting y from (x1, x2, age_days). "
                        "Report coefficients, R2 and rmse.",
                "output_contract": {"case_id": None, "test_statistic": None, "p_value": None,
                                    "rmse": None, "r2": None, "coefficients": None,
                                    "interpretation": None}}
        rc, r, _ = self._run(case, "d.csv", df)
        self.assertEqual(rc, 0)
        self.assertEqual(r["status"], "complete")
        inf = r["inference"]
        preds = [c for c in inf["predictors"] if c != "const"]
        self.assertEqual(set(preds), {"x1", "x2", "age_days"})
        self.assertNotIn("age", preds)
        self.assertTrue(r["contract_check"]["present"], r["contract_check"])
        self.assertEqual(r["test_statistic"], inf["f_statistic"])
        self.assertEqual(r["p_value"], inf["f_p_value"])
        self.assertEqual(r["rmse"], inf["rmse"])
        self.assertIsNotNone(inf.get("rmse"))
        self.assertIsNotNone(inf.get("aic"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
