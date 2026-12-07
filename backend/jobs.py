"""Jobs 领域：搜索结果持久化与查询。

单文件 data/boss_jobs.json（已 gitignore）：jobs 按 id 去重合并、新批次覆盖旧值，
batches 追加记录每次采集的关键词、来源与意向快照。

HTTP 层不在这里：Worker 侧只读 API 在 api_read.py（入口路由表在
entrypoint_worker.py），本模块只留领域函数。
"""

import os
import time
import json
from pathlib import Path

from persona import TARGET_KEYS, get_persona
from utils import load_file, save_file, store_get

# 离线管线服务于单个账号：产物落 data/<用户>/，与 R2 上的命名空间一致。
# 默认 lbb；给别的账号跑离线脚本就 ARGUS_USER=xxx python3 …（Worker 侧由 cookie 决定）。
USER = os.environ.get("ARGUS_USER", "lbb")

STORE = Path(__file__).resolve().parents[1] / "data" / USER / "boss_jobs.json"
CAREERS = Path(__file__).resolve().parents[1] / "data" / USER / "careers.json"

# 共享池：Worker 从 R2 _shared/market_jobs.jsonl 读（入口灌进 store）；离线回落到
# 本地产物，方便本地起 Worker 前先看到真实数据。
MARKET_KEY = "_shared/market_jobs.jsonl"
MARKET_LOCAL = Path(__file__).resolve().parents[1] / "market" / "sampled_final" / "all_social.jsonl"


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def _load() -> dict:
    """读快照。Worker 模式 load_file 命中 store，离线读本地文件。"""
    return load_file(STORE) or {"updated_at": "", "batches": [], "jobs": {}}


def normalize(raw: dict, source: str) -> dict:
    return {
        "id": raw.get("encrypt_job_id") or raw.get("link") or raw["title"],
        "title": raw["title"],
        "company": raw.get("company") or raw.get("boss_name") or "",
        "salary": raw.get("salary", ""),
        "location": raw.get("location", ""),
        "tags": raw.get("tags", ""),
        "link": raw.get("link") or raw.get("job_link") or "",
        "source": source,
        "collected_at": _now(),
        "jd": raw.get("jd", ""),
        "skill_tags": raw.get("skill_tags", []),
        "boss_active_status": raw.get("boss_active_status", ""),
        # 下面这些 map_api_job 一直在返回，只是此前没存，详情页用得上
        "boss_title": raw.get("boss_title", ""),
        "company_scale": raw.get("company_scale", ""),
        "company_stage": raw.get("company_stage", ""),
        "company_industry": raw.get("company_industry", ""),
        "job_labels": raw.get("job_labels", ""),
        "skills": raw.get("skills", ""),
        "welfare": raw.get("welfare", ""),
        "company_link": raw.get("company_link", ""),
    }


def save_snapshot(cards: list[dict], keyword: str) -> None:
    filtered = [c for c in cards if c.get("jd")]
    persona = get_persona()
    store = {
        "updated_at": _now(),
        "batches": [{"keyword": keyword, "source": filtered[0]["source"] if filtered else "", "count": len(filtered), "persona_target": {k: persona.get(k) for k in TARGET_KEYS}, "at": _now()}],
        "jobs": {c["id"]: c for c in filtered},
    }
    STORE.parent.mkdir(exist_ok=True)
    save_file(STORE, store)


def _market_rows() -> list[dict]:
    text = store_get(MARKET_KEY)
    if text is None and MARKET_LOCAL.exists():
        text = MARKET_LOCAL.read_text(encoding="utf-8")
    if not text:
        return []
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _market_card(row: dict) -> dict:
    """共享池记录 → 前端卡片/详情页认的字段（源是 raw/normalized 命名）。"""
    sid = row.get("source_id") or row.get("url") or row.get("title", "")
    return {
        "id": f"{row.get('source', '')}:{sid}",
        "title": row.get("title", ""),
        "company": row.get("company", ""),
        "salary": row.get("salary", ""),
        "location": row.get("location") or row.get("city", ""),
        "tags": row.get("job_labels") or row.get("category", ""),
        "link": row.get("url", ""),
        "source": row.get("source", ""),
        "collected_at": (row.get("collected_at") or "")[:10],
        "jd": "\n\n".join(x for x in (row.get("description"), row.get("requirement")) if x),
        "company_scale": row.get("company_scale", ""),
        "company_stage": row.get("company_stage", ""),
        "company_industry": row.get("company_industry", ""),
        "job_labels": row.get("job_labels", ""),
        "skills": row.get("skills", ""),
        "welfare": row.get("welfare", ""),
        "boss_title": row.get("boss_title", ""),
        "boss_active_status": row.get("boss_active_status", ""),
    }


def market_cards() -> dict:
    """共享池按 Persona 求职意向过滤：主方向命中 + 城市（若填了）。"""
    persona = get_persona()
    targets = set(persona.get("target") or [])
    base = persona.get("target_base") or ""
    rows = _market_rows()
    picked = [
        _market_card(row) for row in rows
        if row.get("primary_direction") in targets and (not base or row.get("city") == base)
    ]
    updated = max((r.get("collected_at", "") for r in rows), default="")[:10]
    return {"updated_at": updated, "total": len(rows), "jobs": picked}


def career_documents() -> dict:
    """Career 页数据：careers.json 逐成员回填 boss_jobs 的完整岗位。

    成员只有 job_id/company/title，缺 salary 与 location，画不出卡片：按 id 回填，
    页面拿到即可渲染。快照里消失的成员回落到 Career 内的 company/title 与
    belongs_note，不报错——Career 定义是人可编辑的地基，不该被快照漂移带着走。
    """
    doc = load_file(CAREERS)
    if not doc:
        return {"careers": []}
    jobs = _load()["jobs"]
    return {
        **doc,
        "careers": [
            {**f, "jobs": [{**j, **jobs.get(j["job_id"], {}), "id": j["job_id"]}
                           for j in f.get("jobs", [])]}
            for f in doc.get("careers", [])
        ],
    }
