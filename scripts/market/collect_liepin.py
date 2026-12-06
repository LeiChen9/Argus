#!/usr/bin/env python3
"""猎聘采集（CDP 旁听，需已登录猎聘的 9222 Chrome）。

- 搜索：导航 `zhaopin/?key=<kw>`，旁听页面自身发出的 `pc-search-job` 响应取岗位卡片。
- 详情：打开岗位链接，取渲染后的 `document.body.innerText` 里「职位介绍」后正文当 JD。

输出：
  market/raw/liepin/<kw>_p1.json
  market/normalized/liepin.jsonl（追加）

用法：
  python3 scripts/market/collect_liepin.py --keywords 数据科学家
  python3 scripts/market/collect_liepin.py --keywords 数据科学家 --detail --limit 10
"""
from __future__ import annotations
import argparse, json, re, sys, time
from pathlib import Path
from urllib.parse import quote

import market_common as mc
import market_cdp as cdpmod

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor" / "boss-zhipin-scraper" / "scripts"))
try:
    from boss_cdp_raw import CDPSession
except ImportError as exc:
    print(f"缺少 vendor CDP 依赖：{exc}", file=sys.stderr); sys.exit(1)

now, slug = mc.now, mc.slug
STOP = ("公司介绍", "工作地址", "更多职位", "相似职位", "看过该职位的人还看了", "推荐职位", "职位发布者", "举报")

def capture_search(cdp, keyword, sleep):
    url = f"https://www.liepin.com/zhaopin/?key={quote(keyword)}"
    tid, sid = cdpmod.open_page(cdp, url, wait=sleep)
    try:
        cdp.drain_events(2.0)
        hits = [(u, b) for u, b, _ in cdpmod.responses(cdp, sid, "pc-search-job")
                if u.rstrip("/").endswith("pc-search-job")]
    finally:
        cdpmod.close(cdp, tid)
    if not hits:
        return None, []
    resp_url, body = hits[-1]
    cards = ((json.loads(body).get("data") or {}).get("data") or {}).get("jobCardList") or []
    return resp_url, cards

def fetch_detail(cdp, link, sleep):
    text = cdpmod.page_text(cdp, link, wait=sleep)
    i = text.find("职位介绍")
    if i < 0:
        return ""
    body = text[i + len("职位介绍"):]
    cut = len(body)
    for w in STOP:
        j = body.find(w)
        if 0 <= j < cut: cut = j
    return re.sub(r"\n{3,}", "\n\n", body[:cut]).strip()

def normalize(card, keyword, city):
    job = card.get("job") or {}; comp = card.get("comp") or {}
    jid = job.get("jobId") or job.get("j")
    if not jid:
        return None
    return {
        "source": "liepin", "source_id": str(jid),
        "company": comp.get("compName") or "", "title": job.get("title") or "",
        "location": job.get("dq") or "", "salary": job.get("salary") or "",
        "description": "", "requirement": "", "category": "",
        "published_at": str(job.get("refreshTime") or ""), "url": job.get("link") or "",
        "keyword": keyword, "city": city or (job.get("dq") or ""),
        "company_scale": comp.get("compScale") or "", "company_stage": "",
        "company_industry": comp.get("compIndustry") or "", "boss_title": "",
        "boss_active_status": "", "welfare": "", "company_link": comp.get("link") or "",
        "skills": "", "job_labels": "", "security_id": "", "lid": "",
        "experience": job.get("requireWorkYears") or "", "degree": job.get("requireEduLevel") or "",
        "collected_at": now(),
    }

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default="数据科学家")
    ap.add_argument("--companies", default="", help="只保留公司名包含其一（逗号分隔）")
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--limit", type=int, default=15)
    ap.add_argument("--out", default="market")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--sleep", type=float, default=6.0)
    ap.add_argument("--skip-existing", action="store_true")
    args = ap.parse_args()
    try:
        CDPSession(args.port).close()
    except Exception as exc:
        print(f"连不上 CDP:{args.port}（{exc}）", file=sys.stderr); sys.exit(1)
    out = Path(args.out); raw_dir = out / "raw" / "liepin"
    normalized = out / "normalized" / "liepin.jsonl"
    seen = mc.load_ids(normalized) if args.skip_existing else set()
    comps = [c.strip() for c in args.companies.split(",") if c.strip()]
    for keyword in [k.strip() for k in args.keywords.split(",") if k.strip()]:
        cdp = CDPSession(args.port)
        try:
            url, cards = capture_search(cdp, keyword, args.sleep)
            if not cards:
                print(f"[liepin] {keyword}: 无结果/未登录"); continue
            mc.save_raw(out, "liepin", keyword, 1, {"url": url, "count": len(cards)})
            rows = [r for r in (normalize(c, keyword, "") for c in cards) if r]
            if comps:
                rows = [r for r in rows if any(x in r["company"] for x in comps)]
            print(f"[liepin] {keyword}: cards={len(cards)} kept={len(rows)} "
                  f"公司={sorted({r['company'] for r in rows})[:8]}")
            if args.detail:
                for r in rows[: args.limit]:
                    if r["source_id"] in seen:
                        continue
                    r["description"] = fetch_detail(cdp, r["url"], args.sleep)
                    print(f"    detail {r['company']} | {r['title'][:26]} | jd={len(r['description'])}")
                    time.sleep(args.sleep)
            added = mc.append_jobs(normalized, rows[: args.limit] if args.detail else rows, seen)
            print(f"[liepin] {keyword}: added={added} -> {normalized}")
        except Exception as exc:
            print(f"[liepin] {keyword}: error {str(exc)[:160]}", file=sys.stderr)
        finally:
            try: cdp.close()
            except Exception: pass

if __name__ == "__main__":
    main()
