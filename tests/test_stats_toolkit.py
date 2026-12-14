#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stats_toolkit 自包含单元测试（仅合成数据，无外部文件依赖）。

运行：
    python -m unittest discover -s tests -v
    或  python tests/test_stats_toolkit.py
"""
import json
import os
import sys
import unittest

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
if REF not in sys.path:
    sys.path.insert(0, REF)
import stats_toolkit as st  # noqa: E402


class TestStatsToolkit(unittest.TestCase):
    def test_sanitize_json(self):
        out = st._sanitize_json({"a": float("nan"), "b": np.float64("inf"), "c": np.int64(3),
                                 "d": [float("-inf"), np.float32(1.5)]})
        self.assertIsNone(out["a"])
        self.assertIsNone(out["b"])
        self.assertEqual(out["c"], 3)
        self.assertIsNone(out["d"][0])
        self.assertAlmostEqual(out["d"][1], 1.5, places=5)

    def test_detect_outliers_with_nan(self):
        s = pd.Series([1.0, 2.0, np.nan, 100.0, 3.0], index=[10, 11, 12, 13, 14])
        d = st.detect_outliers(s, "iqr")
        self.assertEqual(d["n"], 1)
        self.assertEqual(d["indices"], [13])
        self.assertEqual(d["n_missing_skipped"], 1)

    def test_missing_sentinels_and_flags(self):
        df = pd.DataFrame({"x": [1.0, None, None, 4.0, 5.0], "y": [1.0] * 5})
        m = st.detect_missing(df)
        self.assertEqual(m["n_missing_cells"], 2)
        self.assertIn("x", m["flags"]["columns_over_30pct"])
        self.assertTrue(m["flags"]["high_missing_warning"])
        m2 = st.detect_missing(pd.DataFrame({"x": [1.0, 2.0, -999.0, 4.0]}))
        self.assertEqual(m2["numeric_sentinel_candidates"].get("x", {}).get("-999"), 1)

    def test_clean_defaults_flag_only(self):
        df = pd.DataFrame({"g": ["a"] * 5 + ["b"] * 5,
                           "y": [1.0, 2, 3, 4, 99999] + [5, 6, 7, 8, 9]})
        df = pd.concat([df, df.iloc[[0]]], ignore_index=True)
        cleaned, log = st.clean_table(df, outliers_columns=["y"])
        self.assertEqual(len(cleaned), len(df))                       # 默认不删重复
        self.assertIn(99999.0, cleaned["y"].tolist())                 # 默认只标记不修改
        self.assertTrue(any(e["step"] == "duplicates_reported_not_removed" for e in log))
        self.assertTrue(any(e["step"] == "outlier_flag" for e in log))
        cleaned2, log2 = st.clean_table(df, outliers_columns=["y"], outlier_action="winsorize",
                                        drop_exact_duplicates=True)
        self.assertLess(len(cleaned2), len(df))
        self.assertLess(cleaned2["y"].max(), 99999.0)

    def test_normality_small_and_large(self):
        rng = np.random.default_rng(0)
        big = pd.Series(rng.normal(size=6000))
        r = st.normality(big)
        self.assertEqual(r["method"], "D'Agostino K^2")
        self.assertEqual(r["conclusion"], "normal")
        self.assertEqual(st.normality([1.0])["conclusion"], "n_too_small")
        self.assertEqual(st.normality(pd.Series([1, 1, 1, 1, 1, 1, 1, 2, 50, 100]))["conclusion"], "non_normal")

    def test_correlation_auto(self):
        rng = np.random.default_rng(1)
        x = rng.normal(size=200); y = x + rng.normal(scale=0.5, size=200)
        self.assertEqual(st.correlation(x, y, method="auto")["method"], "Pearson")
        xs = np.exp(rng.normal(size=200)); ys = np.exp(rng.normal(size=200)) + 50 * (xs > np.median(xs))
        self.assertEqual(st.correlation(xs, ys, method="auto")["method"], "Spearman")

    def test_rank_biserial_direction(self):
        self.assertGreater(st.rank_biserial([10, 11, 12], [1, 2, 3])["rank_biserial_r"], 0.9)
        self.assertLess(st.rank_biserial([1, 2, 3], [10, 11, 12])["rank_biserial_r"], -0.9)

    def test_zero_variance_effect(self):
        d = st.cohens_d([1, 1, 1], [2, 2, 2])
        self.assertIsNone(d["cohens_d"])
        self.assertIn("note", d)
        dz = st.cohens_dz_paired([1, 1, 1], [1, 1, 1])
        self.assertIsNone(dz["cohens_dz"])

    def test_tests_and_corrections(self):
        rng = np.random.default_rng(2)
        a = rng.normal(10, 1, 30); b = a + rng.normal(1.5, 0.8, 30); c = rng.normal(12, 1, 30)
        self.assertLess(st.paired_ttest(a, b)["p_value"], 0.05)
        self.assertLess(st.wilcoxon(a, b)["p_value"], 0.05)
        self.assertLess(st.friedman_test(a, b, c)["p_value"], 0.05)
        self.assertLess(st.oneway_anova([a, b, c])["p_value"], 0.05)
        tab = np.array([[20, 5], [8, 17]])
        ch = st.chi_square(tab)
        self.assertGreater(ch["statistic"], 0)
        self.assertEqual(ch["test"], "chi-square")
        self.assertLess(st.fisher_exact(tab)["p_value"], 0.05)
        self.assertGreater(st.odds_ratio_with_ci(tab)["odds_ratio"], 0)
        self.assertTrue(0 <= st.cramers_v(tab)["cramers_v"] <= 1)
        adj = st.adjust_pvalues([0.001, 0.02, 0.03, 0.2, 0.5], "holm")["p_adjusted"]
        self.assertEqual(adj, [0.005, 0.08, 0.09, 0.4, 0.5])

    def test_posthoc_tukey_structured(self):
        rng = np.random.default_rng(3)
        groups = [rng.normal(i, 1, 12) for i in range(3)]
        res = st.posthoc_tukey(groups, ["a", "b", "c"])
        self.assertEqual(res["method"], "Tukey HSD")
        self.assertEqual(len(res["pairs"]), 3)
        for pr in res["pairs"]:
            for k in ("group1", "group2", "mean_diff", "p_adjusted", "ci_low", "ci_high", "reject"):
                self.assertIn(k, pr)
            self.assertIn("effect_size", pr)

    def test_linear_regression(self):
        rng = np.random.default_rng(4)
        n = 60
        x1 = rng.uniform(1, 10, n); x2 = rng.uniform(0, 5, n)
        y = 3.0 + 2.0 * x1 - 1.5 * x2 + rng.normal(0, 0.5, n)
        df = pd.DataFrame({"x1": x1, "x2": x2, "y": y})
        res = st.linear_regression(df, "y", ["x1", "x2"])
        self.assertEqual(res["test"], "OLS multiple linear regression")
        self.assertGreater(res["r2"], 0.95)
        coef = {c["term"]: c for c in res["coefficients"]}
        self.assertAlmostEqual(coef["x1"]["coef"], 2.0, delta=0.2)
        self.assertAlmostEqual(coef["x2"]["coef"], -1.5, delta=0.25)
        self.assertAlmostEqual(coef["const"]["coef"], 3.0, delta=0.5)
        for k in ("shapiro", "durbin_watson", "breusch_pagan"):
            self.assertIn(k, res["residual_tests"])
        self.assertEqual(len(res["vif"]), 2)

        # 带分类预测变量
        df["grp"] = np.where(np.arange(n) % 2 == 0, "A", "B")
        res2 = st.linear_regression(df, "y", ["x1", "x2", "grp"])
        self.assertIn("grp", res2["dummy_encoded"])
        self.assertGreaterEqual(len(res2["coefficients"]), 4)

    def test_write_result_strict_json(self):
        path = os.path.join(HERE, "_tmp_result_test.json")
        try:
            st.write_result({"case_id": "t", "x": float("nan"), "y": np.int64(2), "z": float("inf")}, path)
            with open(path, encoding="utf-8") as fh:
                txt = fh.read()
            self.assertNotIn("NaN", txt)
            self.assertNotIn("Infinity", txt)
            obj = json.loads(txt)
            self.assertIsNone(obj["x"])
            self.assertIsNone(obj["z"])
            self.assertEqual(obj["y"], 2)
        finally:
            if os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
