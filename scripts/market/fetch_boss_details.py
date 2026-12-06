#!/usr/bin/env python3
"""抓 BOSS 岗位详情 JD（CDP，需已登录 9222 Chrome）。

详情页是服务端渲染，JD 在 HTML 的 `job-sec-text` 区块里。逐条导航到
`job_detail/<encryptJobId>.html`，抓主文档 HTML，解析出职位描述/任职要求。

输出：
  market/details/boss.jsonl

用法：
  python3 scripts/market/fetch_boss_details.py --limit 30
  python3 scripts/market/fetch_boss_details.py --skip-existing --limit 30
"""

from __future__ import annotations

import argparse
import html as html_lib
import re
import sys
import time
from pathlib import Path

import market_common as mc
import market_cdp as cdpmod

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "vendor" / "boss-zhipin-scraper" / "scripts"
sys.path.insert(0, str(VENDOR))

try:
    from boss_cdp_raw import CDPSession
except ImportError as exc:
    print(f"缺少 vendor CDP 依赖：{exc}", file=sys.stderr)
    sys.exit(1)

STOP_WORDS = ("任职要求", "岗位要求", "申请要求", "我们提供", "公司介绍", "福利待遇")


now = mc.now


def extract_jd(page_html: str) -> tuple[str, str]:
    text = re.sub(r"<script.*?</script>", " ", page_html, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", "\n", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t\r]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()

    starts = [i for i in (text.find("职位描述"), text.find("岗位职责")) if i >= 0]
    if not starts:
        return "", ""
    start = min(starts)
    body = text[start:]
    body = re.sub(r"^职位描述\s*", "", body)
    body = re.sub(r"^岗位职责\s*", "", body)

    cut = len(body)
    for word in STOP_WORDS:
        idx = body.find(word)
        if 0 <= idx < cut:
            cut = idx
    desc = body[:cut].strip()
    req = body[cut:].strip() if cut < len(body) else ""
    desc = re.sub(r"\n{2,}", "\n", desc).strip()
    req = re.sub(r"\n{2,}", "\n", req).strip()
    desc = desc.replace("\u2028", "\n").replace("\u2029", "\n")
    req = req.replace("\u2028", "\n").replace("\u2029", "\n")
    return desc, req


def fetch_one(port: int, url: str) -> tuple[str, str, int]:
    cdp = CDPSession(port)
    tid, sid = cdpmod.open_page(cdp, url, wait=6)
    try:
        cdp.drain_events(2.0)
        hits = cdpmod.responses(cdp, sid, "job_detail", limit=1, mime="text/html")
        if not hits:
            raise RuntimeError("no html body")
        desc, req = extract_jd(hits[0][1])
        if not desc:
            raise RuntimeError("no jd text")
        return desc, req, len(hits[0][1])
    finally:
        cdpmod.close(cdp, tid)
        cdp.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", default="market/sampled/all.jsonl")
    ap.add_argument("--out", default="market/details")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--sleep", type=float, default=3.0)
    ap.add_argument("--skip-existing", action="store_true")
    args = ap.parse_args()

    rows = mc.read_jsonl(args.sample)
    rows = [r for r in rows if r.get("source") == "boss" and r.get("url") and r.get("source_id")]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "boss.jsonl"
    done = mc.load_ids(out_path) if args.skip_existing else set()
    seen = set(done)

    picked = [r for r in rows if r["source_id"] not in done][: args.limit]
    print(f"sample boss={len(rows)} done={len(done)} picked={len(picked)}")
    ok = 0
    fail = 0
    for i, row in enumerate(picked, 1):
        try:
            desc, req, html_len = fetch_one(args.port, row["url"])
            detail = {
                "source": "boss",
                "source_id": row["source_id"],
                "title": row.get("title"),
                "company": row.get("company"),
                "description": desc,
                "requirement": req,
                "html_len": html_len,
                "fetched_at": now(),
            }
            mc.append_jobs(out_path, [detail], seen)
            ok += 1
            print(f"[{i}/{len(picked)}] ok {row.get('title')} desc={len(desc)} req={len(req)}")
        except Exception as exc:
            fail += 1
            print(f"[{i}/{len(picked)}] fail {row.get('title')}: {str(exc)[:120]}", file=sys.stderr)
        time.sleep(args.sleep)
    print(f"done ok={ok} fail={fail} -> {out_path}")


if __name__ == "__main__":
    main()
