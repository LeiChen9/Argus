"""Worker 侧只读 API：领域函数 → HTTP 响应的一层薄包装。

数据已由 entrypoint_worker._refresh 灌进 utils 的 store（每数据请求前 R2
全量拉取），这里只管取出来拼 Response——读哪份、怎么拼全是领域模块的事
（jobs.market_cards / resume.list_resumes / persona.get_persona），本文件不含
业务判断。写路径（persona 上传、简历编辑、chat 会话）不在这里，见后续切片。
"""

from workers import Response

import applications
import json
import jobs
import persona
import resume
import stage


def _json(payload, status: int = 200):
    return Response.json(payload, status=status)


def jobs_list():
    return _json(jobs.market_cards())


def applications_list():
    """Jobs 页「投过的岗位」：最近贴过的 JD 卡片（新在前），只读。"""
    return _json(applications.cards(limit=50))


def application_get(record_id: str):
    res = applications.get(record_id)
    if res.get("status") != "ok":
        return _json({"detail": res.get("detail", "没有这条记录")}, status=404)
    return _json(res)


def careers_list():
    return _json(jobs.career_documents())


def resumes_list():
    return _json({"resumes": resume.list_resumes()})


async def resumes_list_ensured():
    """GET /api/resumes 的实际语义：先补齐每个 Career 的底稿再列（与从前
    FastAPI 版的 ensure_all 一致）。Worker 侧底稿也落 R2，零 LLM。
    母版简历排在最前——它是所有定制简历的来源，也由同一套编辑工具维护。"""
    rows = await resume.ensure_all()
    md = persona.master_document()
    if md:
        rows.insert(0, {k: md.get(k, "") for k in ("career_id", "career_name", "updated_at")}
                    | {"verdict": "", "one_line": "", "needs_mining": [],
                       "edits_count": len(md.get("edits") or [])})
    return _json({"resumes": rows})


def resumes_get(career_id: str):
    if career_id == persona.MASTER_ID:
        doc = persona.master_document()
        return _json(doc) if doc else _json({"detail": "还没有母版简历"}, status=404)
    try:
        doc = resume.document(career_id)
    except ValueError as e:
        return _json({"detail": str(e)}, status=400)
    if not doc:
        return _json({"detail": f"{career_id} 还没有简历"}, status=404)
    return _json(doc)


def persona_get():
    return _json(persona.get_persona())


async def me(user: str):
    """Me 页的数据：我是谁 + 我这个账号烧了多少 token（按模型分）。

    usage.json 由 Worker 在每轮对话结束时累加（见 entrypoint._merge_usage），
    这里只读。
    """
    import utils
    from workers import env as workers_env

    try:
        obj = await workers_env.DATA.get(utils.user_prefix() + "usage.json")
        usage = json.loads(await obj.text()) if obj is not None else {}
    except Exception:
        usage = {}
    data = persona.get_persona() or {}
    resumes = resume.list_resumes()
    master = persona.master_document()
    if master:
        resumes = [*resumes, {"career_id": master["career_id"], "career_name": master["career_name"],
                              "updated_at": master.get("updated_at") or "",
                              "verdict": (master.get("review") or {}).get("verdict") or ""}]
    latest = max(resumes, key=lambda r: r.get("updated_at") or "", default={})
    apps = applications.recent(limit=200).get("applications") or []
    summary = {
        "resume_count": len(resumes),
        "resume_latest": latest.get("career_name") or "",
        "resume_updated": latest.get("updated_at") or "",
        "resume_verdict": latest.get("verdict") or "",
        "target": data.get("target") or [],
        "target_base": data.get("target_base") or "",
        "applications": len(apps),
    }
    return _json({"me": {"user": user},
                  "stage": stage.current(),
                  "summary": summary,
                  "usage": {k: v for k, v in usage.items() if not k.startswith("_")}})
