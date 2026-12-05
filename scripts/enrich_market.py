#!/usr/bin/env python3
"""给最终样本补公司类型、公司归并、规模档。

读 `market/sampled_final/all.jsonl`，输出：
  market/sampled_final/all_enriched.jsonl
  market/sampled_final/summary_enriched.json

类型是启发式，不是工商登记：按公司名/行业/规模粗分，未知标 unknown。
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

import market_common as mc

FOREIGN = (
    "amazon", "aws", "adci", "asspl", "adsipl", "audible", "microsoft", "nvidia",
    "intel", "sap", "ibm", "schneider", "施耐德", "bosch", "博世", "siemens", "西门子",
    "honeywell", "霍尼韦尔", "ericsson", "爱立信", "nokia", "诺基亚", "qualcomm", "高通",
    "samsung", "三星", "oracle", "cisco", "思科", "accenture", "埃森哲", "deloitte", "德勤",
    "pwc", "kpmg", "mckinsey", "麦肯锡", "bcg", "bain", "nielseniq", "niq",
    "kantar", "凯度", "gfk", "ipsos", "益普索", "shopee", "grab", "canva",
    "unity", "criteo", "applovin", "moloco", "appier", "外企德科", "德科",
)
SOE_RESEARCH = (
    "中国", "中电", "中科", "中科院", "国家", "电信", "移动", "联通", "电网",
    "研究院", "研究所", "大学", "航天", "中船", "中核", "中铁", "中交", "中建",
    "中化", "中粮", "银行", "保险", "证券", "中金", "中信", "中芯国际",
)
BIG_INTERNET = (
    "字节", "bytedance", "tiktok", "阿里", "alibaba", "腾讯", "tencent", "百度",
    "baidu", "美团", "meituan", "京东", "jd", "拼多多", "pdd", "快手", "kuaishou",
    "小红书", "xiaohongshu", "滴滴", "didi", "网易", "netease", "shein", "得物",
    "携程", "ctrip", "bilibili", "哔哩哔哩",
)
CANON = [
    (("amazon", "aws", "adci", "asspl", "adsipl", "audible"), "Amazon"),
    (("字节", "bytedance", "tiktok"), "字节跳动"),
    (("华为", "huawei"), "华为"),
    (("美团", "meituan"), "美团"),
    (("nielseniq", "niq"), "NielsenIQ"),
    (("kantar", "凯度"), "Kantar"),
    (("gfk",), "GfK"),
    (("阿里", "alibaba"), "阿里巴巴"),
    (("腾讯", "tencent"), "腾讯"),
    (("百度", "baidu"), "百度"),
    (("京东", "jd"), "京东"),
    (("拼多多", "pdd"), "拼多多"),
    (("快手", "kuaishou"), "快手"),
    (("小红书", "xiaohongshu"), "小红书"),
    (("滴滴", "didi"), "滴滴"),
    (("网易", "netease"), "网易"),
    (("shein",), "SHEIN"),
]


def canonical(company: str) -> str:
    low = (company or "").lower()
    for keys, name in CANON:
        if any(k in low for k in keys):
            return name
    return company or "unknown"


def company_type(company: str, industry: str, scale: str) -> str:
    low = f"{company or ''} {industry or ''}".lower()
    if any(k in low for k in FOREIGN):
        return "外企"
    if any(k in low for k in SOE_RESEARCH):
        return "国企/科研"
    if any(k in low for k in BIG_INTERNET):
        return "民营互联网"
    if scale in ("0-20人", "20-99人", "100-499人"):
        return "创业/中小"
    if scale:
        return "民营"
    return "unknown"


def size_bucket(scale: str) -> str:
    if scale == "10000人以上":
        return "大"
    if scale in ("1000-9999人", "500-999人"):
        return "中"
    if scale in ("100-499人", "20-99人", "0-20人"):
        return "小"
    return "unknown"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="market/sampled_final/all.jsonl")
    ap.add_argument("--out", default="market/sampled_final")
    args = ap.parse_args()

    rows = mc.read_jsonl(args.input)
    for row in rows:
        row["company_canonical"] = canonical(row.get("company"))
        row["company_type"] = company_type(row.get("company"), row.get("company_industry"),
                                           row.get("company_scale"))
        row["size_bucket"] = size_bucket(row.get("company_scale"))

    out_dir = Path(args.out)
    mc.write_jsonl(out_dir / "all_enriched.jsonl", rows)

    summary = {
        "total": len(rows),
        "companies_canonical": len({r["company_canonical"] for r in rows}),
        "by_type": dict(Counter(r["company_type"] for r in rows).most_common()),
        "by_size": dict(Counter(r["size_bucket"] for r in rows).most_common()),
        "by_canonical_top": dict(Counter(r["company_canonical"] for r in rows).most_common(20)),
    }
    mc.write_json(out_dir / "summary_enriched.json", summary)

    print(f"rows={len(rows)} canonical_companies={summary['companies_canonical']}")
    print("types:", summary["by_type"])
    print("sizes:", summary["by_size"])
    print("top companies:", summary["by_canonical_top"])


if __name__ == "__main__":
    main()
