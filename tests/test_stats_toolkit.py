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

    def test_audit_result_flags_misuse(self):
        bad = {"case_id": "bad", "status": "complete",
               "inference": {"test": "Student t", "p_value": 0.01, "alpha": 0.05, "statistic": 2.5},
               "confidence_intervals": {"primary": {"low": -1.0, "high": 0.5}},
               "effect_sizes": {}, "assumptions": {"design": {"n_groups": 3, "type": "group_comparison"}},
               "data_quality": {"missing": {"n_missing_cells": 0}, "duplicates": {"exact_duplicates": 0}},
               "change_log": [], "analysis_sample": {"n_total": 30, "n_used": 30, "n_excluded": 0},
               "contract_check": {"checked": False, "missing": []}}
        a = st.audit_result(bad)
        self.assertEqual(a["overall"], "fail")
        ids = {c["id"] for c in a["checks"] if c["status"] in ("fail", "warn")}
        for need in ("test_design_match", "multiple_comparison_correction", "assumptions_checked",
                     "p_ci_consistency"):
            self.assertIn(need, ids)
        bad_nan = dict(bad); bad_nan["nan_value"] = float("nan")
        a2 = st.audit_result(bad_nan)
        self.assertTrue(any(c["id"] == "json_finite" and c["status"] == "fail" for c in a2["checks"]))

    def test_map_contract_aliases(self):
        res = {"inference": {"test": "Welch t", "p_value": 0.01, "statistic": 3.1, "alpha": 0.05},
               "effect_sizes": {"primary": {"name": "cohens_d", "value": 0.8}},
               "confidence_intervals": {"primary": {"low": 0.1, "high": 0.7, "alpha": 0.05}},
               "analysis_sample": {"n_total": 40, "n_used": 38, "n_excluded": 2},
               "descriptive": {"y": {"n": 38}}, "assumptions": {"normality": {}},
               "change_log": [{"step": "summary"}], "status": "complete", "case_id": "x"}
        mapped = st.map_contract_aliases(res, ["test_used", "p_value", "effect_size", "n_used",
                                               "confidence_interval", "cleaning_log", "not_a_field"])
        self.assertEqual(mapped["test_used"], "Welch t")
        self.assertEqual(mapped["p_value"], 0.01)
        self.assertEqual(mapped["effect_size"], 0.8)
        self.assertEqual(mapped["n_used"], 38)
        self.assertEqual(mapped["confidence_interval"]["low"], 0.1)
        self.assertIn("cleaning_log", mapped)
        self.assertNotIn("not_a_field", mapped)

    def test_render_report_md(self):
        res = {"case_id": "demo", "status": "complete", "interpretation": "组间差异有统计学意义",
               "descriptive": {"y": {"n": 10, "mean": 1.5, "std": 0.2, "median": 1.5, "q1": 1.4, "q3": 1.6,
                                      "min": 1.2, "max": 1.8, "unit": "ng/mL"}},
               "assumptions": {"design": {"type": "group_comparison", "target": "y", "group": "g", "n_groups": 2},
                               "normality": {"a": {"method": "Shapiro-Wilk", "p_value": 0.5, "conclusion": "normal"}},
                               "variance_homogeneity": {"levene": {"statistic": 1.0, "p_value": 0.4, "homogeneous": True}}},
               "inference": {"test": "Welch t", "statistic": 2.0, "df": 18, "p_value": 0.03, "alpha": 0.05,
                             "decision": "significant"},
               "effect_sizes": {"primary": {"name": "cohens_d", "value": 0.7, "direction": "a minus b",
                                            "interpretation": "medium"}},
               "confidence_intervals": {"primary": {"target": "mean diff", "alpha": 0.05, "low": 0.1, "high": 1.2,
                                                    "meaning": "参数估计区间"}},
               "sensitivity_analysis": {"variants": [{"name": "primary", "n_used": 10, "statistic": 2.0,
                                                       "p_value": 0.03, "effect_value": 0.7,
                                                       "conclusion": "significant"}],
                                        "robust": True, "note": ""},
               "consistency_checks": {"overall": "pass", "n_pass": 1, "n_warn": 0, "n_fail": 0,
                                      "checks": [{"id": "c", "description": "检查", "status": "pass", "detail": ""}]},
               "evidence": [{"claim": "p=0.03", "source": "result.json", "location": "inference"}],
               "warnings": ["w1"], "needs_human_review": ["r1"]}
        md = st.render_report_md(res)
        for sec in ("# 统计分析报告：demo", "## 1. 结论摘要", "## 2. 数据质量与清洗", "## 3. 描述统计",
                    "## 4. 假设检验", "## 5. 推断结果", "## 6. 效应量与置信区间", "## 7. 敏感性分析",
                    "## 9. 一致性自审", "## 11. 证据定位", "## 警告", "## 需要人工确认"):
            self.assertIn(sec, md)
        self.assertIn("Welch t", md)
        self.assertIn("cohens_d", md)
        self.assertIn("参数估计区间", md)
        self.assertIn("敏感性分析", md)
        self.assertIn("## 11. 证据定位", md)

    def test_data_dictionary_and_outlier_summary(self):
        rng = np.random.default_rng(21)
        df = pd.DataFrame({"g": ["a", "b"] * 20 + ["a"], "x": list(rng.normal(size=40)) + [50.0],
                           "note": ["ok"] * 41})
        dd = st.data_dictionary(df, units={"x": "ng/mL"})
        self.assertEqual(dd["x"]["role"], "numeric")
        self.assertEqual(dd["x"]["unit"], "ng/mL")
        self.assertEqual(dd["g"]["role"], "categorical")
        self.assertIn("top_values", dd["g"])
        self.assertEqual(dd["x"]["n_missing"], 0)
        o = st.outlier_summary(df)
        self.assertIn("x", o)
        self.assertGreaterEqual(o["x"]["n"], 1)
        self.assertNotIn("g", o)

    def test_map_contract_aliases_fuzzy(self):
        res = {"case_id": "c", "status": "complete",
               "inference": {"test": "Welch t", "statistic": 3.2, "p_value": 0.01, "alpha": 0.05},
               "assumptions": {"normality": {"a": {"p_value": 0.5}}, "variance_homogeneity": {"levene": {}}},
               "descriptive": {"x": {"n": 10}}, "data_quality": {"missing": {"n_missing_cells": 1},
                                                                "duplicates": {"exact_duplicates": 0},
                                                                "outliers": {}},
               "change_log": [{"step": "summary"}], "charts": ["a.png"],
               "charts_detail": [{"file": "a.png"}], "input": {"raw_snapshot": "out/raw_snapshot.csv"},
               "reproducibility": {"cleaned_data_path": "out/cleaned_data.csv"},
               "data_dictionary": {"x": {"dtype": "float64"}},
               "effect_sizes": {"primary": {"name": "cohens_d", "value": 0.6}},
               "confidence_intervals": {"primary": {"low": 0.1, "high": 0.9}},
               "interpretation": "差异显著", "analysis_sample": {"n_total": 20, "n_used": 18, "n_excluded": 2}}
        mapped = st.map_contract_aliases(res, [
            "statistical_test_used", "p_value", "descriptive_statistics", "missing_summary",
            "chart_rationale", "raw_snapshot_path", "cleaned_data_path", "data_dictionary",
            "practical_interpretation", "sample_size", "zzz_unmappable_metric"])
        self.assertEqual(mapped["statistical_test_used"], "Welch t")
        self.assertEqual(mapped["p_value"], 0.01)
        self.assertEqual(mapped["descriptive_statistics"], {"x": {"n": 10}})
        self.assertEqual(mapped["missing_summary"], {"n_missing_cells": 1})
        self.assertEqual(mapped["chart_rationale"], [{"file": "a.png"}])
        self.assertEqual(mapped["raw_snapshot_path"], "out/raw_snapshot.csv")
        self.assertEqual(mapped["cleaned_data_path"], "out/cleaned_data.csv")
        self.assertIn("x", mapped["data_dictionary"])
        self.assertEqual(mapped["practical_interpretation"], "差异显著")
        self.assertEqual(mapped["sample_size"], 18)
        self.assertNotIn("zzz_unmappable_metric", mapped)

    def test_detect_language(self):
        self.assertEqual(st.detect_language("Compare groups and report p values."), "en")
        self.assertEqual(st.detect_language("比较三组之间的差异并报告 p 值"), "zh")
        self.assertEqual(st.detect_language(""), "zh")

    def test_audit_new_checks(self):
        base = {"case_id": "c", "status": "complete",
                "assumptions": {"design": {"type": "descriptive"},
                                "expected_frequencies": {"min_expected": 5}},
                "inference": {"test": "descriptive statistics (no inferential test)"},
                "effect_sizes": {}, "confidence_intervals": {}, "data_quality": {},
                "change_log": [], "analysis_sample": {"n_total": 10, "n_used": 10, "n_excluded": 0},
                "contract_check": {"checked": False, "missing": []},
                "interpretation": "summary text"}
        a = st.audit_result(base)
        self.assertNotEqual(a["overall"], "fail")
        bad_eff = dict(base)
        bad_eff["assumptions"] = {"design": {"type": "group_comparison", "n_groups": 3}}
        bad_eff["inference"] = {"test": "one-way ANOVA", "p_value": 0.01, "alpha": 0.05,
                                "posthoc": {"method": "Tukey HSD", "pairs": [{"group1": "a", "group2": "b",
                                                                               "p_raw": 0.4, "p_adjusted": 0.2}]}}
        bad_eff["effect_sizes"] = {"primary": {"name": "omega_squared", "value": 1.4}}
        a2 = st.audit_result(bad_eff)
        ids = {c["id"]: c["status"] for c in a2["checks"]}
        self.assertEqual(ids.get("effect_size_range"), "fail")
        self.assertEqual(ids.get("posthoc_p_consistent"), "warn")

    def test_regression_enhancements(self):
        rng = np.random.default_rng(31)
        n = 80
        x1 = rng.normal(size=n); x2 = rng.normal(size=n)
        y = 1 + 2 * x1 - x2 + 0.5 * x1 * x2 + rng.normal(0, 0.3, n)
        df = pd.DataFrame({"x1": x1, "x2": x2, "y": y})
        inf = st.linear_regression(df, "y", ["x1", "x2"], interactions=["x1*x2"])
        self.assertIn("robust_hc3", inf)
        self.assertEqual(inf["interaction_terms"], ["x1:x2"])
        self.assertGreater(inf["condition_number"], 1)
        self.assertIn("cooks_d_max", inf["influence"])
        self.assertTrue(all("std_coef" in c for c in inf["coefficients"]))
        terms = [c["term"] for c in inf["coefficients"]]
        self.assertIn("x1:x2", terms)
        hc3_terms = [c["term"] for c in inf["robust_hc3"]["coefficients"]]
        self.assertEqual(hc3_terms, terms)

    def test_render_report_md_en(self):
        res = {"case_id": "en-demo", "status": "complete", "language": "en",
               "interpretation": "At alpha=0.05 the difference is significant.",
               "inference": {"test": "Welch t", "statistic": 2.0, "df": 18, "p_value": 0.03,
                             "decision": "significant", "alpha": 0.05},
               "effect_sizes": {"primary": {"name": "cohens_d", "value": 0.7, "direction": "a minus b",
                                            "interpretation": "medium"}},
               "confidence_intervals": {"primary": {"target": "mean diff", "alpha": 0.05, "low": 0.1, "high": 1.2}},
               "assumptions": {"design": {"type": "group_comparison", "target": "y", "group": "g", "n_groups": 2}},
               "data_quality": {"missing": {"n_records": 10, "n_missing_cells": 0},
                                "duplicates": {"exact_duplicates": 0}},
               "charts_detail": [{"file": "a.png", "chart_type": "bar", "purpose": "counts", "why_this_chart": "balance"}],
               "consistency_checks": {"overall": "pass", "n_pass": 1, "n_warn": 0, "n_fail": 0,
                                      "checks": [{"id": "test_reported", "description": "x", "status": "pass"}]},
               "evidence": [{"claim": "p=0.03", "source": "result.json", "location": "inference"}],
               "reproducibility": {"seed": 0, "python": "3.12", "script_path": "out/reproduce.py"},
               "warnings": ["w"]}
        md = st.render_report_md(res)
        for sec in ("# Statistical Analysis Report: en-demo", "## 1. Executive summary",
                    "## 5. Inferential results", "## 9. Charts and rationale",
                    "## 10. Consistency self-audit", "## 11. Evidence", "## Warnings",
                    "## Reproducibility"):
            self.assertIn(sec, md)
        self.assertIn("test reported", md)

    def test_plot_functions(self):
        rng = np.random.default_rng(9)
        df = pd.DataFrame({"a": rng.normal(size=40), "b": rng.normal(size=40), "g": ["x"] * 20 + ["y"] * 20})
        files = [os.path.join(HERE, "_tmp_corr.png"), os.path.join(HERE, "_tmp_counts.png"),
                 os.path.join(HERE, "_tmp_resid.png")]
        try:
            st.save_correlation_matrix(df, cols=["a", "b"], out_path=files[0])
            st.save_group_counts(df["g"], "g", files[1])
            st.save_residual_plots(rng.normal(size=40), rng.normal(size=40), files[2])
            for f in files:
                self.assertTrue(os.path.exists(f))
                self.assertGreater(os.path.getsize(f), 1000)
        finally:
            for f in files:
                if os.path.exists(f):
                    os.remove(f)


if __name__ == "__main__":
    unittest.main(verbosity=2)
