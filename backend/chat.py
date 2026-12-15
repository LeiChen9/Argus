"""Chat 领域：agent loop、工具注册表、会话、system prompt 拼装。

边界：本模块是**领域层**，HTTP 边界在 api_chat.py（Worker）——四个
chat 端点、body 解析、SSE 组装都在那边。FastAPI 路由层已于 2026-10-16
整体退役（main.py / routes_legacy.py 删除），领域代码离线与 Worker 通用。

session 存取走 sessions 模块（C2b 起落 R2，chat_sessions/{sid}.json）：
_load_session / _save_session 是它的薄包装，整个领域层只经这两句话。
"""

from __future__ import annotations

import json
import logging

import common
import stage
from common import render_markdown, call_llm_async, call_llm_stream_async
from sessions import (
    load as _load_session, save as _save_session,
    list_all as _list_sessions, delete as _delete_session,
    lock as _session_lock,
)
from utils import load_file
from tools import (
    auto_compact, read_persona, read_careers,
    start_resume, read_resume, critique_resume, analyze_jd, propose_resume_edit,
    recent_applications, read_application, update_application,
)
from resume import (
    DIRECTIVE,
    body as resume_body,
    document,
    list_resumes,
    resume_file,
)

logger = logging.getLogger("argus.chat")

SYSTEM_PROMPT = """你是 Argus，一个职业发展助手。

你的目标是充分了解用户，为他/她找到心仪合适的工作。
通过持续对话理解用户的画像和求职意向，帮他/她准备简历、分析岗位 JD、判断岗位匹配度、找出岗位适合投递的简历，提供打招呼开场白等求职策略。

你的材料都在只读文件里，需要哪份读哪份，不要预读、不要一次读全。
读哪个由当前问题决定：read_careers 给 real Careers 和用户选的方向（directions），方向也可直接 start_resume 开挖、不用等地图生成；
read_resume(career_id) 读 data/resumes 下他自己改过的那份简历。没有的别硬读。

读完直接回答用户关心的事，不要罗列你读了哪些文件、也不要复述文件里的原始结构。
每次只输出一两句话。不要长篇大论。

用户**贴来一份岗位 JD**时，调 analyze_jd 从现有简历里挑出最合适的，并把开场白一并给他。

**简历**：用户想为某个职能/方向准备简历时（不管是他说「我想投经营分析」还是「帮我改改简历」），
你自己判断该针对哪个职能，调 start_resume 开始跟他聊——不要问用户要点哪个按钮。career_id 优先用
read_careers 里 career_id；只有方向时用 directions 的 career_id，不必等 Career 地图生成。
用户要改/翻译/润色简历某段时，调 propose_resume_edit（path + 新文本）生成建议卡，用户在卡片里改好点「用到简历」才落盘——你不能直接改他的文件。回复只说改的是哪一段、为什么，不要把整段文本再贴一遍。

**投递**：用户贴 JD 时照常调 analyze_jd，它会顺手记下这笔投递。用户说「约面了 / 一面 / 二面 / 挂了 / 拿到 offer」时，先用 recent_applications 认出是哪个岗位（说不清就把最近几条列给他挑；消息里带了投递记录 id 就直接 read_application 读它），要 JD 全文再 read_application，然后用 update_application 记下状态，并针对这份 JD 给面试准备。状态只是记账，不要追问他「投了几家」这类他答不上来的事。用户消息里如果带了 `<attached_jd>…</attached_jd>`，那是他随这条消息上传的 JD 截图整理后的原文——直接把它作为 analyze_jd 的 jd 参数去分析，绝不要再让他贴一遍。"""


async def _current_resume(sid: str) -> dict | None:
    sess = await _load_session(sid)
    rc = sess.get("resume_career")
    if not rc:
        return None
    try:
        return load_file(resume_file(rc))
    except ValueError:
        return None


async def _system_prompt(sid: str) -> str:
    saved = await _current_resume(sid)
    st = stage.current()
    turns = [SYSTEM_PROMPT,
             f"## 用户当前阶段\n\n{st['title']}：{st['hint']}\n把话头往这一步引，但别生硬复述这句。"]
    resumes = list_resumes()
    if resumes:
        lines = "\n".join(f"- {r['career_id']}｜{r['career_name']}｜改于 {r['updated_at']}" for r in resumes)
        turns.append(f"## 他现有的简历（data/resumes）\n\n{lines}")
    if saved:
        stamp = f"最后由用户自己修改于 {saved.get('updated_at', '未知时间')}"
        turns.append(DIRECTIVE.format(career=saved["career_name"]))
        turns.append(
            f"## 当前简历（{saved['career_name']}，{stamp}）\n\n{resume_body(saved)}\n\n"
            "上面是磁盘上的当前版本，**他随时可能刚在 Resume 页改过**。你在这段对话里读到的、"
            "自己记下的任何简历内容一律作废，以这一份为准。")
    return "\n\n".join(turns)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_persona",
            "description": "读用户最初上传的那份履历与求职意向：工作经历、项目、技能，以及意向职位/城市/薪资。凡是问到用户是谁、做过什么、能投哪，先读这个。注意这不是他在 Resume 页改过的当前版本，两份会分叉。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_careers",
            "description": "读岗位侧信息：real Careers（定位、归属判据、能力清单、成员岗位）以及用户在 Jobs 选的方向（directions）。方向可直接 start_resume(career_id) 开挖，不必等 Career 地图生成。用户问某类岗位要什么能力、或要开始为某方向准备简历时读。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "analyze_jd",
            "description": "用户贴来一份岗位 JD 时调它：从 data/resumes 现有简历里挑出最合适的一份，并给出一段招聘平台上打招呼的开场白。JD 原文从用户消息里取，原样传入，不要自己编。",
            "parameters": {
                "type": "object",
                "properties": {"jd": {"type": "string", "description": "用户贴来的岗位 JD 原文"}},
                "required": ["jd"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_resume",
            "description": "开始为某个方向准备简历。career_id 来自 read_careers 的 careers 或 directions 都行；是方向时会现场按岗位池抽能力，不必等 Career 地图生成。这个方向还没有简历时，会按他自己传的那份履历（去掉求职意向）建一份底稿。返回方向定位与能力要求、以及现有材料提纲，够你据此开始提问。用户想投某个方向时调它，不要问用户要点哪个按钮。简历之后由他自己去 Resume 页改，你不碰它。",
            "parameters": {
                "type": "object",
                "properties": {"career_id": {"type": "string", "description": "career_id，来自 read_careers"}},
                "required": ["career_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_resume",
            "description": "读当前简历全文，也就是他在 Resume 页改过的那一份。只读——你没有任何修改它的工具。",
            "parameters": {
                "type": "object",
                "properties": {"career_id": {"type": "string", "description": "career_id"}},
                "required": ["career_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "critique_resume",
            "description": "筛简历。以招聘方视角判断这份简历够不够吸引他、会不会进面试。返回可改的地方（fixable，带 path）和只能继续挖的缺口（needs_mining）。结论和建议要讲给他听，由他自己去改——你只评，不写。",
            "parameters": {
                "type": "object",
                "properties": {"career_id": {"type": "string", "description": "career_id"}},
                "required": ["career_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_resume_edit",
            "description": "用户想改简历的某一处（翻译/润色/改写）时调它：生成一张建议卡，用户确认后才写入。path 是 JSON Pointer（如 /work_history/0/projects/1/description），先 read_resume 确认结构；value 是改好的新文本。不要直接把整段文本贴进回复，卡片里会显示。",
            "parameters": {
                "type": "object",
                "properties": {
                    "career_id": {"type": "string", "description": "career_id"},
                    "path": {"type": "string", "description": "JSON Pointer，指向简历里的一个文本字段"},
                    "value": {"type": "string", "description": "改好的新文本"},
                },
                "required": ["career_id", "path", "value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recent_applications",
            "description": "列出用户最近的投递记录（贴过哪些 JD、当时用的哪份简历、现在什么状态）。用户问投过什么、或说约了面试但没贴 JD 时，先看这个找到对应岗位。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_application",
            "description": "读一条投递记录的全文：JD、当时选中的简历、开场白、状态与轮次。准备面试前要拿 JD 原文时用。",
            "parameters": {"type": "object", "properties": {
                "record_id": {"type": "string", "description": "记录 id，来自 recent_applications"},
            }, "required": ["record_id"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_application",
            "description": "更新一条投递记录的状态。用户说「约面了 / 一面 / 二面 / 拿到 offer / 挂了」时调它。status 用 greeting / interview / offer / rejected，round 是第几面（可空）。",
            "parameters": {"type": "object", "properties": {
                "record_id": {"type": "string"},
                "status": {"type": "string"},
                "round": {"type": "integer", "description": "第几面，可空"},
            }, "required": ["record_id", "status"]},
        },
    },
]

READERS = {
    "read_persona": read_persona,
    "read_careers": read_careers,
    "analyze_jd": analyze_jd,
}

RESUME_TOOLS = {
    "start_resume": start_resume,
    "read_resume": read_resume,
    "critique_resume": critique_resume,
    "propose_resume_edit": propose_resume_edit,
}

APPLICATION_TOOLS = {
    "recent_applications": recent_applications,
    "read_application": read_application,
    "update_application": update_application,
}

# 起标题是一类典型的 subagent 调用：不带工具、输入短、只要一行结果。groq 的
# 小模型正合适（CHAT_ENDPOINTS 特意把 groq 排除在带工具的主 agent 之外）。
# pinned 只影响首次尝试，挂了照常降级；整条链都挂就退回截断。
TITLE_MODEL = "openai/gpt-oss-20b"
TITLE_PROMPT = "用不超过 12 个字概括下面这条用户消息在聊什么，作为对话标题。只输出标题本身，不要引号、不要解释。"

MAX_TOOL_STEPS = 4


def _tc(tool_call, name: str):
    """tool_call 字段读取，兼容对象（离线 SDK）与 dict（Worker fetch）两种形状。"""
    if isinstance(tool_call, dict):
        return tool_call.get(name)
    return getattr(tool_call, name, None)


def _tc_fn(tool_call, name: str):
    fn = _tc(tool_call, "function")
    if fn is None:
        return None
    return fn.get(name) if isinstance(fn, dict) else getattr(fn, name, None)


def _awaitable(v) -> bool:
    return hasattr(v, "__await__") or hasattr(v, "send")


async def _execute_tool(sid: str, name: str, args: dict) -> tuple[dict, list[dict] | None]:
    """工具分发。reader 有同步有异步（LLM 调用那几个）——awaitable 才 await。"""
    fn = READERS.get(name) or RESUME_TOOLS.get(name) or APPLICATION_TOOLS.get(name)
    if fn is None:
        return {"status": "error", "detail": f"没有 {name} 这个工具"}, None
    result = fn(**args)
    if _awaitable(result):
        result = await result
    if name == "start_resume" and result.get("status") == "ok":
        sess = await _load_session(sid)
        sess["resume_career"] = args["career_id"]
        await _save_session(sid, sess)
    return result, None


async def answer(sid: str, message: str, attachment: str = "", on_delta=None, on_reset=None) -> dict:
    # attachment = 用户随这一条消息一起上传的 JD（截图 OCR 整理后）。它只喂给本轮模型，
    # 用 <attached_jd> 包起来，让 agent 直接拿它办事、别再反问用户要 JD；
    # 历史里只存用户原话（message），不把几千字的 JD 塞进气泡。
    model_text = message
    if attachment:
        model_text = f"{message}\n\n<attached_jd>\n{attachment}\n</attached_jd>"
    async with _session_lock(sid):
        return await _answer(sid, message, model_text, on_delta=on_delta, on_reset=on_reset)


async def _answer(sid: str, message: str, model_text: str, on_delta=None, on_reset=None) -> dict:
    """一轮对话：agent loop（≤4 步工具）→ 落会话 → 拼响应。

    on_delta 非空走流式传输。与原 chat.py::chat_stream 的口径一致：**先落会话
    再拼响应**——响应丢了（客户端取消、断流）也还能从 history 捞回来。
    """
    cards = None
    suggestions = []
    messages = await _messages(sid, model_text)
    msg = None
    # max_tokens=4096：SYSTEM_PROMPT 要求简短，但 1024 实测会把正常回答切断
    # （用户线上撞到过）。ramble 风险靠 pinned + sticky 控制，不靠饿着模型。
    # pinned/sticky：工具轮钉模型。第一轮不钉，按 MODEL_CHAIN 顺序；**之后钉上一轮
    # 真正接话的那个模型**——gemini 的 thought_signature 只认自己产出的 tool_calls，
    # 中途换模型必 400（groq 接了一轮再换回 gemini 实测复现）。
    # pinned 只挪第一次尝试，挂了照常降级。gemini 沉到链尾（与别处共用 Google 配额）。
    pin = None
    for _ in range(MAX_TOOL_STEPS):
        if on_delta is not None:
            msg = await call_llm_stream_async(messages, on_delta, tools=TOOLS, max_tokens=4096,
                                              pinned=pin, on_reset=on_reset,
                                              allow_endpoints=common.CHAT_ENDPOINTS)
        else:
            msg = await call_llm_async(messages, tools=TOOLS, max_tokens=4096,
                                       pinned=pin, allow_endpoints=common.CHAT_ENDPOINTS)
        if not msg["tool_calls"]:
            return await _finish(sid, message, msg, cards, suggestions)
        pin = msg["model"]
        # tool_calls 回带要原样：Gemini 3 要求多轮函数调用带回首轮的
        # thought_signature（extra_content 里），重建三件套会丢，下一步直接 400。
        # SDK 对象走 model_dump（与从前一致）；fetch 的 dict 原样拷贝。
        messages.append({"role": "assistant", "content": msg["content"],
                         "tool_calls": [t if isinstance(t, dict) else t.model_dump(exclude_none=True)
                                        for t in msg["tool_calls"]]})
        for t in msg["tool_calls"]:
            # 工具崩了不炸整轮：args 解析、执行任一环节抛错都折成 error result
            # 喂回模型，让它自己绕路（答客/换工具），由 MAX_TOOL_STEPS 控次数。
            name = _tc_fn(t, "name")
            try:
                result, found = await _execute_tool(sid, name,
                                                    json.loads(_tc_fn(t, "arguments") or "{}"))
            except Exception as e:
                result, found = {"status": "error", "detail": str(e)[:200]}, None
            # 建议卡是给前端渲染的，不喂回模型（否则它会照着念一遍）；塞进这一轮的响应。
            if name == "propose_resume_edit" and isinstance(result, dict):
                sg = result.pop("suggestion", None)
                if sg:
                    suggestions.append(sg)
            cards = found or cards
            messages.append({"role": "tool", "tool_call_id": _tc(t, "id"),
                             "content": json.dumps(result, ensure_ascii=False)})
    return await _finish(sid, message, msg, cards, suggestions)


async def _messages(sid: str, message: str) -> list[dict]:
    """一轮对话要发给模型的消息。流式和非流式共用。"""
    sess = await _load_session(sid)
    before = len(sess["history"])
    history = await auto_compact(sess["history"])
    if len(sess["history"]) != before:
        await _save_session(sid, sess)
    # 落盘的 assistant 条目带 model（前端灰字用），发给 provider 前剔掉——未知字段
    # 会被部分 provider 400。只留消息协议的三件套。
    history = [{k: v for k, v in m.items() if k in ("role", "content", "tool_calls")} for m in history]
    return [
        {"role": "system", "content": await _system_prompt(sid)},
        *history,
        {"role": "user", "content": message},
    ]


async def _finish(sid: str, message: str, msg: dict, cards: list | None,
                  suggestions: list | None = None) -> dict:
    """把这一轮落进会话并拼出响应。落盘在拼响应之前，响应丢了也还能捞回来。"""
    sess = await _load_session(sid)
    reply = msg["content"] or ""
    # 工具四步跑满仍没正文时 msg 里有 tool_calls、正文为空——不能把空回复落盘给用户。
    if not reply.strip():
        raise RuntimeError("模型没产出正文")
    sess["history"].append({"role": "user", "content": message})
    sess["history"].append({"role": "assistant", "content": reply, "model": msg["model"]})
    # 首轮起个标题（只有还没有 title 时）。放在落盘前，和这一轮一起写下去。
    if not sess.get("title"):
        sess["title"] = await _make_title(sess)
    await _save_session(sid, sess)
    await common.flush_usage()  # 一轮结束才落一次用量账本（Me 页看）
    resp = {"reply": render_markdown(reply), "model": msg["model"]}
    if cards:
        resp["jobs"] = cards
    if suggestions:
        resp["suggestions"] = suggestions
    cta = stage.current().get("cta") or {}
    # 只把"离开 chat 去别处"的下一步做成按钮；chat 内的动作靠文字引导，不放空按钮。
    if cta.get("view") and cta["view"] != "chat":
        resp["actions"] = [{"label": cta.get("label") or "下一步", "view": cta["view"]}]
    card = await _resume_card(sid)
    if card:
        resp["resume"] = card
    return resp


async def _make_title(sess: dict) -> str:
    """首轮给会话起标题。groq 小模型（见 TITLE_MODEL）；起不出来就退回首条
    用户消息截断——标题是锦上添花，绝不能让它拖垮这一轮。"""
    text = next((m["content"] for m in sess["history"] if m["role"] == "user"), "").strip()
    if not text:
        return "新对话"
    try:
        msg = await call_llm_async(
            [{"role": "user", "content": TITLE_PROMPT},
             {"role": "user", "content": text[:500]}],
            temperature=0.2, max_tokens=32, pinned=TITLE_MODEL)
        title = (msg["content"] or "").strip().strip("「」“”\"'").splitlines()[0][:20]
    except Exception as e:
        logger.warning("起标题失败，用截断兜底：%s", e)
        title = ""
    return title or text[:20]


async def session_list() -> dict:
    """侧栏用：当前用户的会话摘要列表。"""
    return {"sessions": await _list_sessions()}


async def delete_session(sid: str) -> dict:
    await _delete_session(sid)
    return {"deleted": sid}


async def undo(sid: str) -> dict:
    """撤掉最后一轮（末尾的 user + assistant 两条）。

    存在的理由是「用户按了停止 / 改了刚才那句话重发」：客户端掐断的是连接，
    Worker 那一轮往往**照样跑完并存盘**（_save_session 在拼响应之前就做了）。
    不撤的话，改完重发会让会话里留下原始那句 + 完整回答 + 改后那句 + 新回答，
    模型后面看到的是一个自相矛盾的四条记录。

    只撤末尾完整的一轮；不足两条（说明这一轮压根没存盘）就什么都不做。
    """
    sess = await _load_session(sid)
    h = sess["history"]
    if len(h) < 2 or h[-1]["role"] != "assistant" or h[-2]["role"] != "user":
        return {"undone": 0}
    del h[-2:]
    await _save_session(sid, sess)
    return {"undone": 2}


async def history(sid: str) -> dict:
    """最后一轮对话，用来在请求被掐断后把已经算完的答案取回来。

    请求失败不代表这一轮没跑完——切走 App、运营商断流都是客户端单方面取消，
    后端照跑完并存了盘（_save_session 在拼响应之前）。此时界面只能显示一句
    Load failed，答案却躺在会话里。返回渲染好的 HTML，前端直接插。
    """
    h = (await _load_session(sid))["history"]
    if len(h) < 2:
        return {"turn": None}
    return {"turn": {"user": h[-2]["content"], "reply": render_markdown(h[-1]["content"]),
                     "model": h[-1].get("model")}}


async def full_history(sid: str) -> dict:
    """整段会话，供刷新后重建对话界面。assistant 出渲染好的 HTML，user 出原文。"""
    h = (await _load_session(sid))["history"]
    out = []
    for m in h:
        if m["role"] == "assistant":
            out.append({"role": "assistant", "html": render_markdown(m["content"]), "model": m.get("model")})
        else:
            out.append({"role": "user", "content": m["content"]})
    return {"messages": out}


async def _resume_card(sid: str) -> dict | None:
    saved = await _current_resume(sid)
    return document((await _load_session(sid))["resume_career"]) if saved else None
