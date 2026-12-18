"""Worker 共享岗位池刷新：公开渠道采集 → 规则分类 → 分层采样。

不依赖 scripts/ 下的离线脚本（那些用 curl/urllib）；这里统一走 workers.fetch，
由队列消费者在 Worker 内跑。纯内存处理，方便离线单测。
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime, timezone

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36")

TENCENT_QUERY = "https://careers.tencent.com/tencentcareer/api/post/Query"
MEITUAN_URL = "https://zhaopin.meituan.com/api/official/job/getJobList"
MEITUAN_CITY_URL = "https://zhaopin.meituan.com/api/official/city/search"
MEITUAN_HEADERS = {
    "content-type": "application/json",
    "origin": "https://zhaopin.meituan.com",
    "referer": "https://zhaopin.meituan.com/web/social",
}
NOWCODER_JOBS = "https://nowcoder.com/job/center/?recruitType=2"
V2EX_JOBS = "https://www.v2ex.com/api/topics/show.json?node_name=jobs"

KEYWORDS = ("数据分析", "商业分析", "数据运营", "大模型", "AI应用", "数据科学", "机器学习",
            "语音", "计算机视觉", "自动驾驶", "推荐算法", "推理加速", "运筹")

BEISEN_TENANTS = {"dreame": "追觅科技", "roborock": "石头科技", "iflytek": "科大讯飞",
                  "unitree": "宇树科技", "beisen": "北森"}
MOKA_ORGS = {"moonshot": "月之暗面", "zphz": "智谱华章", "moka": "Moka"}

PAGE_SIZE = 50
MEITUAN_PAGE_SIZE = 100
TIMEOUT = 15.0
MAX_FETCHES = 48  # Workers Free 子请求上限 50，留 2 次余量
_fetch_count = 0

DIRECTION_KEYWORDS = {
    "推荐/搜索/广告": ("推荐算法", "推荐", "搜索算法", "搜索推荐", "广告算法", "信息流"),
    "CV/多模态": ("计算机视觉", "多模态"),
    "语音/音频": ("语音", "音频算法"),
    "NLP/LLM": ("大模型", "NLP"),
    "运筹/决策": ("运筹", "优化算法"),
    "自驾/机器人": ("自动驾驶", "机器人"),
    "数据分析": ("数据分析", "数据挖掘"),
    "数据科学/实验建模": ("数据科学", "实验分析"),
    "机器学习工程/MLOps": ("机器学习", "MLOps"),
    "数据运营/增长分析": ("数据运营", "增长分析"),
    "商业分析/经营分析": ("商业分析", "经营分析"),
    "AI 应用/大模型工程": ("大模型应用", "AI应用"),
    "AI Infra/推理工程": ("推理加速", "推理优化"),
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row(*, source: str, source_id, company: str, title: str, location: str = "",
         description: str = "", requirement: str = "", category: str = "",
         published_at: str = "", url: str = "", experience: str = "") -> dict:
    return {
        "source": source, "source_id": str(source_id or ""), "company": company or "",
        "title": title or "", "location": location or "", "description": description or "",
        "requirement": requirement or "", "category": category or "",
        "published_at": published_at or "", "url": url or "",
        "experience": experience or "", "collected_at": now(),
    }


# ── 网络（测试可替换 fetch） ──────────────────────────────────────────────

async def default_fetch(url: str, *, method: str = "GET", headers: dict | None = None,
                        body: str | None = None, timeout: float = TIMEOUT) -> str:
    from workers import fetch as js_fetch

    h = {"user-agent": UA, "accept": "application/json, text/plain, */*",
         "accept-language": "zh-CN,zh;q=0.9"}
    h.update(headers or {})
    try:
        resp = await asyncio.wait_for(
            js_fetch(url, method=method, headers=h, body=body), timeout=timeout)
    except asyncio.TimeoutError:
        raise RuntimeError(f"请求超时（{timeout:.0f}s）")
    if resp.status >= 400:
        raise RuntimeError(f"HTTP {resp.status}")
    try:
        return await asyncio.wait_for(resp.text(), timeout=timeout)
    except asyncio.TimeoutError:
        raise RuntimeError("响应体超时")


fetch = default_fetch


def reset_fetch_count() -> None:
    global _fetch_count
    _fetch_count = 0


async def _fetch_text(url: str, **kwargs) -> str:
    global _fetch_count
    _fetch_count += 1
    return await fetch(url, **kwargs)


async def _fetch_json(url: str, **kwargs):
    return json.loads(await _fetch_text(url, **kwargs))


# ── 各渠道解析 ──────────────────────────────────────────────────────────

def strip_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>", "\n", text or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _fragment(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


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


def _tencent_row(post: dict) -> dict:
    pid = str(post.get("PostId") or "")
    return _row(
        source="tencent", source_id=pid, company=post.get("ComName") or "腾讯",
        title=post.get("RecruitPostName") or "", location=post.get("LocationName") or "",
        description=(post.get("Responsibility") or "").strip(),
        requirement=(post.get("Requirement") or "").strip(),
        category=post.get("CategoryName") or "", published_at=post.get("LastUpdateTime") or "",
        url=post.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={pid}",
        experience=post.get("RequireWorkYearsName") or "",
    )


def _meituan_row(item: dict) -> dict:
    cities = "·".join(c.get("name", "") for c in (item.get("cityList") or []) if c.get("name"))
    jid = str(item.get("jobUnionId") or "")
    return _row(
        source="meituan", source_id=jid, company=item.get("projectName") or "美团",
        title=item.get("name") or "", location=cities,
        description=item.get("jobDuty") or "", requirement=item.get("jobRequirement") or "",
        category=item.get("jobFamily") or "",
        published_at=item.get("firstPostTime") or item.get("refreshTime") or "",
        url=f"https://zhaopin.meituan.com/web/position?jobUnionId={jid}",
    )


def _beisen_row(slug: str, company: str, job: dict) -> dict:
    jid = str(job.get("JobAdId") or job.get("Id") or "")
    locs = [x for x in (job.get("LocNames") or []) if x]
    return _row(
        source="beisen", source_id=f"{slug}:{jid}", company=company,
        title=job.get("JobAdName") or "", location="、".join(locs) or (job.get("DetailAddress") or ""),
        description=(job.get("Duty") or "").strip(), requirement=(job.get("Require") or "").strip(),
        category=" ".join(x for x in (job.get("Category"), job.get("Kind")) if x),
        published_at=job.get("PostDate") or "",
        url=f"https://{slug}.zhiye.com/jobs/detail?jobAdId={jid}",
        experience=str(job.get("YearsOfWorking") or ""),
    )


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
    return _row(
        source="moka", source_id=f"{org}:{jid}", company=company,
        title=job.get("title") or "", location="、".join(locs),
        description=strip_html(job.get("description") or ""), category=category,
        published_at=job.get("publishedAt") or job.get("updatedAt") or job.get("openedAt") or "",
        experience=_exp_text(job.get("minExperience"), job.get("maxExperience")),
    )


def parse_nowcoder(text: str) -> list[dict]:
    rows = []
    for chunk in (text or "").split('class="job-card-item"')[1:]:
        m = re.search(r"/jobs/detail/(\d+)", chunk)
        t = re.search(r'class="job-name"[^>]*>(.*?)</span>', chunk, re.S)
        if not (m and t):
            continue
        infos = [x for x in (_fragment(v) for v in re.findall(
            r'class="job-info-item[^"]*"[^>]*>(.*?)</div>', chunk, re.S)) if x]
        company = re.search(r'class="company-name"[^>]*>(.*?)</span>', chunk, re.S)
        jid = m.group(1)
        rows.append(_row(
            source="nowcoder", source_id=jid,
            company=_fragment(company.group(1)) if company else "",
            title=_fragment(t.group(1)),
            location=infos[0] if infos else "",
            experience=infos[1] if len(infos) > 1 else "",
            category=" ".join(infos[2:]) if len(infos) > 2 else "",
            url=f"https://www.nowcoder.com/jobs/detail/{jid}",
        ))
    return rows


async def collect_tencent(keywords) -> list[dict]:
    rows, seen = [], set()
    for keyword in keywords:
        params = {"keyword": keyword, "pageIndex": 1, "pageSize": PAGE_SIZE,
                  "language": "zh-cn", "area": "cn"}
        data = await _fetch_json(TENCENT_QUERY + "?" + urllib.parse.urlencode(params))
        payload = (data or {}).get("Data") or {}
        for post in payload.get("Posts") or []:
            item = _tencent_row(post)
            if item["source_id"] and item["source_id"] not in seen:
                seen.add(item["source_id"])
                rows.append(item)
    return rows


def _meituan_payload(keyword: str, city_code: str = "") -> dict:
    return {
        "page": {"pageNo": 1, "pageSize": MEITUAN_PAGE_SIZE}, "keywords": keyword,
        "jobShareType": "1", "jobType": [{"code": "3", "subCode": []}],
        "cityList": [{"code": city_code}] if city_code else [],
        "department": [], "jfJgList": [], "typeCode": [], "specialCode": [],
    }


async def collect_meituan_query(keyword: str, city_code: str = "") -> list[dict]:
    data = await _fetch_json(
        MEITUAN_URL, method="POST", headers=MEITUAN_HEADERS,
        body=json.dumps(_meituan_payload(keyword, city_code), ensure_ascii=False))
    out = []
    for it in (data or {}).get("data", {}).get("list") or []:
        item = _meituan_row(it)
        if item["source_id"]:
            out.append(item)
    return out


async def collect_meituan(keywords) -> list[dict]:
    rows, seen = [], set()
    for keyword in keywords:
        for item in await collect_meituan_query(keyword):
            if item["source_id"] not in seen:
                seen.add(item["source_id"])
                rows.append(item)
    return rows


async def meituan_city_code(city: str) -> str:
    data = await _fetch_json(
        MEITUAN_CITY_URL, method="POST", headers=MEITUAN_HEADERS,
        body=json.dumps({"keyword": city}, ensure_ascii=False))
    for item in (data or {}).get("data") or []:
        if (item.get("name") or "").rstrip("市") == city:
            return item.get("code") or ""
    return ""


async def collect_beisen(tenants) -> list[dict]:
    rows, seen = [], set()
    fields = ["Category", "Kind", "LocId", "PostDate", "Salary", "YearsOfWorking"]
    for slug, company in tenants.items():
        try:
            body = json.dumps({
                "PageIndex": 0, "PageSize": PAGE_SIZE, "KeyWords": "",
                "SpecialType": 0, "PortalId": "", "DisplayFields": fields,
            }, ensure_ascii=False)
            data = await _fetch_json(
                f"https://{slug}.zhiye.com/api/Jobad/GetJobAdPageList", method="POST",
                headers={"content-type": "application/json",
                         "origin": f"https://{slug}.zhiye.com",
                         "referer": f"https://{slug}.zhiye.com/social/jobs"},
                body=body)
            if not isinstance(data, dict) or data.get("Code") != 200:
                continue
            for job in data.get("Data") or []:
                item = _beisen_row(slug, company, job)
                if item["source_id"] and item["source_id"] not in seen:
                    seen.add(item["source_id"])
                    rows.append(item)
        except Exception:
            continue
    return rows


async def collect_moka(orgs) -> list[dict]:
    rows, seen = [], set()
    for org, company in orgs.items():
        try:
            url = (f"https://api.mokahr.com/api-platform/v1/jobs/{org}?"
                   + urllib.parse.urlencode({"mode": "social", "limit": PAGE_SIZE, "offset": 0}))
            data = await _fetch_json(url)
            if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
                continue
            for job in data["jobs"]:
                item = _moka_row(org, company, job)
                if item["source_id"] and item["source_id"] not in seen:
                    seen.add(item["source_id"])
                    rows.append(item)
        except Exception:
            continue
    return rows


async def collect_nowcoder() -> list[dict]:
    text = await _fetch_text(NOWCODER_JOBS)
    rows = parse_nowcoder(text)
    if not rows:
        rows = parse_nowcoder(await _fetch_text(NOWCODER_JOBS))
    seen, out = set(), []
    for item in rows:
        if item["source_id"] in seen:
            continue
        seen.add(item["source_id"])
        out.append(item)
    return out


async def collect_v2ex() -> list[dict]:
    data = await _fetch_json(V2EX_JOBS)
    out = []
    for topic in data if isinstance(data, list) else []:
        tid = topic.get("id")
        if not tid:
            continue
        out.append(_row(
            source="v2ex", source_id=str(tid), company="", title=topic.get("title") or "",
            description=strip_html(topic.get("content") or ""),
            published_at=_iso_utc(topic.get("created")),
            url=topic.get("url") or f"https://www.v2ex.com/t/{tid}",
        ))
    return out


async def collect_all(on_progress=None) -> tuple[list[dict], dict]:
    reset_fetch_count()
    sources = [
        ("tencent", "腾讯", lambda: collect_tencent(KEYWORDS)),
        ("meituan", "美团", lambda: collect_meituan(KEYWORDS)),
        ("beisen", "北森", lambda: collect_beisen(BEISEN_TENANTS)),
        ("moka", "Moka", lambda: collect_moka(MOKA_ORGS)),
        ("nowcoder", "牛客", collect_nowcoder),
        ("v2ex", "V2EX", collect_v2ex),
    ]
    rows, stats, seen = [], {}, set()
    for i, (key, label, fn) in enumerate(sources):
        if on_progress:
            await on_progress(f"正在采集：{label}（{i + 1}/{len(sources)}）",
                              10 + int(40 * i / len(sources)), "")
        try:
            got = await fn()
            stats[key] = {"count": len(got)}
            for item in got:
                k = (item.get("source"), item.get("source_id"))
                if item.get("source_id") and k not in seen:
                    seen.add(k)
                    rows.append(item)
        except Exception as exc:
            stats[key] = {"count": 0, "error": str(exc)[:160]}
    return rows, stats


# ── 分类规则（与 scripts/market/classify_market.py 对齐） ────────────────

DIRECTIONS = {
    "推荐/搜索/广告": ["推荐算法", "推荐系统", "召回", "排序", "ctr", "广告算法", "广告策略",
                        "竞价", "信息流", "搜索算法", "搜索推荐", "ranking", "recommend",
                        "advertising", "ad ranking"],
    "CV/多模态": ["计算机视觉", "视觉算法", "图像算法", "目标检测", "图像分割", "ocr", "多模态",
                  "视频生成", "aigc", "图像", "computer vision", "vision", "multimodal",
                  "detection", "segmentation", "image"],
    "语音/音频": ["语音识别", "语音合成", "声学", "音频算法", "asr", "tts", "speech", "audio",
                  "声纹", "降噪"],
    "NLP/LLM": ["nlp", "自然语言", "预训练", "微调", "语言模型", "transformer", "tokenizer",
                "文本生成", "对话系统", "大模型算法", "llm算法", "大模型训练", "llm训练",
                "基座模型", "foundation model"],
    "运筹/决策": ["运筹", "优化算法", "调度", "路径规划", "强化学习", "决策优化",
                  "operations research", "optimization", "scheduling", "reinforcement"],
    "自驾/机器人": ["自动驾驶", "感知算法", "规划控制", "slam", "机器人", "无人车",
                    "autonomous", "robotics", "perception", "motion planning"],
    "数据分析": ["数据分析", "数据挖掘", "指标体系", "归因", "bi", "sql", "数据仓库",
                 "数据开发", "ab测试", "a/b", "漏斗", "留存", "数据洞察", "data analyst",
                 "data consultant", "data engineer", "data analytics", "data management",
                 "data architect", "data specialist", "analytics", "business intelligence"],
    "数据科学/实验建模": ["数据科学", "data scientist", "data science", "统计建模", "实验设计",
                         "实验分析", "因果推断", "causal inference", "预测模型", "forecasting",
                         "假设检验", "回归", "时间序列", "统计", "modeling", "建模"],
    "机器学习工程/MLOps": ["机器学习工程", "机器学习平台", "ml engineer", "machine learning engineer",
                          "mlops", "特征工程", "模型部署", "模型上线", "模型生命周期",
                          "分布式训练", "模型压缩", "serving", "inference", "pipeline", "ml platform"],
    "数据运营/增长分析": ["数据运营", "增长分析", "用户增长", "增长策略", "运营分析", "数据质量",
                         "指标运营", "数据治理", "看板", "dashboard", "growth", "data operations",
                         "数据监控", "业务监控"],
    "商业分析/经营分析": ["商业分析", "经营分析", "战略分析", "业务分析", "策略分析", "商业策略",
                          "经营策略", "business analyst", "strategy", "commercial analysis"],
    "AI 应用/大模型工程": ["ai应用", "ai 应用", "大模型应用", "llm应用", "rag", "agent", "智能体",
                           "ai产品", "ai工程", "prompt工程", "模型评测", "应用算法", "大模型工程",
                           "llm工程", "ai解决方案", "ai application", "llm application", "genai",
                           "生成式"],
    "AI Infra/推理工程": ["ai infra", "ai基础设施", "推理工程", "推理优化", "推理加速", "训练框架",
                          "gpu", "cuda", "算子", "编译器", "triton", "vllm", "tensorrt", "模型服务",
                          "高性能计算", "hpc"],
}

FAMILY = {
    "推荐/搜索/广告": "算法工程", "CV/多模态": "算法工程", "语音/音频": "算法工程",
    "NLP/LLM": "算法工程", "运筹/决策": "算法工程", "自驾/机器人": "算法工程",
    "数据科学/实验建模": "数据科学", "机器学习工程/MLOps": "数据科学",
    "数据分析": "分析", "数据运营/增长分析": "分析", "商业分析/经营分析": "分析",
    "AI 应用/大模型工程": "AI 工程", "AI Infra/推理工程": "AI 工程",
}

TECH = ("算法", "工程师", "研发", "开发", "数据", "模型", "架构", "科学", "分析", "研究",
        "专家", "技术", "平台")
NON_TECH = ("产品经理", "运营", "销售", "市场", "设计", "客服", "招聘", "hr", "财务", "法务",
            "行政", "品牌", "营销", "商务", "融资", "投资", "审计", "风控")
TARGET_ROLE = ("数据分析", "数据科学", "数据挖掘", "算法", "工程师", "研发", "开发", "科学家",
               "研究员", "分析师", "架构师", "data analyst", "data scientist", "data engineer",
               "machine learning", "ml engineer", "research scientist", "software engineer")
NON_TARGET_TITLE = ("data center", "facility", "technician", "tax", "finance", "accounting",
                    "sales", "marketing", "recruiter", "customer service", "support", "legal",
                    "administrative", "operations manager", "数据中心", "机房", "税务", "会计",
                    "销售", "市场", "客服", "行政", "法务", "招聘", "融资", "投资", "审计",
                    "风控", "证券", "基金")
BOUNDARY = {"bi", "cv", "rag", "ctr", "asr", "tts", "nlp", "llm", "sql", "ocr", "ai"}
_BOUNDARY_RE = {k: re.compile(rf"(?<![a-z0-9]){re.escape(k)}(?![a-z0-9])")
                for k in BOUNDARY}
_DIRECTION_KEYWORDS = {
    direction: [(kw, kw.lower(), _BOUNDARY_RE.get(kw.lower())) for kw in keywords]
    for direction, keywords in DIRECTIONS.items()
}


def count_hits(low: str, keywords) -> dict[str, int]:
    out = {}
    for kw, key, pattern in keywords:
        n = len(pattern.findall(low)) if pattern else low.count(key)
        if n:
            out[kw] = n
    return out


def classify_row(row: dict, min_score: int = 3, min_dir_score: int = 2, margin: int = 1) -> dict:
    title_only = (row.get("title") or "").lower()
    title_part = f"{title_only} {(row.get('category') or '').lower()}"
    body_part = f"{row.get('description') or ''} {row.get('requirement') or ''}".lower()
    scores, hits = {}, {}
    for direction, keywords in _DIRECTION_KEYWORDS.items():
        title_hits = count_hits(title_part, keywords)
        body_hits = count_hits(body_part, keywords)
        score = 3 * sum(title_hits.values()) + sum(min(n, 3) for n in body_hits.values())
        if score:
            scores[direction] = score
            hits[direction] = sorted(set(title_hits) | set(body_hits))[:6]

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    directions = [d for d, s in ranked if s >= min_dir_score]
    top = ranked[0][1] if ranked else 0
    second = ranked[1][1] if len(ranked) > 1 else 0

    title_has_tech = any(t in title_only for t in TECH)
    title_non_tech = any(t in title_only for t in NON_TECH)
    target_role = any(t in title_only for t in TARGET_ROLE)
    non_target_title = any(t in title_only for t in NON_TARGET_TITLE)
    role_conflict = title_non_tech and title_has_tech
    excluded_reason = ""
    if non_target_title and not target_role:
        excluded_reason = "non_target_role"
    elif not directions:
        excluded_reason = "no_direction_hit"
    elif title_non_tech and not title_has_tech:
        excluded_reason = "non_target_role"

    reasons = []
    if top == 0:
        reasons.append("no_hit")
    if top < min_score:
        reasons.append("low_score")
    if second and (top - second) <= margin and top < 12:
        reasons.append("ambiguous")
    if len(directions) >= 3 and top < 10:
        reasons.append("multi_direction")
    if not (row.get("description") or row.get("requirement")):
        reasons.append("no_body")
    if role_conflict:
        reasons.append("role_conflict")

    return {
        **row,
        "directions": directions,
        "primary_direction": directions[0] if directions else None,
        "family": FAMILY.get(directions[0]) if directions else None,
        "relevant": not excluded_reason,
        "excluded_reason": excluded_reason,
        "scores": dict(ranked),
        "keyword_hits": hits,
        "needs_review": bool(reasons),
        "review_reason": ",".join(reasons),
        "classifier": "rules",
    }


# ── 清洗与采样（与 clean_jd.py / sample_market.py 对齐） ────────────────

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

MARKERS = ("BOSS 安全提示", "BOSS直聘严禁", "竞争力分析", "看过该职位的人还看了", "精选职位",
           "登录BOSS直聘", "京ICP备", "页面更新时间", "企业服务热线", "发送验证码", "扫描成功",
           "BOSS直聘APP", "我是BOSS", "更多在线牛人", "公司介绍", "工商信息", "更多职位")
TAIL = re.compile(r"\n[\u4e00-\u9fa5A-Za-z·]{2,8}\s*\n(?:[^\n]*?(?:活跃|在线)\s*\n)?\s*[^\n]{0,40}\n·\n[^\n]{1,15}\s*$")
FIELD_BAND = {"在校/应届": "校招", "经验不限": "0-3", "1年以内": "0-3", "1-3年": "0-3",
              "3-5年": "3-5", "5-10年": "5-10", "10年以上": "10+"}


def clean(text: str) -> str:
    text = text or ""
    ends = [text.find(m) for m in MARKERS if m in text]
    text = text[:min(ends)] if ends else text
    return TAIL.sub("", text).strip()


def exp_band(row: dict) -> tuple[str, str]:
    band = FIELD_BAND.get(str(row.get("experience") or ""))
    if band:
        return band, "field"
    text = f"{row.get('title', '')} {row.get('requirement', '')} {row.get('description', '')}".lower()
    if re.search(r"应届|在校生|校招|毕业时间|20\d\d届|秋招|春招", text):
        return "校招", "text"
    if re.search(r"经验不限|不限经验|无需经验", text):
        return "0-3", "text"
    m = re.search(r"(\d+)\s*[-~至到]\s*(\d+)\s*年", text) or re.search(r"(\d+)\s*年(?:以上|及以上|\+)|至少\s*(\d+)\s*年", text)
    if m:
        n = int(m.group(1) or m.group(2))
        return ("0-3" if n < 3 else "3-5" if n < 5 else "5-10" if n < 10 else "10+"), "text"
    if re.search(r"总监|director|principal|staff|十年|10\s*年", text):
        return "10+", "text"
    if re.search(r"资深|senior|专家|高级|lead|架构师", text):
        return "5-10", "text"
    if re.search(r"初级|junior|助理|实习|entry|工程师\s*i{1,2}\b", text):
        return "0-3", "text"
    if re.search(r"工程师\s*iii\b|engineer\s*iii\b|\bsr\.?\b", text):
        return "5-10", "text"
    return "3-5", "default"


def fill_city(row: dict) -> bool:
    if row.get("city") and row.get("cities"):
        return False
    loc = row.get("location") or ""
    cities: list[str] = []
    for _, city in sorted((loc.find(c), c) for c in CITY_TIER if c in loc):
        if city not in cities:
            cities.append(city)
    if cities:
        row["city"] = cities[0]
        row["cities"] = cities
    else:
        row["city"] = "海外" if re.search(r"[A-Za-z]", loc) else None
        row["cities"] = [row["city"]] if row["city"] else []
    return bool(row["city"])


def norm_title(text: str) -> str:
    text = re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", (text or "").lower())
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


def classify_all(rows: list[dict]) -> list[dict]:
    out = []
    for r in rows:
        r["description"] = clean(r.get("description"))
        r["requirement"] = clean(r.get("requirement"))
        fill_city(r)
        r["exp_band"], r["exp_band_source"] = exp_band(r)
        r["pool"] = "campus" if r["exp_band"] == "校招" else "social"
        out.append(classify_row(r))
    return out


def _direction_tokens(label: str) -> set[str]:
    return {t.strip() for t in re.split(r"[/、，,]", label or "") if t.strip()}


def demand_cells(personas) -> dict[tuple[str, str], int]:
    """全用户 persona → (方向, 城市) 需求格计数。"""
    cells: Counter = Counter()
    for persona in personas or []:
        base = (persona.get("target_base") or "").strip()
        if base.endswith("市") and base[:-1] in CITY_TIER:
            base = base[:-1]
        if not base:
            continue
        wanted: set[str] = set()
        for target in persona.get("target") or []:
            wanted |= _direction_tokens(target)
        for direction in DIRECTIONS:
            if _direction_tokens(direction) & wanted:
                cells[(direction, base)] += 1
    return dict(cells)


def _row_cities(row: dict) -> set[str]:
    return set(row.get("cities") or ([row["city"]] if row.get("city") else []))


def _row_directions(row: dict) -> set[str]:
    return set(row.get("directions") or ([row["primary_direction"]] if row.get("primary_direction") else []))


def sample_rows(classified: list[dict], *, total: int = 300, min_per_direction: int = 10,
                per_company_direction: int = 8, per_company: int = 30,
                demand: dict[tuple[str, str], int] | None = None, cell_min: int = 8):
    rows = [r for r in classified
            if r.get("relevant") and r.get("primary_direction")
            and r.get("pool") == "social" and not excluded(r)]

    counts = Counter(r["primary_direction"] for r in rows)
    total_count = sum(counts.values()) or 1
    quotas = {d: max(min_per_direction, round(total * n / total_count))
              for d, n in counts.items()}

    cells = {key: n for key, n in (demand or {}).items() if n > 0}
    for direction in {d for d, _ in cells}:
        if direction in quotas:
            quotas[direction] = max(
                quotas[direction], cell_min * sum(1 for d, _ in cells if d == direction))

    by_dir: dict[str, dict[str, dict[str, list[dict]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list)))
    for r in rows:
        by_dir[r["primary_direction"]][city_tier(r)][r.get("company") or "unknown"].append(r)

    selected: list[dict] = []
    per_cd: Counter = Counter()
    company_count: Counter = Counter()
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
    for direction, city in cells:
        tier = CITY_TIER.get(city, "unknown")
        if direction in tier_quota and tier in tier_quota[direction]:
            tier_quota[direction][tier] = max(tier_quota[direction][tier], cell_min)

    def accept(row: dict, direction: str, company: str, *, check_total: bool) -> bool:
        key = (company, norm_title(row.get("title")))
        if key in seen or per_cd[(direction, company)] >= per_company_direction:
            return False
        if check_total and company_count[company] >= per_company:
            return False
        seen.add(key)
        tier = city_tier(row)
        selected.append({**row, "sampled": True, "city_tier": tier})
        per_cd[(direction, company)] += 1
        company_count[company] += 1
        per_dir[direction] += 1
        per_dir_tier[(direction, tier)] += 1
        return True

    def cell_have(direction: str, city: str) -> int:
        return sum(1 for r in selected
                   if direction in _row_directions(r) and city in _row_cities(r))

    for (direction, city), users in sorted(cells.items(), key=lambda kv: (-kv[1], kv[0])):
        have = cell_have(direction, city)
        if have >= cell_min:
            continue
        grouped: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            if direction in _row_directions(row) and city in _row_cities(row):
                grouped[row.get("company") or "unknown"].append(row)
        while have < cell_min:
            progressed = False
            for company, items in grouped.items():
                if have >= cell_min:
                    break
                for row in items:
                    if (company, norm_title(row.get("title"))) in seen:
                        continue
                    if accept(row, direction, company, check_total=False):
                        have += 1
                        progressed = True
                    break
            if not progressed:
                break

    def take(direction: str, tier: str, company: str) -> bool:
        if per_dir[direction] >= quotas[direction]:
            return False
        if per_dir_tier[(direction, tier)] >= tier_quota[direction][tier]:
            return False
        if per_cd[(direction, company)] >= per_company_direction:
            return False
        if company_count[company] >= per_company:
            return False
        queue = queues[(direction, tier, company)]
        while idx[(direction, tier, company)] < len(queue):
            row = queue[idx[(direction, tier, company)]]
            idx[(direction, tier, company)] += 1
            if (company, norm_title(row.get("title"))) in seen:
                continue
            return accept(row, direction, company, check_total=True)
        return False

    for direction, tiers in by_dir.items():
        for tier in [t for t in TIER_ORDER if tiers.get(t)]:
            for company in tiers[tier]:
                take(direction, tier, company)

    progress = True
    while progress:
        progress = False
        for direction, tiers in by_dir.items():
            for tier in [t for t in TIER_ORDER if tiers.get(t)]:
                for company in tiers[tier]:
                    if take(direction, tier, company):
                        progress = True

    coverage = []
    for (direction, city), users in sorted(cells.items()):
        have = cell_have(direction, city)
        coverage.append({"direction": direction, "city": city, "users": users,
                         "need": cell_min, "have": have})
    summary = {
        "raw": len(classified),
        "filtered": len(rows),
        "sampled": len(selected),
        "by_direction": {d: sum(1 for r in selected if r["primary_direction"] == d)
                         for d in sorted(by_dir)},
        "demand_cells": coverage,
        "shortages": [c for c in coverage if c["have"] < c["need"]],
    }
    return rows, selected, summary


async def collect_demand(shortages, progress=None, max_fetches: int = MAX_FETCHES) -> list[dict]:
    """只为缺口需求格按城市定向补采（美团城市过滤）。"""
    out: list[dict] = []
    codes: dict[str, str] = {}
    queried: set[tuple[str, str]] = set()
    ordered = sorted(shortages, key=lambda c: (
        c.get("have", 0) - c.get("need", 0), -c.get("users", 0), c["direction"], c["city"]))
    for cell in ordered:
        if _fetch_count >= max_fetches:
            break
        city = cell["city"]
        keywords = DIRECTION_KEYWORDS.get(cell["direction"]) or ()
        if not keywords or city not in CITY_TIER:
            continue
        if city not in codes:
            if _fetch_count >= max_fetches:
                break
            try:
                codes[city] = await meituan_city_code(city)
            except Exception:
                codes[city] = ""
        code = codes[city]
        if not code:
            continue
        for keyword in keywords:
            if _fetch_count >= max_fetches:
                break
            if (code, keyword) in queried:
                continue
            queried.add((code, keyword))
            try:
                out.extend(await collect_meituan_query(keyword, code))
            except Exception:
                continue
        if progress:
            await progress("正在为缺口需求格定向补采…", 85,
                           f"{city} · {cell['direction']} 缺口 {cell['need'] - cell['have']} 条")
    return out


async def finish(rows: list[dict], source_stats: dict, *, demand=None, on_progress=None,
                 max_fetches: int = MAX_FETCHES):
    async def progress(phase: str, pct: int, detail: str = ""):
        if on_progress:
            await on_progress(phase, pct, detail)

    if not rows:
        raise RuntimeError("没有采集到岗位；检查上游接口是否可达")
    await progress("正在按方向分类…", 60, f"共 {len(rows)} 条")
    classified = classify_all(rows)
    await progress("正在按采样规则挑选代表岗位…", 80,
                   f"相关 {sum(1 for r in classified if r.get('relevant'))} 条")
    _, selected, summary = sample_rows(classified, demand=demand)
    shortages = summary.get("shortages") or []
    if shortages and _fetch_count < max_fetches:
        await progress("正在为缺口需求格定向补采…", 85, f"缺口 {len(shortages)} 个格子")
        extra = await collect_demand(shortages, progress, max_fetches=max_fetches)
        known = {(r.get("source"), r.get("source_id")) for r in rows if r.get("source_id")}
        new_rows = []
        for row in extra:
            key = (row.get("source"), row.get("source_id"))
            if row.get("source_id") and key not in known:
                known.add(key)
                new_rows.append(row)
        if new_rows:
            rows.extend(new_rows)
            source_stats["demand"] = {"count": len(new_rows)}
            await progress("正在按方向分类…", 90, f"补采 {len(new_rows)} 条")
            classified = classify_all(rows)
            await progress("正在按采样规则挑选代表岗位…", 93, "")
            _, selected, summary = sample_rows(classified, demand=demand)
    if not selected:
        raise RuntimeError("没有符合采样规则的岗位")
    return selected, {**summary, "sources": source_stats}


async def run(on_progress=None, personas=None):
    async def progress(phase: str, pct: int, detail: str = ""):
        if on_progress:
            await on_progress(phase, pct, detail)

    demand = demand_cells(personas)
    rows, source_stats = await collect_all(progress)
    return await finish(rows, source_stats, demand=demand, on_progress=on_progress)
