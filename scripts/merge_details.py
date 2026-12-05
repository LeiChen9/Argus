#!/usr/bin/env python3
"""把 BOSS 详情 JD 合并回样本，生成分类输入。

读：
  market/sampled/all.jsonl
  market/details/boss.jsonl

写：
  market/sampled/all_with_jd.jsonl
  market/classified_input/sample.jsonl

用法：
  python3 scripts/merge_details.py
"""

from __future__ import annotations

import argparse
from pathlib import Path

import market_common as mc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="market/sampled/all.jsonl")
    ap.add_argument("--details", default="market/details/boss.jsonl")
    ap.add_argument("--out-sample", default="market/sampled/all_with_jd.jsonl")
    ap.add_argument("--out-classified", default="market/classified_input/sample.jsonl")
    args = ap.parse_args()

    sample = mc.read_jsonl(args.sample)
    details = {str(row.get("source_id")): row for row in mc.read_jsonl(args.details)}

    with_jd = 0
    for row in sample:
        detail = details.get(str(row.get("source_id")))
        if detail:
            row["description"] = detail.get("description") or ""
            row["requirement"] = detail.get("requirement") or ""
            row["has_jd"] = True
            with_jd += 1
        else:
            row["has_jd"] = False

    mc.write_jsonl(args.out_sample, sample)
    mc.write_jsonl(args.out_classified, sample)
    print(f"sample={len(sample)} with_jd={with_jd} -> {args.out_sample}, {args.out_classified}")


if __name__ == "__main__":
    main()
