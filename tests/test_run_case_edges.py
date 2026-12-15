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
        self.assertTrue(any("任务文本" in x for x in r["needs_human_review"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
