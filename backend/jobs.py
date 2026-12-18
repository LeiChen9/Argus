"""Jobs 领域：搜索结果持久化与查询。

单文件 data/boss_jobs.json（已 gitignore）：jobs 按 id 去重合并、新批次覆盖旧值，
batches 追加记录每次采集的关键词、来源与意向快照。

HTTP 层不在这里：Worker 侧只读 API 在 api_read.py（入口路由表在
entrypoint_worker.py），本模块只留领域函数。
"""

import os
import re
import time
import json
from datetime import datetime, timezone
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
REFRESH_KEY = "_shared/market_refresh.json"
REFRESH_COOLDOWN = 24 * 3600
MARKET_LOCAL = Path(__file__).resolve().parents[1] / "market" / "sampled_final" / "all_social.jsonl"

ONLINE_FRESH_DAYS = 3
CELL_MIN = 8
STALE_DAYS = 14
REMOVE_DAYS = 30
SHARED_USER = "__shared__"


def refresh_key(user: str) -> str:
    return REFRESH_KEY if user == SHARED_USER else f"users/{user}/jobs_refresh.json"


def pool_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(value) -> float:
    if not value:
        return 0.0
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        try:
            return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            return 0.0


def _age_days(row: dict, now: float | None = None) -> float:
    last = _parse_ts(row.get("last_seen_at") or row.get("collected_at")
                     or row.get("first_seen_at"))
    if not last:
        return 0.0
    return max(0.0, (now or time.time()) - last) / 86400


def row_key(row: dict) -> str:
    return (f"{row.get('source', '')}:{row.get('source_id', '')}"
            if row.get("source_id") else
            row.get("url") or f"{row.get('company', '')}:{row.get('title', '')}")


def row_cities(row: dict) -> set[str]:
    cities = {c for c in (row.get("cities") or []) if c}
    if row.get("city"):
        cities.add(row["city"])
    return cities


def row_directions(row: dict) -> list[str]:
    dirs = row.get("directions") or []
    return dirs if dirs else ([row["primary_direction"]] if row.get("primary_direction") else [])


def row_matches_direction(row: dict, direction: str) -> bool:
    wanted = direction_tokens(direction)
    return any(direction_tokens(d) & wanted for d in row_directions(row))


def is_fresh(row: dict, days: float = ONLINE_FRESH_DAYS, now: float | None = None) -> bool:
    return row.get("status") != "removed" and _age_days(row, now) <= days


def demand_signature(targets, base: str) -> str:
    return json.dumps({"base": (base or "").strip(), "target": sorted(set(targets or []))},
                      ensure_ascii=False, sort_keys=True)


def coverage_gaps(rows: list[dict], targets, base: str, directions,
                  need: int = CELL_MIN, days: float = ONLINE_FRESH_DAYS,
                  now: float | None = None) -> list[dict]:
    city = (base or "").strip()
    if city.endswith("市"):
        city = city[:-1]
    gaps = []
    for direction in directions:
        if not direction_hit(direction, targets or ()):
            continue
        have = sum(
            1 for row in rows
            if is_fresh(row, days, now)
            and row_matches_direction(row, direction)
            and city in row_cities(row)
        )
        if have < need:
            gaps.append({"direction": direction, "city": city, "have": have,
                         "need": need, "users": 1})
    return sorted(gaps, key=lambda c: (c["have"] - c["need"], c["direction"]))


def loads_market(text: str | None) -> list[dict]:
    return [json.loads(line) for line in (text or "").splitlines() if line.strip()]


def dumps_market(rows: list[dict]) -> str:
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def merge_market_rows(existing: list[dict], collected: list[dict],
                      selected_keys: set[str], now: str | None = None) -> tuple[list[dict], dict]:
    now = now or pool_now()
    indexed = {row_key(row): dict(row) for row in existing if row_key(row)}
    order = list(dict.fromkeys(row_key(row) for row in existing if row_key(row)))
    stats = {"added": 0, "updated": 0}
    for row in collected:
        key = row_key(row)
        if not key:
            continue
        old = indexed.get(key)
        if old is not None:
            merged = {**old, **row}
            merged["first_seen_at"] = (old.get("first_seen_at") or old.get("last_seen_at")
                                       or old.get("collected_at") or now)
            merged["last_seen_at"] = now
            merged["status"] = "active"
            indexed[key] = merged
            stats["updated"] += 1
        elif key in selected_keys:
            indexed[key] = {**row, "first_seen_at": now, "last_seen_at": now,
                            "status": "active"}
            order.append(key)
            stats["added"] += 1
    return [indexed[k] for k in order], stats


def prune_market_rows(rows: list[dict], now: str | None = None) -> tuple[list[dict], dict]:
    now = now or pool_now()
    now_ts = _parse_ts(now)
    stats = {"stale": 0, "removed": 0}
    out = []
    for row in rows:
        row = dict(row)
        age = _age_days(row, now_ts)
        if row.get("status") != "removed":
            if age > REMOVE_DAYS:
                row["status"] = "removed"
                row["removed_at"] = now
                stats["removed"] += 1
            elif age > STALE_DAYS:
                row["status"] = "stale"
                stats["stale"] += 1
        out.append(row)
    return out, stats


def live_market_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("status") != "removed"]


def liveness_candidates(rows: list[dict], targets, base: str, limit: int = 6) -> list[dict]:
    city = (base or "").strip().removesuffix("市")

    def score(row):
        return (0 if any(direction_hit(d, targets or ()) for d in row_directions(row))
                and (not city or city in row_cities(row)) else 1,
                _parse_ts(row.get("last_checked_at")), _parse_ts(row.get("last_seen_at")))

    picked = [r for r in rows if r.get("status") != "removed" and str(r.get("url") or "").startswith("http")]
    return sorted(picked, key=score)[:limit]


def mark_liveness(rows: list[dict], key: str, removed: bool,
                  now: str | None = None) -> None:
    now = now or pool_now()
    for row in rows:
        if row_key(row) != key:
            continue
        row["last_checked_at"] = now
        if removed:
            row["status"] = "removed"
            row["removed_at"] = now
        return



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


def market_rows() -> list[dict]:
    text = store_get(MARKET_KEY)
    if text is None and MARKET_LOCAL.exists():
        text = MARKET_LOCAL.read_text(encoding="utf-8")
    return loads_market(text)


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


def direction_tokens(label: str) -> set[str]:
    """方向标签拆成原子词：池里写「商业分析/经营分析」，用户意向可能只填其中一个。"""
    return {t.strip() for t in re.split(r"[/、，,]", label or "") if t.strip()}


def direction_hit(row_dir: str, targets) -> bool:
    """岗位池方向与用户意向是否有交集；意向为空时不命中（保持原有口径）。"""
    wanted = {t for target in targets or () for t in direction_tokens(target)}
    return bool(direction_tokens(row_dir) & wanted)


def market_cards() -> dict:
    """共享池按 Persona 求职意向过滤：任一方向命中 + 城市（若填了）。"""
    persona = get_persona()
    targets = persona.get("target") or []
    base = persona.get("target_base") or ""
    rows = live_market_rows(market_rows())
    picked = [
        _market_card(row) for row in rows
        if any(direction_hit(d, targets) for d in row_directions(row))
        and (not base or row.get("city") == base or base in (row.get("cities") or []))
    ]
    updated = max((r.get("last_seen_at") or r.get("collected_at", "") for r in rows),
                  default="")[:10]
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
