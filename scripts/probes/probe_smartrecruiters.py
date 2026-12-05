#!/usr/bin/env python3
"""SmartRecruiters 最小适配器探针。

只做一件事：拉公开 API 的职位列表（可选详情），归一化、去重、统计，写到临时目录。
**不接 backend，不写 data/，不做调度。** 用途是验证「一个适配器覆盖多家公司」这条链路。

用法：
  python3 scripts/probes/probe_smartrecruiters.py --companies NielsenIQ --limit 100 --details
  python3 scripts/probes/probe_smartrecruiters.py --companies NielsenIQ,Visa --limit 20 --out /tmp/x.json

代理默认 http://127.0.0.1:8118，可用 ARGUS_PROXY 覆盖。
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.smartrecruiters.com/v1/companies/{company}/postings"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36")
DEFAULT_PROXY = os.environ.get("ARGUS_PROXY", "http://127.0.0.1:8118")
CN_COUNTRIES = {"cn", "china"}
CN_CITIES = {"北京", "上海", "深圳", "杭州", "广州", "成都", "南京", "武汉", "苏州", "西安"}


def fetch_json(url: str, proxy: str) -> dict:
    env = dict(os.environ)
    env.pop("ALL_PROXY", None)
    env.pop("all_proxy", None)
    cmd = ["curl", "-x", proxy, "-sSL", "--max-time", "45",
           "-A", UA, "-H", "Accept: application/json", url]
    out = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or f"curl exit {out.returncode}").strip()[:200])
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"not JSON: {out.stdout[:120]}") from exc


def list_postings(company: str, limit: int, proxy: str) -> dict:
    return fetch_json(API.format(company=company) + f"?limit={limit}", proxy)


def get_detail(company: str, posting_id: str, proxy: str) -> dict:
    return fetch_json(API.format(company=company) + f"/{posting_id}", proxy)


def posting_url(company: str, item: dict) -> str:
    return item.get("postingUrl") or f"https://jobs.smartrecruiters.com/{company}/{item.get('id')}"


def normalize(company: str, item: dict, detail: dict | None = None) -> dict:
    loc = item.get("location") or {}
    sections = ((detail or {}).get("jobAd") or {}).get("sections") or {}
    return {
        "source": "smartrecruiters",
        "company": company,
        "source_id": item.get("id"),
        "ref": item.get("refNumber"),
        "title": item.get("name"),
        "city": loc.get("city"),
        "region": loc.get("region"),
        "country": loc.get("country"),
        "remote": loc.get("remote"),
        "released_at": item.get("releasedDate"),
        "function": item.get("function"),
        "experience": item.get("experienceLevel"),
        "employment": item.get("typeOfEmployment"),
        "url": posting_url(company, item),
        "jd": {k: (v.get("text") if isinstance(v, dict) else None) for k, v in sections.items()} or None,
        "collected_at": datetime.now(timezone.utc).isoformat(),
    }


def is_china(row: dict) -> bool:
    if (row.get("country") or "").lower() in CN_COUNTRIES:
        return True
    return any(city in (row.get("city") or "") for city in CN_CITIES)


def field_rate(rows: list[dict], keys: list[str]) -> dict:
    total = len(rows) or 1
    return {k: round(sum(1 for r in rows if r.get(k)) / total, 3) for k in keys}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--companies", default="NielsenIQ", help="逗号分隔的 SmartRecruiters 公司标识")
    ap.add_argument("--limit", type=int, default=100)
    ap.add_argument("--details", action="store_true", help="为中国岗位拉详情 JD")
    ap.add_argument("--out", default="/tmp/argus_pool/smartrecruiters.json")
    ap.add_argument("--proxy", default=DEFAULT_PROXY)
    args = ap.parse_args()

    rows = []
    for company in [c.strip() for c in args.companies.split(",") if c.strip()]:
        try:
            data = list_postings(company, args.limit, args.proxy)
        except Exception as exc:
            print(f"[{company}] list failed: {exc}", file=sys.stderr)
            continue
        items = data.get("content") or []
        print(f"[{company}] total={data.get('totalFound')} fetched={len(items)}")
        for item in items:
            row = normalize(company, item)
            if args.details and is_china(row):
                try:
                    row = normalize(company, item, get_detail(company, item.get("id"), args.proxy))
                except Exception as exc:
                    print(f"  detail {item.get('id')} failed: {exc}", file=sys.stderr)
            rows.append(row)

    seen, unique = set(), []
    for row in rows:
        key = (row["company"], row["source_id"])
        if key not in seen:
            seen.add(key)
            unique.append(row)

    china = [r for r in unique if is_china(r)]
    keys = ["title", "city", "country", "released_at", "function", "experience", "employment", "url"]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "companies": [c.strip() for c in args.companies.split(",") if c.strip()],
        "total": len(unique),
        "china": len(china),
        "field_rate": field_rate(unique, keys),
        "jobs": unique,
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"\nrows={len(unique)} china={len(china)} -> {args.out}")
    print("field_rate:", payload["field_rate"])
    for row in china[:5]:
        print(f"  cn: {row['title']} | {row['city']} | {row['released_at']}")
    if args.details and china:
        print("  jd sections:", list((china[0].get("jd") or {}).keys()))


if __name__ == "__main__":
    main()
