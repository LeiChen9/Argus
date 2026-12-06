#!/usr/bin/env python3
"""按 docs/market/market_plan.md 的规则做分层采样。

规则：
  - 方向配额按过滤后的市场占比给（带下限），不再每个方向平均 40
  - 每个方向内按城市档分层（一线 / 二线 / 三线 / 海外）
  - 单公司 × 单方向、单公司总量、单方向总量有上限
  - 过滤校招 / 实习 / 兼职 / 外包 / 匿名公司
  - 同公司相近标题去重

输出：
  market/sampled/all.jsonl
  market/sampled/summary.json
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import market_common as mc

CITY_TIER = {
    "北京": "一线", "上海": "一线", "深圳": "一线", "广州": "一线",
    "杭州": "二线", "成都": "二线", "武汉": "二线", "南京": "二线", "西安": "二线",
    "苏州": "二线", "长沙": "二线", "合肥": "二线", "郑州": "二线", "天津": "二线",
    "重庆": "二线", "青岛": "二线", "宁波": "二线", "厦门": "二线", "济南": "二线",
    "福州": "二线", "大连": "二线", "沈阳": "二线",
    "无锡": "三线", "东莞": "三线", "佛山": "三线", "温州": "三线", "常州": "三线",
    "嘉兴": "三线", "绍兴": "三线", "台州": "三线", "金华": "三线", "泉州": "三线",
    "烟台": "三线", "洛阳": "三线", "徐州": "三线",
}
TIER_ORDER = ["一线", "二线", "三线", "海外", "unknown"]
TIER_WEIGHT = {"一线": 5, "二线": 3, "三线": 2, "海外": 1, "unknown": 1}
EXCLUDE_PATTERNS = ("校招", "应届", "实习", "兼职", "外包", "派遣",
                    "某大型", "某中型", "某知名", "某互联网", "某公司", "某上市",
                    "路测", "测试员", "测试工程师", "安全员", "数据采集", "录制",
                    "标注", "讲师", "教研", "城市合伙人", "电商运营", "售前",
                    "某人工智能", "某科技")


def norm_title(text: str) -> str:
    text = (text or "").lower().strip()
    text = re.split(r"\s*[-—|（(]", text)[0]
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", text)
    return text or "untitled"


def city_tier(row: dict) -> str:
    text = f"{row.get('city') or ''} {row.get('location') or ''}"
    for city, tier in CITY_TIER.items():
        if city in text:
            return tier
    upper = text.upper()
    if any(x in upper for x in ("US", "USA", "IN,", "INDIA", "GB", "UK", "LONDON", "YORK", "REMOTE")):
        return "海外"
    return "unknown"


def excluded(row: dict) -> bool:
    text = f"{row.get('title') or ''} {row.get('company') or ''} {row.get('experience') or ''}"
    return any(pattern in text for pattern in EXCLUDE_PATTERNS)


def stat(subset: list[dict]) -> dict:
    comps = Counter(r.get("company") or "unknown" for r in subset)
    top, n = comps.most_common(1)[0] if comps else ("", 0)
    return {
        "total": len(subset),
        "companies": len(comps),
        "top_company": top,
        "top_share": round(n / len(subset), 3) if subset else 0.0,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="market/classified/all.jsonl")
    ap.add_argument("--out", default="market/sampled")
    ap.add_argument("--total", type=int, default=300)
    ap.add_argument("--min-per-direction", type=int, default=10)
    ap.add_argument("--per-company-direction", type=int, default=8)
    ap.add_argument("--per-company", type=int, default=30)
    args = ap.parse_args()

    all_rows = mc.read_jsonl(args.input)
    rows = [r for r in all_rows if r.get("relevant") and r.get("primary_direction") and not excluded(r)]

    counts = Counter(r["primary_direction"] for r in rows)
    total_count = sum(counts.values()) or 1
    quotas = {
        d: max(args.min_per_direction, round(args.total * n / total_count))
        for d, n in counts.items()
    }

    by_dir: dict[str, dict[str, dict[str, list[dict]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list)))
    for r in rows:
        tier = city_tier(r)
        by_dir[r["primary_direction"]][tier][r.get("company") or "unknown"].append(r)

    selected: list[dict] = []
    per_cd: Counter = Counter()
    per_company: Counter = Counter()
    per_dir: Counter = Counter()
    per_dir_tier: Counter = Counter()
    seen: set[tuple[str, str]] = set()
    idx: dict[tuple[str, str, str], int] = {}

    queues: dict[tuple[str, str, str], list[dict]] = {}
    for direction, tiers in by_dir.items():
        for tier, companies in tiers.items():
            for company, items in companies.items():
                ordered, titles = [], set()
                for r in sorted(items, key=lambda x: (x.get("location") or "", x.get("title") or "")):
                    key = norm_title(r.get("title"))
                    if key in titles:
                        continue
                    titles.add(key)
                    ordered.append(r)
                queues[(direction, tier, company)] = ordered
                idx[(direction, tier, company)] = 0

    tier_quota: dict[str, dict[str, int]] = {}
    for direction, tiers in by_dir.items():
        present = [t for t in TIER_ORDER if tiers.get(t)]
        weight_sum = sum(TIER_WEIGHT[t] for t in present) or 1
        remaining = max(0, quotas[direction] - len(present))
        tier_quota[direction] = {
            t: 1 + round(remaining * TIER_WEIGHT[t] / weight_sum) for t in present
        }

    def take(direction: str, tier: str, company: str) -> bool:
        if per_dir[direction] >= quotas[direction]:
            return False
        if per_dir_tier[(direction, tier)] >= tier_quota[direction][tier]:
            return False
        if per_cd[(direction, company)] >= args.per_company_direction:
            return False
        if per_company[company] >= args.per_company:
            return False
        queue = queues[(direction, tier, company)]
        while idx[(direction, tier, company)] < len(queue):
            row = queue[idx[(direction, tier, company)]]
            idx[(direction, tier, company)] += 1
            key = (company, norm_title(row.get("title")))
            if key in seen:
                continue
            seen.add(key)
            selected.append({**row, "sampled": True, "city_tier": tier})
            per_cd[(direction, company)] += 1
            per_company[company] += 1
            per_dir[direction] += 1
            per_dir_tier[(direction, tier)] += 1
            return True
        return False

    # 覆盖：每个方向 / 城市档 / 公司先取 1 条，保证低分辨率覆盖。
    for direction, tiers in by_dir.items():
        for tier in [t for t in TIER_ORDER if tiers.get(t)]:
            for company in tiers[tier]:
                take(direction, tier, company)

    # 填充：方向 × 城市档 × 公司轮转，直到配额。
    progress = True
    while progress:
        progress = False
        for direction, tiers in by_dir.items():
            for tier in [t for t in TIER_ORDER if tiers.get(t)]:
                for company in tiers[tier]:
                    if take(direction, tier, company):
                        progress = True

    out_dir = Path(args.out)
    mc.write_jsonl(out_dir / "all.jsonl", selected)

    by_dir_summary = {}
    for direction in sorted(by_dir):
        before = [r for r in rows if r["primary_direction"] == direction]
        after = [r for r in selected if r["primary_direction"] == direction]
        tiers = Counter(r["city_tier"] for r in after)
        by_dir_summary[direction] = {
            "quota": quotas[direction],
            "before": stat(before),
            "after": stat(after),
            "tiers": dict(tiers),
        }

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "params": {
            "total": args.total,
            "min_per_direction": args.min_per_direction,
            "per_company_direction": args.per_company_direction,
            "per_company": args.per_company,
        },
        "raw": len(all_rows),
        "filtered": len(rows),
        "sampled": len(selected),
        "excluded_campus_or_outsourcing": sum(
            1 for r in all_rows if r.get("relevant") and excluded(r)),
        "by_direction": by_dir_summary,
        "by_city_tier": dict(Counter(r["city_tier"] for r in selected).most_common()),
        "by_scale": dict(Counter(r.get("company_scale") or "unknown" for r in selected).most_common()),
        "by_company": dict(Counter(r.get("company") or "unknown" for r in selected).most_common(30)),
    }
    mc.write_json(out_dir / "summary.json", summary)

    print(f"raw={len(all_rows)} filtered={len(rows)} sampled={len(selected)} "
          f"excluded_campus/outsourcing={summary['excluded_campus_or_outsourcing']}")
    for direction, s in by_dir_summary.items():
        a = s["after"]
        print(f"{direction:14} quota={s['quota']:3} got={a['total']:3} "
              f"companies={a['companies']:3} top={a['top_share']:.0%} tiers={s['tiers']}")
    print("city tiers:", summary["by_city_tier"])
    print("scales:", summary["by_scale"])


if __name__ == "__main__":
    main()
