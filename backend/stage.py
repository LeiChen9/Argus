"""求职阶段：从现有数据派生用户在求职流程里的位置与下一步。

纯派生、不落盘。首页主线（切片 2）与 chat system prompt（切片 3）共用同一个
current()，保证"我在哪、下一步做什么"只有一个事实源。

阶段是**建议不是关卡**：用户随时可跳到任意 tab，这里只回答"现在最值得做的一件"。
Career 不参与判定——它已降级为可选，挖经历按"一个方向的能力"走，不再等聚类。
"""

from __future__ import annotations

from applications import recent
from persona import get_persona
from resume import list_resumes


def _stage(key: str, title: str, hint: str, label: str, view: str) -> dict:
    return {"key": key, "title": title, "hint": hint,
            "cta": {"label": label, "view": view}}


def current() -> dict:
    """派生出当前阶段。读的都是 _refresh 已灌进 store 的文本，Worker/离线同构。"""
    persona = get_persona()
    if not persona.get("work_history"):
        return _stage("no_resume", "还没有简历",
                      "上传后可以诊断简历、匹配岗位。", "上传简历", "chat")
    if not (persona.get("target") or []):
        return _stage("no_target", "还没有方向",
                      "选一个方向和城市，岗位就能对上号。", "选方向", "jobs")

    resumes = list_resumes()
    mined = any((r.get("edits_count") or 0) > 0 for r in resumes)
    reviewed = any(r.get("verdict") for r in resumes)
    applying = bool(recent(1).get("applications"))

    if not mined:
        return _stage("not_mined", "简历还是初版",
                      "补充还没写进简历的经历。", "补充经历", "chat")
    if not reviewed:
        return _stage("not_reviewed", "还没有诊断",
                      "用招聘方视角看一遍这份简历。", "简历诊断", "chat")
    if not applying:
        return _stage("no_application", "还没有投递",
                      "贴一份 JD，挑一版合适的简历，写开场白。", "分析一份 JD", "chat")
    return _stage("applying", "在投递中",
                  "需要时，针对岗位准备面试。", "面试准备", "chat")
