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
        return _stage("no_resume", "还不知道你是谁",
                      "先传一份简历，我好认识你。", "上传简历", "chat")
    if not (persona.get("target") or []):
        return _stage("no_target", "还没定方向",
                      "选求职方向和城市，岗位才有靶子。", "去选方向", "jobs")

    resumes = list_resumes()
    mined = any((r.get("edits_count") or 0) > 0 for r in resumes)
    reviewed = any(r.get("verdict") for r in resumes)
    applying = bool(recent(1).get("applications"))

    if not mined:
        return _stage("not_mined", "简历还是底稿",
                      "去聊那些没写、但面试加分的经历，挖出来。", "开始挖经历", "chat")
    if not reviewed:
        return _stage("not_reviewed", "挖了还没筛",
                      "用招聘方视角看一遍，会不会叫进面试。", "筛一筛简历", "chat")
    if not applying:
        return _stage("no_application", "简历就绪，还没投",
                      "贴一份 JD，挑最合适的简历并准备开场白。", "贴 JD 试试", "chat")
    return _stage("applying", "已经在投递了",
                  "对着 JD 准备面试，约面了就记一笔。", "准备面试", "chat")
