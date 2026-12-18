#!/usr/bin/env python3
"""无需登录的公司招聘渠道采集：腾讯 / 北森 / Moka / 牛客 / V2EX。

补 `collect_market.py`（美团 / 字节 / NIQ / Amazon）之外的公司类型覆盖：
大厂（腾讯）、企业官网 ATS（北森 zhiye / Moka）、中小聚合（牛客社招广场）、
技术社区（V2EX）。全部只读公开接口或页面，不登录、不绕验证码。

输出与 collect_market.py 同构，可直接接 classify_market.py：
  market/normalized/<source>.jsonl
  market/raw/<source>/...
  market/manifest.json

用法：
  python3 scripts/market/collect_channels.py
  python3 scripts/market/collect_channels.py --sources tencent --pages 1 --page-size 20
  python3 scripts/market/collect_channels.py --sources beisen --beisen-tenants dreame:追觅,unitree:宇树
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import market_common as mc

TENCENT_QUERY = "https://careers.tencent.com/tencentcareer/api/post/Query"
TENCENT_DETAIL = "https://careers.tencent.com/tencentcareer/api/post/ByPostId"
NOWCODER_JOBS = "https://nowcoder.com/job/center/?recruitType=2"
V2EX_JOBS = "https://www.v2ex.com/api/topics/show.json?node_name=jobs"

# 默认关键词对齐 docs/market/market_plan.md 的 13 个细分方向。
KEYWORDS = ("数据分析", "商业分析", "数据运营", "大模型", "AI应用", "数据科学", "机器学习",
            "语音", "计算机视觉", "自动驾驶", "推荐算法", "推理加速", "运筹")

# 已实测可用的公开租户/组织；--beisen-tenants / --moka-orgs 可覆盖。
BEISEN_TENANTS = {"dreame": "追觅科技", "roborock": "石头科技", "iflytek": "科大讯飞",
                  "unitree": "宇树科技", "beisen": "北森"}
MOKA_ORGS = {"moonshot": "月之暗面", "zphz": "智谱华章", "moka": "Moka"}


def row(*, source: str, source_id, company: str, title: str, location: str = "",
        description: str = "", requirement: str = "", category: str = "",
        published_at: str = "", url: str = "", experience: str = "") -> dict:
    return {
        "source": source, "source_id": str(source_id or ""), "company": company or "",
        "title": title or "", "location": location or "", "description": description or "",
        "requirement": requirement or "", "category": category or "",
        "published_at": published_at or "", "url": url or "",
        "experience": experience or "", "collected_at": mc.now(),
    }


def strip_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", text or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _exp_text(min_years, max_years) -> str:
    if min_years is None and max_years is None:
        return ""
    a = "" if min_years is None else str(int(min_years))
    b = "" if max_years is None else str(int(max_years))
    if a and b and a != b:
        return f"{a}-{b}年"
    return f"{a or b}年"


def _iso_utc(value) -> str:
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return str(value or "")


def _save_text(out, source: str, name: str, text: str) -> None:
    folder = Path(out) / "raw" / source
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{mc.slug(name)}.html").write_text(text, encoding="utf-8")


# ── 腾讯 ────────────────────────────────────────────────────────────────

def _tencent_row(post: dict) -> dict:
    pid = str(post.get("PostId") or "")
    return row(
        source="tencent", source_id=pid, company=post.get("ComName") or "腾讯",
        title=post.get("RecruitPostName") or "", location=post.get("LocationName") or "",
        description=(post.get("Responsibility") or "").strip(),
        requirement=(post.get("Requirement") or "").strip(),
        category=post.get("CategoryName") or "", published_at=post.get("LastUpdateTime") or "",
        url=post.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={pid}",
        experience=post.get("RequireWorkYearsName") or "",
    )


def _tencent_detail(item: dict, out, fetch, proxy) -> None:
    params = {"postId": item["source_id"], "language": "zh-cn"}
    data = fetch(TENCENT_DETAIL + "?" + urllib.parse.urlencode(params), proxy=proxy)
    if out:
        mc.save_raw(out, "tencent", f"detail_{item['source_id']}", 0, data)
    detail = (data or {}).get("Data") or {}
    item["description"] = (detail.get("Responsibility") or item["description"] or "").strip()
    item["requirement"] = (detail.get("Requirement") or item["requirement"] or "").strip()
    item["location"] = detail.get("LocationName") or item["location"]
    item["category"] = detail.get("CategoryName") or item["category"]
    item["experience"] = detail.get("RequireWorkYearsName") or item["experience"]


def collect_tencent(keywords, pages: int, size: int, out=None, *, fetch=mc.fetch_json,
                    proxy=mc.DEFAULT_PROXY, with_detail: bool = True, sleep: float = 0.0) -> list[dict]:
    rows, seen = [], set()
    for keyword in keywords:
        for page in range(pages):
            params = {"keyword": keyword, "pageIndex": page + 1, "pageSize": size,
                      "language": "zh-cn", "area": "cn"}
            data = fetch(TENCENT_QUERY + "?" + urllib.parse.urlencode(params), proxy=proxy)
            if out:
                mc.save_raw(out, "tencent", f"{keyword}_p{page + 1}", page + 1, data)
            payload = (data or {}).get("Data") or {}
            posts = payload.get("Posts") or []
            for post in posts:
                item = _tencent_row(post)
                if not item["source_id"] or item["source_id"] in seen:
                    continue
                if with_detail:
                    try:
                        _tencent_detail(item, out, fetch, proxy)
                    except Exception as exc:
                        print(f"[tencent] detail {item['source_id']}: {str(exc)[:120]}",
                              file=sys.stderr)
                seen.add(item["source_id"])
                rows.append(item)
            total = int(payload.get("Count") or 0)
            if len(posts) < size or (page + 1) * size >= total:
                break
            if sleep:
                time.sleep(sleep)
    return rows


# ── 北森 zhiye ──────────────────────────────────────────────────────────

def _beisen_row(slug: str, company: str, job: dict) -> dict:
    jid = str(job.get("JobAdId") or job.get("Id") or "")
    locs = [x for x in (job.get("LocNames") or []) if x]
    return row(
        source="beisen", source_id=f"{slug}:{jid}", company=company,
        title=job.get("JobAdName") or "", location="、".join(locs) or (job.get("DetailAddress") or ""),
        description=(job.get("Duty") or "").strip(), requirement=(job.get("Require") or "").strip(),
        category=" ".join(x for x in (job.get("Category"), job.get("Kind")) if x),
        published_at=job.get("PostDate") or "",
        url=f"https://{slug}.zhiye.com/jobs/detail?jobAdId={jid}",
        experience=str(job.get("YearsOfWorking") or ""),
    )


def collect_beisen(keywords, pages: int, size: int, tenants: dict[str, str], out=None, *,
                   fetch=mc.fetch_json, proxy=mc.DEFAULT_PROXY, sleep: float = 0.0) -> list[dict]:
    rows, seen, errors = [], set(), []
    fields = ["Category", "Kind", "LocId", "PostDate", "Salary", "YearsOfWorking"]
    for slug, company in tenants.items():
        try:
            for keyword in keywords:
                for page in range(pages):
                    body = json.dumps({
                        "PageIndex": page, "PageSize": size, "KeyWords": keyword,
                        "SpecialType": 0, "PortalId": "", "DisplayFields": fields,
                    }, ensure_ascii=False)
                    headers = {
                        "Content-Type": "application/json",
                        "Origin": f"https://{slug}.zhiye.com",
                        "Referer": f"https://{slug}.zhiye.com/social/jobs",
                    }
                    url = f"https://{slug}.zhiye.com/api/Jobad/GetJobAdPageList"
                    data = fetch(url, method="POST", headers=headers, body=body, proxy=proxy)
                    if out:
                        mc.save_raw(out, "beisen", f"{slug}_{keyword}_p{page + 1}", page + 1, data)
                    if not isinstance(data, dict) or data.get("Code") != 200:
                        msg = data.get("Message") if isinstance(data, dict) else str(data)[:120]
                        raise RuntimeError(f"beisen {slug}: {msg or 'bad response'}")
                    jobs = data.get("Data") or []
                    for job in jobs:
                        item = _beisen_row(slug, company, job)
                        if item["source_id"] in seen:
                            continue
                        seen.add(item["source_id"])
                        rows.append(item)
                    total = int(data.get("Count") or 0)
                    if len(jobs) < size or (page + 1) * size >= total:
                        break
                    if sleep:
                        time.sleep(sleep)
        except Exception as exc:
            errors.append(f"{slug}: {exc}")
            print(f"[beisen] skip {slug}: {str(exc)[:160]}", file=sys.stderr)
    if errors and not rows:
        raise RuntimeError("; ".join(errors)[:300])
    return rows


# ── Moka ────────────────────────────────────────────────────────────────

def _moka_row(org: str, company: str, job: dict) -> dict:
    jid = str(job.get("id") or "")
    locs = []
    for loc in job.get("locations") or []:
        name = loc.get("city") or loc.get("province") or loc.get("country") or ""
        if name and name not in locs:
            locs.append(name)
    category = " ".join(x for x in (
        (job.get("department") or {}).get("name") or "",
        (job.get("zhineng") or {}).get("name") or "",
    ) if x)
    return row(
        source="moka", source_id=f"{org}:{jid}", company=company,
        title=job.get("title") or "", location="、".join(locs),
        description=strip_html(job.get("description") or ""), category=category,
        published_at=job.get("publishedAt") or job.get("updatedAt") or job.get("openedAt") or "",
        experience=_exp_text(job.get("minExperience"), job.get("maxExperience")),
    )


def collect_moka(keywords, pages: int, size: int, orgs: dict[str, str], out=None, *,
                 fetch=mc.fetch_json, proxy=mc.DEFAULT_PROXY, sleep: float = 0.0) -> list[dict]:
    rows, seen, errors = [], set(), []
    for org, company in orgs.items():
        try:
            for keyword in keywords:
                for page in range(pages):
                    params = {"mode": "social", "limit": size, "offset": page * size}
                    if keyword:
                        params["keyword"] = keyword
                    url = (f"https://api.mokahr.com/api-platform/v1/jobs/{org}?"
                           + urllib.parse.urlencode(params))
                    data = fetch(url, proxy=proxy)
                    if out:
                        mc.save_raw(out, "moka", f"{org}_{keyword}_p{page + 1}", page + 1, data)
                    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
                        raise RuntimeError(f"moka {org}: bad response")
                    jobs = data["jobs"]
                    for job in jobs:
                        item = _moka_row(org, company, job)
                        if item["source_id"] in seen:
                            continue
                        seen.add(item["source_id"])
                        rows.append(item)
                    total = int(data.get("total") or 0)
                    if len(jobs) < size or (page + 1) * size >= total:
                        break
                    if sleep:
                        time.sleep(sleep)
        except Exception as exc:
            errors.append(f"{org}: {exc}")
            print(f"[moka] skip {org}: {str(exc)[:160]}", file=sys.stderr)
    if errors and not rows:
        raise RuntimeError("; ".join(errors)[:300])
    return rows


# ── 牛客社招广场 ────────────────────────────────────────────────────────

def _fragment(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def parse_nowcoder(text: str) -> list[dict]:
    """解析牛客社招广场列表页（服务端渲染的 job-card-item 卡片）。"""
    rows = []
    for chunk in (text or "").split('class="job-card-item"')[1:]:
        m = re.search(r'/jobs/detail/(\d+)', chunk)
        t = re.search(r'class="job-name"[^>]*>(.*?)</span>', chunk, re.S)
        if not (m and t):
            continue
        infos = [x for x in (_fragment(v) for v in re.findall(
            r'class="job-info-item[^"]*"[^>]*>(.*?)</div>', chunk, re.S)) if x]
        company = re.search(r'class="company-name"[^>]*>(.*?)</span>', chunk, re.S)
        jid = m.group(1)
        rows.append(row(
            source="nowcoder", source_id=jid,
            company=_fragment(company.group(1)) if company else "",
            title=_fragment(t.group(1)),
            location=infos[0] if infos else "",
            experience=infos[1] if len(infos) > 1 else "",
            category=" ".join(infos[2:]) if len(infos) > 2 else "",
            url=f"https://www.nowcoder.com/jobs/detail/{jid}",
        ))
    return rows


def collect_nowcoder(out=None, *, fetch=mc.fetch_text, proxy=mc.DEFAULT_PROXY,
                     retries: int = 3) -> list[dict]:
    """牛客社招广场服务端只渲染最新 20 条（type/city 参数不生效），拉一次 + 空壳重试。"""
    text, items = "", []
    for attempt in range(max(1, retries)):
        text = fetch(NOWCODER_JOBS, proxy=proxy)
        items = parse_nowcoder(text)
        if items:
            break
        if attempt + 1 < retries:
            time.sleep(1.0)
    if out:
        _save_text(out, "nowcoder", "latest", text)
    rows, seen = [], set()
    for item in items:
        if item["source_id"] in seen:
            continue
        seen.add(item["source_id"])
        rows.append(item)
    return rows


# ── V2EX 酷工作 ─────────────────────────────────────────────────────────

def collect_v2ex(out=None, *, fetch=mc.fetch_json, proxy=mc.DEFAULT_PROXY) -> list[dict]:
    data = fetch(V2EX_JOBS, proxy=proxy)
    if out:
        mc.save_raw(out, "v2ex", "latest", 1, data)
    topics = data if isinstance(data, list) else []
    rows = []
    for topic in topics:
        tid = topic.get("id")
        if not tid:
            continue
        rows.append(row(
            source="v2ex", source_id=str(tid), company="", title=topic.get("title") or "",
            description=strip_html(topic.get("content") or ""),
            published_at=_iso_utc(topic.get("created")),
            url=topic.get("url") or f"https://www.v2ex.com/t/{tid}",
        ))
    return rows


# ── 调度 ────────────────────────────────────────────────────────────────

def parse_map(text: str, default: dict[str, str]) -> dict[str, str]:
    """把 `slug:公司,slug:公司` 解析成字典；空串用默认值。"""
    if not (text or "").strip():
        return dict(default)
    out = {}
    for part in text.split(","):
        if not part.strip():
            continue
        slug, _, company = part.partition(":")
        out[slug.strip()] = company.strip() or slug.strip()
    return out


def run_source(source: str, args, out: Path) -> list[dict]:
    if source == "tencent":
        return collect_tencent(args.keywords, args.pages, args.page_size, out, proxy=args.proxy,
                               with_detail=not args.no_detail, sleep=args.sleep)
    if source == "beisen":
        return collect_beisen(args.keywords, args.pages, args.page_size, args.beisen_tenants, out,
                              proxy=args.proxy, sleep=args.sleep)
    if source == "moka":
        return collect_moka(args.keywords, args.pages, args.page_size, args.moka_orgs, out,
                            proxy=args.proxy, sleep=args.sleep)
    if source == "nowcoder":
        return collect_nowcoder(out, proxy=args.proxy)
    if source == "v2ex":
        return collect_v2ex(out, proxy=args.proxy)
    raise ValueError(f"不支持的源：{source}")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="无需登录的招聘渠道采集（腾讯/北森/Moka/牛客/V2EX）")
    ap.add_argument("--sources", default="tencent,beisen,moka,nowcoder,v2ex")
    ap.add_argument("--keywords", default=",".join(KEYWORDS))
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--page-size", type=int, default=20)
    ap.add_argument("--out", default="market")
    ap.add_argument("--proxy", default=mc.DEFAULT_PROXY)
    ap.add_argument("--sleep", type=float, default=0.5)
    ap.add_argument("--no-detail", action="store_true", help="腾讯不抓详情 JD")
    ap.add_argument("--beisen-tenants", default="", help="slug:公司,slug:公司；默认内置已实测租户")
    ap.add_argument("--moka-orgs", default="", help="org:公司,org:公司；默认内置已实测组织")
    args = ap.parse_args(argv)

    args.keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
    args.beisen_tenants = parse_map(args.beisen_tenants, BEISEN_TENANTS)
    args.moka_orgs = parse_map(args.moka_orgs, MOKA_ORGS)

    out = Path(args.out)
    manifest_path = out / "manifest.json"
    for source in [s.strip() for s in args.sources.split(",") if s.strip()]:
        normalized = out / "normalized" / f"{source}.jsonl"
        seen = mc.load_ids(normalized)
        status = "ok"
        try:
            rows = run_source(source, args, out)
        except Exception as exc:
            status = f"error: {str(exc)[:160]}"
            rows = []
        added = mc.append_jobs(normalized, rows, seen)
        mc.add_run(manifest_path, {"source": source, "pages": args.pages,
                                   "fetched": len(rows), "added": added,
                                   "status": status, "at": mc.now()})
        print(f"[{source}] fetched={len(rows)} added={added} status={status}")


if __name__ == "__main__":
    main()
