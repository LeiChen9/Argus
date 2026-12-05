#!/usr/bin/env python3
"""通用 CDP 职位 XHR 旁听原型。

给定一个招聘页 URL，用本机 Chrome CDP 打开、滚动，捕获页面自己发出的 JSON 响应，
按结构识别「像职位列表」的数组，归一化后写到临时目录。

**只读旁听：不注入请求、不改 data/、不接 backend。** 前置：Chrome 已用
`--remote-debugging-port=9222` 启动（可先跑 `bash scripts/setup_boss.sh`）。

用法：
  python3 scripts/probes/probe_generic_cdp.py --url https://zhaopin.meituan.com/web/position --name meituan
"""

import argparse
import base64
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "vendor" / "boss-zhipin-scraper" / "scripts"
sys.path.insert(0, str(VENDOR))

try:
    from boss_cdp_raw import CDPSession, create_page_session
except ImportError as exc:
    print(f"缺少 vendor CDP 依赖：{exc}", file=sys.stderr)
    print("先 source activate echo，或按 vendor/boss-zhipin-scraper/requirements.txt 安装。", file=sys.stderr)
    raise SystemExit(1)

TITLE_KEYS = ("title", "name", "jobName", "positionName", "jobTitle", "position_title")
LOC_KEYS = ("location", "city", "cityName", "workLocation", "address", "areaDistrict")
JD_KEYS = ("jd", "description", "jobDescription", "responsibility", "responsibilities", "requirement")
COMPANY_KEYS = ("company", "companyName", "brandName", "company_name")
SALARY_KEYS = ("salary", "salaryDesc", "salaryRange", "compensation")
ID_KEYS = ("id", "jobId", "job_id", "positionId", "encryptJobId", "encrypt_job_id")
URL_KEYS = ("url", "link", "jobUrl", "job_link", "positionUrl")

NEG_URL = re.compile(r"(google|gstatic|doubleclick|facebook|sentry|umami|baidu|hm\.js|analytics|beacon|collect|track|metrics|monitor|report)", re.I)
POS_URL = re.compile(r"(job|jobs|position|positions|recruit|search|list|career|zhiwei|zhaopin|api)", re.I)


def pick(d: dict, keys: tuple):
    for key in keys:
        val = d.get(key)
        if val not in (None, "", [], {}):
            return val
    return None


def loc_text(val) -> str:
    if isinstance(val, dict):
        parts = [val.get("city"), val.get("cityName"), val.get("district"), val.get("areaDistrict"), val.get("address")]
        return "·".join(str(p) for p in parts if p)
    return str(val) if val else ""


def looks_like_job(item) -> bool:
    if not isinstance(item, dict):
        return False
    has_title = pick(item, TITLE_KEYS) is not None
    has_loc = pick(item, LOC_KEYS) is not None
    has_jd = pick(item, JD_KEYS) is not None
    return has_title and (has_loc or has_jd)


def find_job_arrays(obj, path="$", out=None, depth=0):
    if out is None:
        out = []
    if depth > 8 or len(out) >= 40:
        return out
    if isinstance(obj, list):
        if len(obj) >= 2 and sum(1 for x in obj if looks_like_job(x)) / len(obj) >= 0.5:
            out.append((path, obj))
        for i, val in enumerate(obj[:30]):
            find_job_arrays(val, f"{path}[{i}]", out, depth + 1)
    elif isinstance(obj, dict):
        for key, val in obj.items():
            find_job_arrays(val, f"{path}.{key}", out, depth + 1)
    return out


def normalize(item: dict, entry_url: str) -> dict:
    loc = pick(item, LOC_KEYS)
    jd = pick(item, JD_KEYS)
    return {
        "title": str(pick(item, TITLE_KEYS) or ""),
        "company": str(pick(item, COMPANY_KEYS) or ""),
        "location": loc_text(loc),
        "salary": str(pick(item, SALARY_KEYS) or ""),
        "url": str(pick(item, URL_KEYS) or entry_url),
        "source_id": str(pick(item, ID_KEYS) or ""),
        "jd": json.dumps(jd, ensure_ascii=False)[:2000] if isinstance(jd, (dict, list)) else str(jd or "")[:2000],
        "raw_keys": ",".join(sorted(item.keys()))[:400],
    }


def response_bodies(cdp, sid: str, max_bodies: int):
    meta = {}
    for ev in cdp.events:
        if ev.get("method") == "Network.responseReceived":
            params = ev.get("params", {})
            resp = params.get("response", {})
            meta[params.get("requestId")] = {
                "url": resp.get("url", ""),
                "mime": (resp.get("mimeType") or "").lower(),
                "status": resp.get("status"),
            }
    picked = []
    for rid, info in meta.items():
        url, mime = info["url"], info["mime"]
        if NEG_URL.search(url):
            continue
        if "json" not in mime and not POS_URL.search(url):
            continue
        try:
            res = cdp.send("Network.getResponseBody", {"requestId": rid}, sid)
        except Exception:
            continue
        result = res.get("result", {})
        body = result.get("body") or ""
        if result.get("base64Encoded"):
            try:
                body = base64.b64decode(body).decode("utf-8", "replace")
            except Exception:
                continue
        if len(body) > 2_000_000:
            continue
        try:
            data = json.loads(body)
        except Exception:
            continue
        picked.append((url, data))
        if len(picked) >= max_bodies:
            break
    return picked


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--name", default="site")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--wait", type=float, default=8.0)
    ap.add_argument("--scrolls", type=int, default=8)
    ap.add_argument("--max-bodies", type=int, default=80)
    ap.add_argument("--out-dir", default="/tmp/argus_pool")
    args = ap.parse_args()

    try:
        cdp = CDPSession(args.port)
    except Exception as exc:
        print(f"连不上 CDP:{args.port}（{exc}）。先开 Chrome：bash scripts/setup_boss.sh", file=sys.stderr)
        raise SystemExit(1)

    tid, sid = create_page_session(cdp, background=True)
    cdp.send("Network.enable", {}, sid)
    try:
        cdp.send("Page.navigate", {"url": args.url}, sid)
        time.sleep(args.wait)
        for i in range(args.scrolls):
            cdp.eval_js(f"window.scrollBy(0,{400 + (i % 3) * 300})", sid)
            cdp.drain_events(0.8)
            time.sleep(0.4)
        cdp.eval_js("window.scrollTo(0, document.body.scrollHeight)", sid)
        cdp.drain_events(2.0)

        bodies = response_bodies(cdp, sid, args.max_bodies)
        candidates, jobs = [], []
        for url, data in bodies:
            for path, arr in find_job_arrays(data):
                candidates.append({"url": url, "path": path, "count": len(arr)})
                for item in arr:
                    jobs.append(normalize(item, args.url))

        seen, unique = set(), []
        for job in jobs:
            key = (job["title"], job["company"], job["location"], job["source_id"])
            if key not in seen and job["title"]:
                seen.add(key)
                unique.append(job)

        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"generic_cdp_{args.name}.json"
        payload = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "entry_url": args.url,
            "captured_json_responses": len(bodies),
            "candidate_arrays": candidates[:20],
            "total": len(unique),
            "jobs": unique,
        }
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        print(f"json responses={len(bodies)} candidates={len(candidates)} jobs={len(unique)} -> {out}")
        for c in candidates[:8]:
            print(f"  candidate {c['path']} count={c['count']} from {c['url'][:100]}")
        for job in unique[:5]:
            print(f"  job: {job['title']} | {job['company']} | {job['location']}")
        if not bodies:
            print("  未捕获到 JSON。可能站点是服务端渲染，或需要登录/点击加载。")
    finally:
        try:
            cdp.send("Target.closeTarget", {"targetId": tid})
        finally:
            cdp.close()


if __name__ == "__main__":
    main()
