"""Cloudflare Worker 入口。

Slice A Spike 已验证：纯 Python 包进得了 pyodide、js.fetch 流式 SSE 通、R2 读写通、
免费 10ms CPU 扛得住读取路径。Slice B 起只读 API 在此扩展：数据请求先进 _refresh
灌 store，领域函数无感复用；C1 起 LLM 调用走 common 的 fetch 传输（/api/debug/llm
是它的验收与运维探针）。

路由仍在这个文件里。**没有站级 access code**（用户要求去掉）：现在唯一的门
是下面按用户名的登录——拿到网址的人只能看见登录页，进不去；进了自己的账号
只看得到自己的数据。
"""

import api_auth
import api_chat
import api_read
import api_write
import asyncio
import careers_build
import common
import jobs
import json
import time
from datetime import date
from urllib.parse import parse_qs, urlparse

import js
import utils
from js import performance
from pyodide.ffi import to_js
from workers import Response, WorkerEntrypoint, env as workers_env
from sessions import bind_r2 as bind_sessions
from utils import bind_store, bind_writer

# bindings 注入：模型 key 走 secret（Worker 里没有 /session/.env），
# 会话落 R2（users/<用户>/chat_sessions/），数据文本灌 store，领域写经 writer 落 R2。
common.bind_worker_env(workers_env)
bind_sessions(workers_env)
api_auth.bind_r2(workers_env)


async def _write_r2(key: str, text: str) -> None:
    """utils 写通道的 Worker 实现：领域模块的 save_file_async 经这里落 R2。
    key 由 utils._store_key 拼好（已含用户命名空间），这里不再拼。"""
    await workers_env.DATA.put(key, text)


bind_writer(_write_r2)

USAGE_KEY = "usage.json"


async def _merge_usage(snapshot: dict) -> None:
    """把本轮累加的 token 用量并进 usage.json。

    read-modify-write：多 isolate 并发同一用户时会各丢各的一点。5 个人的私有
    工具，为它上 R2 条件写不值得——账本少几万个 token 也没人在乎，真要对齐
    再换 etag。
    """
    key = utils.user_prefix() + USAGE_KEY
    obj = await workers_env.DATA.get(key)
    total = {}
    if obj is not None:
        try:
            total = json.loads(await obj.text())
        except Exception:
            total = {}
    for model, row in snapshot.items():
        cur = total.setdefault(model, {"calls": 0, "input": 0, "output": 0})
        for k in ("calls", "input", "output"):
            cur[k] = cur.get(k, 0) + row[k]
    total["_at"] = time.time()
    await workers_env.DATA.put(key, json.dumps(total, ensure_ascii=False, indent=2) + "\n")


common.bind_usage_flush(_merge_usage)

PROBE_KEY = "_internal/probe.json"

# 每个用户命名空间下的单文件 + resumes/ 前缀下的全部简历。applications 有上限，合计 <300KB。
STORE_KEYS = ("careers.json", "boss_jobs.json", "persona.json", "applications.json")
RESUME_PREFIX = "resumes/"

# 这几个 chat 端点只读会话对象（chat_sessions/），不碰任何数据文件——_refresh
# 拉的那一轮全量 store 对它们纯属白等。每请求少一次 list + 全量 get，切会话、
# 删会话、拉历史都明显更快。带模型/工具的 /api/chat、/api/chat/stream 仍要 store。
NO_STORE_PATHS = frozenset({
    "/api/chat/sessions", "/api/chat/delete",
    "/api/chat/history", "/api/chat/messages", "/api/chat/undo",
    "/api/careers/status", "/api/careers/generate",
})


def _ms(t0: float) -> float:
    # pyodide 的 time.perf_counter 精度不够（亚毫秒步进全是 0.0），改用 JS 的
    # performance.now()：µs 级，且与 CPU 计费口径一致（墙钟扣掉 I/O 等待）。
    return performance.now() - t0


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _no_store(resp):
    """给响应打上 Cache-Control: no-store，再交出去。

    **必须给接口响应也打，不只是静态资源**（后者靠 assets 的 _headers）：
    这个站的每个接口都因人而异，而接口响应本来没有任何 cache 头，浏览器和
    中间代理就会按启发式规则把它存下来。实测踩过：改版期间 /api/careers 恰好
    返回过一次空数组（双重前缀的 bug），它被存下来之后，用户那边就一直看到
    「0 条」——清了缓存、换了浏览器都一样，因为响应是旧的。

    只能重新构造：workers 运行时里 Response.headers 建好之后就是只读的。
    """
    try:
        headers = {k: v for k, v in dict(resp.headers).items()}
        headers["cache-control"] = "no-store, max-age=0"
        return Response(resp.body, status=resp.status, headers=headers)
    except Exception:
        return resp


def _cookie(request, name: str) -> str:
    """取一个 cookie 值。没有就空串。"""
    raw = request.headers.get("cookie") or ""
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return ""


async def _resolve_user(request) -> str:
    """cookie → 用 session token 换用户名。token 不存在、过期或损坏一律当没登录。"""
    raw = _cookie(request, api_auth.COOKIE)
    if not raw:
        return ""
    return await api_auth.resolve(raw)


async def _load_store(env, user: str) -> None:
    """把某个用户命名空间下的数据文本灌进 store。fetch 与后台队列共用。"""
    utils.bind_user(user)

    async def _text(body):
        return None if body is None else await body.text()

    pre = utils.user_prefix()
    listed = await env.DATA.list(to_js({"prefix": pre + RESUME_PREFIX}))
    resume_keys = [obj.key for obj in listed.objects]
    keys = (*[pre + k for k in STORE_KEYS], *resume_keys)
    bodies = await asyncio.gather(*[env.DATA.get(k) for k in keys])
    texts = await asyncio.gather(*[_text(b) for b in bodies])
    bind_store({k: t for k, t in zip(keys, texts) if t is not None})


async def _load_market(env) -> None:
    obj = await env.DATA.get(jobs.MARKET_KEY)
    if obj is not None:
        utils.put_store(jobs.MARKET_KEY, await obj.text())


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        path = urlparse(request.url).path
        # 非接口路径一律交给静态资源：/chat、/me 这些前端路径靠 assets 的
        # not_found_handling=single-page-application 回 index.html。不加这道，
        # 未登录时它们会先撞上下面的 401，SPA 回退永远轮不到。
        if not path.startswith("/api/"):
            # 静态文件由 CDN 直接返回、不进这里；走到这里多是 SPA 回退（index.html）。
            # 给 HTML 打 no-store 保证部署即生效；其余（万一）原样放行，保留 vendor 长缓存。
            resp = await self.env.ASSETS.fetch(request)
            return _no_store(resp) if "text/html" in (resp.headers.get("content-type") or "") else resp
        if path in ("/api/auth/login", "/api/auth/register"):
            # 这三个端点的 Bad 要在这里接住：它们排在业务路由那套 try 之外，
            # 漏掉的话「密码不对」会变成 500（1101），而不是用户该看的 401。
            try:
                body = await request.json()
                if not isinstance(body, dict):
                    raise ValueError
            except Exception:
                return _no_store(Response.json({"detail": "请求体不是合法 JSON"}, status=400))
            try:
                if path == "/api/auth/register":
                    return _no_store(await api_auth.register(body))
                return _no_store(await api_auth.login(body))
            except api_auth.Bad as e:
                return _no_store(Response.json({"detail": e.detail}, status=e.status))
        if path == "/api/auth/logout":
            if request.method != "POST":
                return _no_store(Response.json({"detail": "只收 POST"}, status=405))
            return _no_store(await api_auth.logout(_cookie(request, api_auth.COOKIE)))
        user = await _resolve_user(request)
        if not user:
            return _no_store(Response.json({"detail": "没登录"}, status=401))
        utils.bind_user(user)
        if path == "/api/ping":
            return _no_store(await self._ping(request))
        if path == "/api/debug/llm":
            return _no_store(await self._debug_llm(request))
        if path.startswith("/api/"):
            if path not in NO_STORE_PATHS:
                await self._refresh()
            if path.startswith("/api/chat"):
                # 带模型的这两条可能要按方向即时抽能力（读共享池），先把池灌进 store；
                # 会话列表/删除/历史等只读会话对象的端点不需要，跳过省一次 R2 往返。
                if path in ("/api/chat", "/api/chat/stream"):
                    await self._refresh_market()
                try:
                    return _no_store(await api_chat.dispatch(path, request))
                except api_chat.Bad as e:
                    return _no_store(Response.json({"detail": e.detail}, status=e.status))
            if path == "/api/persona/init" or path == "/api/persona/targets":
                try:
                    if path == "/api/persona/init":
                        return _no_store(await api_write.persona_init(request))
                    resp = await api_write.persona_targets(request)
                    # 方向一确定就在后台把 Career 地图烘起来，用户不用自己发现去 Career 点生成；
                    # 生成完「挖」的路才通。入队失败绝不影响保存意向。
                    try:
                        await self._start_generation()
                    except Exception:
                        pass
                    return _no_store(resp)
                except api_write.Bad as e:
                    return _no_store(Response.json({"detail": e.detail}, status=e.status))
            if path == "/api/jd/ingest":
                if request.method != "POST":
                    return _no_store(Response.json({"detail": "只收 POST"}, status=405))
                try:
                    return _no_store(await api_write.jd_screens(request))
                except api_write.Bad as e:
                    return _no_store(Response.json({"detail": e.detail}, status=e.status))
            if path.startswith("/api/resumes/") and path.endswith("/edits"):
                cid = path[len("/api/resumes/"):-len("/edits")]
                try:
                    return _no_store(await api_write.resume_edits(cid, request))
                except api_write.Bad as e:
                    return _no_store(Response.json({"detail": e.detail}, status=e.status))
            if path == "/api/jobs":
                await self._refresh_market()
                return _no_store(api_read.jobs_list())
            if path == "/api/applications":
                return _no_store(api_read.applications_list())
            if path == "/api/careers/generate":
                if request.method != "POST":
                    return _no_store(Response.json({"detail": "只收 POST"}, status=405))
                return _no_store(await self._start_generation())
            if path == "/api/careers/status":
                return _no_store(await self._generation_status())
            if path == "/api/careers":
                return _no_store(api_read.careers_list())
            if path == "/api/persona":
                return _no_store(api_read.persona_get())
            if path == "/api/me":
                return _no_store(await api_read.me(user))
            if path == "/api/resumes":
                return _no_store(await api_read.resumes_list_ensured())
            if path.startswith("/api/resumes/"):
                return _no_store(api_read.resumes_get(path[len("/api/resumes/"):]))
        return _no_store(Response.json({"detail": f"没有 {path}"}, status=404))

    async def _refresh(self) -> None:
        """每数据请求前从 R2 拉当前用户的全量文本灌 store。"""
        await _load_store(self.env, utils.current_user())

    async def _refresh_market(self) -> None:
        """共享岗位池：不在用户命名空间，按需拉一次。"""
        await _load_market(self.env)

    async def _ping(self, request) -> Response:
        """读真实数据文件并分步计时。R2 往返是 I/O 不计 CPU，其余步骤墙钟≈CPU。"""
        steps = {}

        t0 = performance.now()
        careers_obj = await self.env.DATA.get(utils.user_prefix() + "careers.json")
        if careers_obj is None:
            return Response.json({"detail": "R2 缺 careers.json，先传快照"}, status=500)
        careers_text = await careers_obj.text()
        steps["r2_get_careers_ms"] = _ms(t0)

        # 校准先行：已知成本的纯 Python 循环。读数为 0 说明时钟被量化了，
        # 后面所有亚毫秒数字都不可信；量级对得上（pyodide 里此 loop 约 10-30ms）
        # 才说明「解析 ≈ 0ms」是真快，不是没测到。
        # loops 可调大把信号顶出量化区间；20M 级能返回即说明不在免费 CPU 限额内。
        try:
            loops = int(parse_qs(urlparse(request.url).query).get("loops", ["200000"])[0])
        except ValueError:
            loops = 200000
        loops = max(0, min(loops, 1_000_000))
        t0 = performance.now()
        acc = 0
        for i in range(loops):
            acc += i
        steps["calib_loop_ms"] = _ms(t0)

        # 解析放大 100 倍取均值：单次亚毫秒时，一次测量的分辨率噪声比信号大。
        t0 = performance.now()
        for _ in range(100):
            careers = json.loads(careers_text)
        steps["parse_careers_ms"] = (performance.now() - t0) / 100

        t0 = performance.now()
        jobs_obj = await self.env.DATA.get(utils.user_prefix() + "boss_jobs.json")
        if jobs_obj is None:
            return Response.json({"detail": "R2 缺 boss_jobs.json，先传快照"}, status=500)
        jobs_text = await jobs_obj.text()
        steps["r2_get_jobs_ms"] = _ms(t0)

        t0 = performance.now()
        for _ in range(100):
            jobs = json.loads(jobs_text)
        steps["parse_jobs_ms"] = (performance.now() - t0) / 100

        # import 与渲染分开计：冷 isolate 首请求要付 import，那笔也算 CPU。
        t0 = performance.now()
        from markdown_it import MarkdownIt
        steps["import_markdown_it_ms"] = _ms(t0)

        t0 = performance.now()
        md = MarkdownIt("commonmark", {"html": False})
        for _ in range(100):
            md.render(careers_text[:3000])
        steps["render_3k_ms"] = (performance.now() - t0) / 100

        t0 = performance.now()
        from chinese_calendar import is_holiday
        steps["import_chinese_calendar_ms"] = _ms(t0)

        t0 = performance.now()
        holiday = is_holiday(date.today())
        steps["is_holiday_ms"] = _ms(t0)

        t0 = performance.now()
        await self.env.DATA.put(PROBE_KEY, json.dumps({"ok": True}))
        back = await self.env.DATA.get(PROBE_KEY)
        await self.env.DATA.delete(PROBE_KEY)
        steps["r2_put_get_delete_ms"] = _ms(t0)

        cpu_bound = {k: v for k, v in steps.items() if "r2_" not in k}
        return Response.json({
            "steps": {k: round(v, 2) for k, v in steps.items()},
            "cpu_bound_ms": round(sum(cpu_bound.values()), 2),
            "chain_trace": common.last_trace(),
            "careers_count": len(careers.get("careers", [])),
            "jobs_count": len(jobs.get("jobs", {})),
            "today_is_holiday": holiday,
            "probe_roundtrip_ok": back is not None,
        })

    async def _generation_status(self) -> Response:
        return Response.json(await self._read_status())

    async def _read_status(self, user: str | None = None) -> dict:
        key = f"users/{user or utils.current_user()}/careers_status.json"
        obj = await self.env.DATA.get(key)
        if obj is None:
            return {"status": "idle"}
        try:
            return json.loads(await obj.text())
        except Exception:
            return {"status": "idle"}

    async def _write_status(self, data: dict, user: str | None = None) -> None:
        key = f"users/{user or utils.current_user()}/careers_status.json"
        await self.env.DATA.put(key, json.dumps(data, ensure_ascii=False) + "\n")

    async def _start_generation(self) -> Response:
        """POST /api/careers/generate：任务丢进队列，立刻返回。

        长生成不能挂在请求 / SSE 上（用户切走就断，waitUntil 也撑不住）。队列消费者
        有最长 15 分钟，能慢慢算；前端只轮询 /api/careers/status。
        """
        status = await self._read_status()
        try:
            started = float(status.get("started_at") or 0)
        except (TypeError, ValueError):
            started = 0
        if status.get("status") in ("queued", "running") and time.time() - started < 900:
            return Response.json(status)
        now = time.time()
        await self._write_status({"status": "queued", "started_at": now, "updated_at": now})
        await self.env.CAREER_QUEUE.send(to_js({"user": utils.current_user(), "at": now}))
        return Response.json({"status": "queued"})

    async def queue(self, batch, env, ctx) -> None:
        """队列消费者：一个消息 = 一个用户的 Career 生成。"""
        for msg in batch.messages:
            try:
                body = msg.body.to_py() if hasattr(msg.body, "to_py") else msg.body
                user = body.get("user") or ""
            except Exception:
                user = ""
            if user:
                await self._run_generation_for(user)
            try:
                msg.ack()
            except Exception:
                pass

    async def _run_generation_for(self, user: str) -> None:
        now = time.time()
        await self._write_status({"status": "running", "started_at": now, "updated_at": now}, user)
        q: asyncio.Queue = asyncio.Queue()

        async def writer():
            while True:
                item = await q.get()
                if item is None:
                    return
                await self._write_status(item, user)

        w = asyncio.create_task(writer())

        def on_progress(evt):
            q.put_nowait({**evt, "status": "running", "updated_at": time.time()})

        try:
            await _load_store(self.env, user)
            await _load_market(self.env)
            doc = await careers_build.generate(on_progress=on_progress)
            q.put_nowait({"status": "done", "updated_at": time.time(),
                          "careers": len(doc.get("careers", []))})
        except Exception as e:
            q.put_nowait({"status": "error", "updated_at": time.time(), "detail": str(e)[:1000]})
        finally:
            q.put_nowait(None)
            try:
                await w
            except Exception:
                pass

    async def _debug_llm(self, request) -> Response:
        """C1 验收载体 + 常驻运维探针：在 Worker 里真实跑一遍容灾链。

        POST /api/debug/llm {"messages":[...], "model":"(可选 pinned)", "stream":true}
        非流式返回命中的模型与内容；流式走 SSE（发送协程与链并行——on_delta 是
        同步回调，只往队列里塞，真正写流是另一件事）。chat 上线后这个端点留着：
        换模型、验某家 endpoint 通不通，都不用等前端。
        """
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError
        except Exception:
            return Response.json({"detail": "请求体不是合法 JSON"}, status=400)
        messages = body.get("messages") or [{"role": "user", "content": "用一句话说明你是哪家模型"}]
        model = body.get("model")
        tools = body.get("tools")
        if body.get("stream"):
            return await self._debug_llm_stream(messages, model)
        msg = await common.call_llm_async(messages, tools=tools, pinned=model, max_tokens=8192)
        return Response.json({"model": msg["model"], "content": msg["content"],
                              "tool_calls": bool(msg.get("tool_calls"))})

    async def _debug_llm_stream(self, messages, model) -> Response:
        ts = js.TransformStream.new()
        writer = ts.writable.getWriter()
        # 先返回响应，内容边算边流。客户端断开时 writer.write 会抛，由 finally 收尾。
        resp = Response(ts.readable, headers={
            "content-type": "text/event-stream",
            "cache-control": "no-store",
            "x-accel-buffering": "no",
        })

        async def pump():
            q: asyncio.Queue = asyncio.Queue()

            def on_delta(t):
                q.put_nowait(t)

            async def sender():
                while True:
                    t = await q.get()
                    if t is None:
                        return
                    await writer.write(_sse("content", {"content": t}))

            send_task = asyncio.create_task(sender())
            try:
                msg = await common.call_llm_stream_async(
                    messages, on_delta, pinned=model, max_tokens=8192)
                await q.put(None)
                await send_task
                await writer.write(_sse("reply", {"model": msg["model"]}))
            except Exception as e:
                await q.put(None)
                await send_task
                await writer.write(_sse("error", {"detail": str(e)[:300]}))
            finally:
                await writer.close()

        asyncio.create_task(pump())
        return resp
