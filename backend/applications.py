"""投递记录：用户贴过的 JD、我们挑的简历、生成的开场白，以及现在的进度。

**这是工具的脚手架，不是要用户维护的 CRM。** 用户贴 JD 时我们顺手记一笔，
他什么都不用做；下次贴同一个 JD 会归并到同一条，说「约面了」时按这条给准备。
记录只服务当下这一次对话，不催、不统计、不考核。

存储 data/<用户>/applications.json，覆盖式；超过上限丢最旧的，避免无限长。
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from pathlib import Path

from utils import load_file, save_file_async

USER = os.environ.get("ARGUS_USER", "lbb")
STORE = Path(__file__).resolve().parents[1] / "data" / USER / "applications.json"

MAX_RECORDS = 200      # 上限：超了丢最旧的，防止单文件无限长
JD_KEEP = 4000         # 存多长 JD：够在「投过的岗位」里看完整 JD，又不把文件撑太大
MATCH_TEXT = 600       # 算相似度只看前 600 字，压住 pyodide 的 10ms CPU
SHINGLE = 3            # 3-gram 集合，中文短片段也能对上
SIM_THRESHOLD = 0.7    # 同一 JD 重贴/轻微编辑的相似度线
RECENT_FOR_MATCH = 20  # 只在最近 20 条里算相似度，不跟全库硬碰

_FIELDS = ("id", "company", "title", "resume", "status", "round", "created_at", "updated_at")


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").strip())


def _shingles(text: str) -> set[str]:
    s = _norm(text)[:MATCH_TEXT]
    if not s:
        return set()
    return {s[i:i + SHINGLE] for i in range(max(0, len(s) - SHINGLE + 1))} or {s}


def _similarity(a: str, b: str) -> float:
    """3-gram 集合的 Jaccard：O(n)，比逐字符编辑距离便宜，够分辨同一 JD。"""
    sa, sb = _shingles(a), _shingles(b)
    union = sa | sb
    return len(sa & sb) / len(union) if union else 0.0


def _hash(text: str) -> str:
    return hashlib.sha1(_norm(text).encode("utf-8")).hexdigest()[:16]


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


def _load() -> list[dict]:
    return list((load_file(STORE) or {}).get("records") or [])


def _summary(r: dict) -> dict:
    return {k: r.get(k) for k in _FIELDS}


def _find(records: list[dict], jd: str, h: str) -> dict | None:
    """先认 id（归一化后完全一致），再在最近若干条里找最像的。"""
    for r in records:
        if r.get("id") == h:
            return r
    best, score = None, 0.0
    for r in records[-RECENT_FOR_MATCH:]:
        s = _similarity(jd, r.get("jd", ""))
        if s > score:
            best, score = r, s
    return best if score >= SIM_THRESHOLD else None


async def record(jd: str, *, resume: str = "", greeting: str = "",
                 company: str = "", title: str = "") -> dict:
    """记一笔投递；同一个 JD 重贴会归并到同一条并更新内容。返回该条摘要。"""
    jd = (jd or "").strip()
    if not jd:
        return {"status": "error", "detail": "JD 为空"}
    h = _hash(jd)
    records = _load()
    hit = _find(records, jd, h)
    now = _now()
    if hit:
        hit.update({
            "resume": resume or hit.get("resume", ""),
            "greeting": greeting or hit.get("greeting", ""),
            "company": company or hit.get("company", ""),
            "title": title or hit.get("title", ""),
            "updated_at": now,
        })
        if len(jd) > len(hit.get("jd", "")):
            hit["jd"] = jd[:JD_KEEP]
    else:
        hit = {"id": h, "jd": jd[:JD_KEEP], "company": company, "title": title,
               "resume": resume, "greeting": greeting, "status": "greeting", "round": None,
               "created_at": now, "updated_at": now}
        records.append(hit)
        if len(records) > MAX_RECORDS:
            del records[:-MAX_RECORDS]
    await save_file_async(STORE, {"records": records})
    return {"status": "ok", "application": _summary(hit)}


def recent(limit: int = 8) -> dict:
    """最近的投递摘要，新的在前。用户问投过什么、或说约面了没贴 JD 时用。"""
    rows = _load()[-limit:][::-1]
    return {"status": "ok", "applications": [_summary(r) for r in rows]}


def cards(limit: int = 50) -> dict:
    """Jobs 页「投过的岗位」卡片：比 recent 多带 JD 与开场白，只读。"""
    out = []
    for r in _load()[-limit:][::-1]:
        row = _summary(r)
        row["jd"] = r.get("jd", "")
        row["greeting"] = r.get("greeting", "")
        out.append(row)
    return {"status": "ok", "applications": out}


def get(record_id: str) -> dict:
    """读单条全文（含 JD 与当时的开场白），供准备面试时取 JD。"""
    for r in _load():
        if r.get("id") == record_id:
            return {"status": "ok", "application": r}
    return {"status": "error", "detail": f"没有 {record_id} 这条记录"}


async def set_status(record_id: str, status: str, round: int | None = None) -> dict:
    """改进度：greeting / interview / offer / rejected，可带第几面。"""
    records = _load()
    rec = next((r for r in records if r.get("id") == record_id), None)
    if rec is None:
        return {"status": "error", "detail": f"没有 {record_id} 这条记录"}
    rec["status"] = status
    if round is not None:
        rec["round"] = round
    rec["updated_at"] = _now()
    await save_file_async(STORE, {"records": records})
    return {"status": "ok", "application": _summary(rec)}
