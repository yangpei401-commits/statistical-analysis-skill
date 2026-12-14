#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""由 toy_groups.csv 生成示例 SQLite 数据库（toy.sqlite），用于演示数据库字段/单位处理。

用法：
    python examples/make_sqlite_example.py --out out/toy.sqlite
（toy_groups.csv 为合成玩具数据；仅用于示意，非正式案例结果。）
"""
import argparse
import os
import sqlite3

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join(HERE, "toy_groups.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "toy.sqlite"))
    args = ap.parse_args()
    df = pd.read_csv(args.csv)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if os.path.exists(args.out):
        os.remove(args.out)
    con = sqlite3.connect(args.out)
    con.execute(
        "CREATE TABLE measurements ("
        "id INTEGER PRIMARY KEY, "
        "group_name TEXT NOT NULL, "
        "biomarker_ng_ml REAL, "
        "unit TEXT DEFAULT 'ng/mL')")
    for i, r in df.iterrows():
        con.execute("INSERT INTO measurements (id, group_name, biomarker_ng_ml) VALUES (?,?,?)",
                    (int(i) + 1, str(r["group"]), None if pd.isna(r["biomarker_ng_ml"]) else float(r["biomarker_ng_ml"])))
    con.commit()
    con.close()
    print("wrote", args.out, "rows:", len(df))


if __name__ == "__main__":
    main()
