#!/usr/bin/env python3
"""离线岗位池采集器（原型）。

已接 4 个已确认可直连的源：
  - meituan          美团招聘 getJobList（无登录）
  - bytedance        字节 jobs search/job/posts（无签名，带 Portal-* 头）
  - smartrecruiters  NielsenIQ / SmartRecruiters 公开 API
  - amazon           Amazon Jobs search.json

输出到 `market/`（已 gitignore）：
  market/raw/<source>/<keyword>_p<page>.json
  market/normalized/<source>.jsonl
  market/manifest.json

只读公开接口、限速、默认只跑 2 页。用法：
  python3 scripts/collect_market.py --sources meituan,bytedance,smartrecruiters,amazon \
      --pages 2 --page-size 20
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import market_common as mc

DEFAULT_PROXY = mc.DEFAULT_PROXY
DEFAULT_KEYWORD = {
    "meituan": "数据分析",
    "bytedance": "数据分析",
    "smartrecruiters": "data",
    "amazon": "data",
}
SUPPORTED = ("meituan", "bytedance", "smartrecruiters", "amazon")

now = mc.now
slug = mc.slug
fetch_json = mc.fetch_json
save_raw = mc.save_raw
load_seen = mc.load_ids
append_jobs = mc.append_jobs


def match(text: str, keyword: str) -> bool:
    return not keyword or keyword.lower() in (text or "").lower()


# ── 归一化 ────────────────────────────────────────────────────────────────

def norm_meituan(item: dict) -> dict:
    cities = "·".join(c.get("name", "") for c in (item.get("cityList") or []) if c.get("name"))
    jid = str(item.get("jobUnionId") or "")
    return {
        "source": "meituan",
        "source_id": jid,
        "company": item.get("projectName") or "美团",
        "title": item.get("name") or "",
        "location": cities,
        "description": item.get("jobDuty") or "",
        "requirement": item.get("jobRequirement") or "",
        "category": item.get("jobFamily") or "",
        "published_at": item.get("firstPostTime") or item.get("refreshTime") or "",
        "url": f"https://zhaopin.meituan.com/web/position?jobUnionId={jid}",
        "collected_at": now(),
    }


def norm_bytedance(item: dict) -> dict:
    city = (item.get("city_info") or {}).get("name") or ""
    if not city:
        city = "·".join(c.get("name", "") for c in (item.get("city_list") or []) if c.get("name"))
    category = (item.get("job_category") or {}).get("name") or ""
    jid = str(item.get("id") or "")
    return {
        "source": "bytedance",
        "source_id": jid,
        "company": "字节跳动",
        "title": item.get("title") or "",
        "location": city,
        "description": item.get("description") or "",
        "requirement": item.get("requirement") or "",
        "category": category,
        "published_at": item.get("publish_time") or "",
        "url": f"https://jobs.bytedance.com/experienced/position/{jid}",
        "collected_at": now(),
    }


def norm_smartrecruiters(item: dict) -> dict:
    loc = item.get("location") or {}
    location = ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
    func = item.get("function") or {}
    return {
        "source": "smartrecruiters",
        "source_id": str(item.get("id") or ""),
        "company": "NielsenIQ",
        "title": item.get("name") or "",
        "location": location,
        "description": "",
        "requirement": "",
        "category": func.get("label") if isinstance(func, dict) else str(func or ""),
        "published_at": item.get("releasedDate") or "",
        "url": item.get("postingUrl") or item.get("applyUrl") or "",
        "collected_at": now(),
    }


def norm_amazon(item: dict) -> dict:
    url = item.get("url_next_step") or ("https://www.amazon.jobs" + (item.get("job_path") or ""))
    req = "\n\n".join(x for x in (item.get("basic_qualifications"), item.get("preferred_qualifications")) if x)
    return {
        "source": "amazon",
        "source_id": str(item.get("id") or ""),
        "company": item.get("company_name") or "Amazon",
        "title": item.get("title") or "",
        "location": item.get("location") or item.get("normalized_location") or "",
        "description": item.get("description") or "",
        "requirement": req,
        "category": item.get("job_category") or "",
        "published_at": item.get("posted_date") or "",
        "url": url,
        "collected_at": now(),
    }


# ── 采集器 ────────────────────────────────────────────────────────────────

def collect_meituan(keyword: str, pages: int, size: int, proxy: str | None, out: Path, sleep: float) -> list[dict]:
    url = "https://zhaopin.meituan.com/api/official/job/getJobList"
    rows = []
    for page in range(1, pages + 1):
        body = json.dumps({
            "page": {"pageNo": page, "pageSize": size},
            "jobShareType": "1", "keywords": keyword, "cityList": [], "department": [],
            "jfJgList": [], "jobType": [], "typeCode": [], "specialCode": [],
        }, ensure_ascii=False)
        data = fetch_json(url, method="POST", headers={"Content-Type": "application/json"},
                          body=body, proxy=None)
        save_raw(out, "meituan", keyword, page, data)
        items = (data.get("data") or {}).get("list") or []
        # 接口已按 keyword 搜过，这里不再按 title 二次过滤，避免相关但标题不含关键词的岗位被丢掉。
        rows += [norm_meituan(j) for j in items]
        if len(items) < size:
            break
        time.sleep(sleep)
    return rows


def collect_bytedance(keyword: str, pages: int, size: int, proxy: str | None, out: Path, sleep: float) -> list[dict]:
    base = ("https://jobs.bytedance.com/api/v1/search/job/posts"
            f"?keyword=&limit={size}&offset={{offset}}&job_category_id_list=&tag_id_list="
            "&location_code_list=&subject_id_list=&recruitment_id_list=&portal_type=2"
            "&job_function_id_list=&storefront_id_list=&portal_entrance=1")
    headers = {
        "website-path": "society",
        "Portal-Channel": "office",
        "Portal-Platform": "pc",
        "Referer": "https://jobs.bytedance.com/experienced/position",
        "accept-language": "zh-CN",
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "x-csrf-token": "undefined",
        "env": "undefined",
    }
    rows = []
    for page in range(pages):
        offset = page * size
        body = json.dumps({
            "keyword": keyword, "limit": size, "offset": offset,
            "job_category_id_list": [], "tag_id_list": [], "location_code_list": [],
            "subject_id_list": [], "recruitment_id_list": [], "portal_type": 2,
            "job_function_id_list": [], "storefront_id_list": [], "portal_entrance": 1,
        }, ensure_ascii=False)
        data = fetch_json(base.format(offset=offset), method="POST", headers=headers,
                          body=body, proxy=None)
        save_raw(out, "bytedance", keyword, page + 1, data)
        items = (data.get("data") or {}).get("job_post_list") or []
        # 同美团：接口已按 keyword 过滤，不再按 title 二次过滤。
        rows += [norm_bytedance(j) for j in items]
        if len(items) < size:
            break
        time.sleep(sleep)
    return rows


def collect_smartrecruiters(keyword: str, pages: int, size: int, proxy: str | None, out: Path, sleep: float) -> list[dict]:
    base = "https://api.smartrecruiters.com/v1/companies/NielsenIQ/postings?limit={size}&offset={offset}"
    rows = []
    for page in range(pages):
        offset = page * size
        data = fetch_json(base.format(size=size, offset=offset), proxy=proxy)
        save_raw(out, "smartrecruiters", keyword, page + 1, data)
        items = data.get("content") or []
        for item in items:
            if match(f"{item.get('name','')} {item.get('location',{})}", keyword):
                rows.append(norm_smartrecruiters(item))
        if len(items) < size:
            break
        time.sleep(sleep)
    return rows


def collect_amazon(keyword: str, pages: int, size: int, proxy: str | None, out: Path, sleep: float) -> list[dict]:
    base = ("https://www.amazon.jobs/en/search.json?result_limit={size}&offset={offset}"
            "&base_query={query}")
    rows = []
    for page in range(pages):
        offset = page * size
        url = base.format(size=size, offset=offset, query=quote(keyword))
        data = fetch_json(url, proxy=proxy)
        save_raw(out, "amazon", keyword, page + 1, data)
        items = data.get("jobs") or []
        for item in items:
            if match(f"{item.get('title','')} {item.get('description','')}", keyword):
                rows.append(norm_amazon(item))
        if len(items) < size:
            break
        time.sleep(sleep)
    return rows


COLLECTORS = {
    "meituan": collect_meituan,
    "bytedance": collect_bytedance,
    "smartrecruiters": collect_smartrecruiters,
    "amazon": collect_amazon,
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="meituan,bytedance,smartrecruiters,amazon")
    ap.add_argument("--keyword", default="", help="覆盖所有源的默认关键词")
    ap.add_argument("--pages", type=int, default=2)
    ap.add_argument("--page-size", type=int, default=20)
    ap.add_argument("--out", default="market")
    ap.add_argument("--proxy", default=DEFAULT_PROXY)
    ap.add_argument("--sleep", type=float, default=1.0)
    args = ap.parse_args()

    out = Path(args.out)
    normalized_dir = out / "normalized"
    manifest_path = out / "manifest.json"
    manifest = {"runs": []}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {"runs": []}

    for source in [s.strip() for s in args.sources.split(",") if s.strip()]:
        if source not in COLLECTORS:
            print(f"[{source}] 不支持，跳过", file=sys.stderr)
            continue
        keyword = args.keyword or DEFAULT_KEYWORD.get(source, "")
        proxy = None if source in ("meituan", "bytedance") else args.proxy
        normalized = normalized_dir / f"{source}.jsonl"
        seen = load_seen(normalized)
        rows: list[dict] = []
        status = "ok"
        try:
            rows = COLLECTORS[source](keyword, args.pages, args.page_size, proxy, out, args.sleep)
            added = append_jobs(normalized, rows, seen)
        except Exception as exc:
            status = f"error: {str(exc)[:160]}"
            added = 0
        manifest["runs"].append({
            "source": source, "keyword": keyword, "pages": args.pages,
            "fetched": len(rows), "added": added, "status": status, "at": now(),
        })
        manifest["updated_at"] = now()
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"[{source}] keyword={keyword!r} fetched={len(rows)} added={added} status={status}")


if __name__ == "__main__":
    main()
