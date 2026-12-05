#!/usr/bin/env python3
"""BOSS 搜索采集（CDP）。

前置：本机 9222 端口有一个已登录 BOSS 的 Chrome（profile
`~/.boss-zhipin-scraper/chrome-profile`）。采集时只被动旁听页面自己发出的
`search/joblist` 响应，不注入请求、不绕验证码。

输出：
  market/raw/boss/<keyword>_<city>_p<page>.json
  market/normalized/boss.jsonl
  market/manifest.json（追加 run）

用法：
  python3 scripts/collect_boss.py --keywords 数据分析,推荐算法 --cities 上海 --pages 2
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path
from urllib.parse import quote

import market_common as mc

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "boss-zhipin-scraper" / "scripts"
sys.path.insert(0, str(VENDOR))

try:
    from boss_cdp_raw import CDPSession, create_page_session, map_api_job
except ImportError as exc:
    print(f"缺少 vendor CDP 依赖：{exc}", file=sys.stderr)
    sys.exit(1)

CITY_FILE = VENDOR.parent / "data" / "city_codes.json"
try:
    CITY = json.loads(CITY_FILE.read_text(encoding="utf-8"))
except Exception:
    CITY = {
        "全国": "100010000", "北京": "101010100", "上海": "101020100", "广州": "101280100",
        "深圳": "101280600", "杭州": "101210100", "成都": "101270100", "武汉": "101200100",
        "南京": "101190100", "西安": "101110100", "苏州": "101190200",
    }


now = mc.now
slug = mc.slug


def capture_pages(cdp: CDPSession, keyword: str, city: str, pages: int, sleep: float) -> list[dict]:
    code = CITY[city]
    url = f"https://www.zhipin.com/web/geek/job?query={quote(keyword)}&city={code}"
    tid, sid = create_page_session(cdp, background=True)
    cdp.events.clear()
    cdp.send("Network.enable", {}, sid)
    found, seen = [], set()
    try:
        cdp.send("Page.navigate", {"url": url}, sid, timeout=20)
        time.sleep(5)
        for page in range(pages):
            cdp.drain_events(1.5)
            new = 0
            for ev in cdp.events:
                if ev.get("method") != "Network.responseReceived":
                    continue
                if ev.get("sessionId") not in (None, sid):
                    continue
                params = ev.get("params", {})
                resp = params.get("response", {})
                if "search/joblist" not in (resp.get("url") or ""):
                    continue
                rid = params.get("requestId")
                if rid in seen:
                    continue
                seen.add(rid)
                try:
                    res = cdp.send("Network.getResponseBody", {"requestId": rid}, sid, timeout=10)
                    raw = res.get("result", {}).get("body") or ""
                    if res.get("result", {}).get("base64Encoded"):
                        raw = base64.b64decode(raw).decode("utf-8", "replace")
                    data = json.loads(raw)
                except Exception:
                    continue
                if data.get("code") == 0:
                    found.append(data)
                    new += 1
            if new == 0:
                break
            if page + 1 < pages:
                try:
                    cdp.send("Runtime.evaluate",
                             {"expression": "window.scrollTo(0, document.body.scrollHeight)",
                              "returnByValue": True}, sid, timeout=8)
                except Exception:
                    pass
                time.sleep(sleep)
    finally:
        try:
            cdp.send("Target.closeTarget", {"targetId": tid}, timeout=5)
        except Exception:
            pass
    return found


def normalize(job: dict, keyword: str, city: str) -> dict | None:
    mapped = map_api_job(job)
    if not mapped or not mapped.get("encrypt_job_id"):
        return None
    category = " | ".join(x for x in (mapped.get("job_labels"), mapped.get("skills"),
                                       mapped.get("tags")) if x)
    return {
        "source": "boss",
        "source_id": mapped["encrypt_job_id"],
        "company": mapped.get("boss_name") or "",
        "title": mapped.get("title") or "",
        "location": mapped.get("location") or "",
        "salary": mapped.get("salary") or "",
        "description": "",
        "requirement": "",
        "category": category,
        "published_at": "",
        "url": mapped.get("job_link") or "",
        "keyword": keyword,
        "city": city,
        "company_scale": mapped.get("company_scale") or "",
        "company_stage": mapped.get("company_stage") or "",
        "company_industry": mapped.get("company_industry") or "",
        "boss_title": mapped.get("boss_title") or "",
        "boss_active_status": mapped.get("boss_active_status") or "",
        "welfare": mapped.get("welfare") or "",
        "company_link": mapped.get("company_link") or "",
        "skills": mapped.get("skills") or "",
        "job_labels": mapped.get("job_labels") or "",
        "security_id": mapped.get("security_id") or "",
        "lid": mapped.get("lid") or "",
        "experience": job.get("jobExperience") or "",
        "degree": job.get("jobDegree") or "",
        "collected_at": now(),
    }


def load_seen(path: Path) -> set[str]:
    seen = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").split("\n"):
            try:
                seen.add(str(json.loads(line).get("source_id")))
            except Exception:
                continue
    return seen


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default="数据分析,推荐算法")
    ap.add_argument("--cities", default="上海")
    ap.add_argument("--pages", type=int, default=2)
    ap.add_argument("--out", default="market")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--sleep", type=float, default=3.0)
    ap.add_argument("--skip-existing", action="store_true")
    args = ap.parse_args()

    try:
        CDPSession(args.port).close()
    except Exception as exc:
        print(f"连不上 CDP:{args.port}（{exc}）", file=sys.stderr)
        print("先确保已登录 BOSS 的 Chrome 开在 9222。", file=sys.stderr)
        sys.exit(1)

    out = Path(args.out)
    raw_dir = out / "raw" / "boss"
    normalized = out / "normalized" / "boss.jsonl"
    seen = load_seen(normalized)
    manifest_path = out / "manifest.json"

    for city in [c.strip() for c in args.cities.split(",") if c.strip()]:
        if city not in CITY:
            print(f"[{city}] 城市码未配置，跳过", file=sys.stderr)
            continue
        for keyword in [k.strip() for k in args.keywords.split(",") if k.strip()]:
            raw_file = raw_dir / f"{slug(keyword)}_{slug(city)}_p1.json"
            if args.skip_existing and raw_file.exists():
                print(f"[boss] {city} / {keyword}: skip existing")
                continue

            cdp = None
            pages, rows, added, companies, status = [], [], 0, 0, "ok"
            try:
                cdp = CDPSession(args.port)
                pages = capture_pages(cdp, keyword, city, args.pages, args.sleep)
                for page_no, data in enumerate(pages, 1):
                    mc.save_raw(out, "boss", f"{keyword}_{city}", page_no, data)
                    for job in (data.get("zpData") or {}).get("jobList") or []:
                        row = normalize(job, keyword, city)
                        if row:
                            rows.append(row)

                added = mc.append_jobs(normalized, rows, seen)
                companies = len({r["company"] for r in rows})
                print(f"[boss] {city} / {keyword}: pages={len(pages)} rows={len(rows)} "
                      f"added={added} companies={companies}")
            except Exception as exc:
                status = f"error: {str(exc)[:160]}"
                print(f"[boss] {city} / {keyword}: {status}", file=sys.stderr)
            finally:
                if cdp is not None:
                    try:
                        cdp.close()
                    except Exception:
                        pass

            mc.add_run(manifest_path, {
                "source": "boss", "city": city, "keyword": keyword,
                "pages": len(pages), "fetched": len(rows), "added": added,
                "status": status, "at": now(),
            })
            time.sleep(args.sleep)


if __name__ == "__main__":
    main()
