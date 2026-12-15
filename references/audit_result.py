#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对已有 result.json 做统计一致性自审（交付前门禁）。

用法：
    python references/audit_result.py out/result.json
    python references/audit_result.py out/result.json --write     # 把 consistency_checks 回写到 result.json
    python references/audit_result.py out/result.json --json      # 以 JSON 输出完整审计结果

退出码：overall=fail 时为 1，否则为 0（便于在流水线里当作门禁）。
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
    ap = argparse.ArgumentParser(description="result.json 一致性自审")
    ap.add_argument("result_json", help="result.json 路径")
    ap.add_argument("--write", action="store_true", help="把 consistency_checks 回写到 result.json")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出审计结果")
    args = ap.parse_args(argv)
    with open(args.result_json, encoding="utf-8") as f:
        result = json.load(f)
    audit = st.audit_result(result)
    if args.write:
        result["consistency_checks"] = audit
        st.write_result(result, args.result_json)
    if args.json:
        print(json.dumps(audit, ensure_ascii=False, indent=2))
    else:
        print(f"overall={audit['overall']} pass={audit['n_pass']} warn={audit['n_warn']} fail={audit['n_fail']}")
        for c in audit["checks"]:
            extra = f" — {c['detail']}" if c.get("detail") else ""
            print(f"[{c['status']:4s}] {c['id']}: {c['description']}{extra}")
    return 0 if audit["overall"] != "fail" else 1


if __name__ == "__main__":
    sys.exit(main())
