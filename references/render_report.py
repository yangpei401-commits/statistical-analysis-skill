#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 result.json 生成人类可读的 Markdown 统计分析报告（report.md）。

用法：
    python references/render_report.py out/result.json
    python references/render_report.py out/result.json --out out/report.md
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import stats_toolkit as st  # noqa: E402


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="result.json → report.md")
    ap.add_argument("result_json", help="result.json 路径")
    ap.add_argument("--out", default=None, help="输出 Markdown 路径（默认同目录 report.md）")
    args = ap.parse_args(argv)
    with open(args.result_json, encoding="utf-8") as f:
        result = json.load(f)
    md = st.render_report_md(result)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(args.result_json)), "report.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    print(json.dumps({"report": out, "chars": len(md)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
