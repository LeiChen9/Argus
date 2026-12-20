# Argus — Dev Log

倒序追加。一次 session 一个条目。技术选型不要写这里，去 `tech_doc.md`。

---

## 2026-12-17 — 共享岗位池需求格刷新

- 需求格采样 + 缺口定向补采 + 方向改用多标签 `directions` 任一命中（纠正 2026-12-07「只用 `primary_direction`」的决定）；城市仍精确等于 `target_base`，不改用户意向、不用邻城/远程凑数。
- 刷新改队列分片流水线：`jobs` 采集 → `jobs_prepare` 每 200 条切片 → `jobs_classify` 每片单独消费 → `jobs_assemble` 采样/缺口定向补采（round1 再走分片分类）→ `jobs_cleanup` 清理分片；`run_id` 隔离不同轮次，180s stale 可重触发，规避单次分类超 CPU 与 50 子请求上限。
- 分类热路径预编译边界正则并预 lower 关键词，分类口径不变；工作文件放 `_shared/market_refresh_work/{run_id}/`，完成后清理。
- 更新改为每用户独立状态：先按 `(方向, 城市, last_seen 3 天内)` 每格 8 条检查共享池，够就直接复用；不够才只对缺口定向补采。同一意向 24h 冷却，改方向/城市立即生效；采集队列 `argus-jobs` 串行消费。
- 共享池改为只 merge 不覆盖：只新增本次选中的岗位，已出现的岗位更新 `last_seen_at`；明确 404/410 立即下架，14 天未见标 stale、30 天未见 removed，Jobs 视图过滤 removed。
- 修复标题去重把不同岗位误合并：`点评技术-推荐算法` vs `点评技术-搜索算法`、带括号方向的商业分析岗。
- 验证：30 项单测通过（含 per-user 缺口刷新、定时全量刷新、round1、分片清理、3 天新鲜度、merge 与下架规则）；线上 `078faeab` 已部署，`/api/jobs/refresh` 冒烟返回复用共享池（池 161 / 命中 17），未触发队列错误。

---

## 2026-12-07 — 简历改动：AI 建议卡（可改 + 一键写入 + 定位）

- 新工具 `propose_resume_edit(career_id, path, value)`：只生成建议、不落盘；后端读真实简历
  解析出「公司/职位/项目/字段 + 原文」，随响应返回 `suggestions`。
- Chat 内联「AI 建议」卡：上下文面包屑 + 可编辑文本 + 原文折叠 +
  「用到简历」「在简历里定位」「不用了」。
- 「用到简历」走既有 `/api/resumes/{id}/edits`，reason 记「AI 建议（用户确认）」；写入后卡片收尾成「已写入」。
- 「在简历里定位」：`/resume/<id>?focus=<JSON Pointer>`，Resume 页滚动到对应段并闪一下。
- system prompt / DIRECTIVE 放开：要改/翻译/润色时调 `propose_resume_edit`，不要直接写文件、
  不要把整段文本再贴一遍。
- 验证：工具单测（职位 / 项目 / 错误 path）通过；JS / py 语法检查通过。已部署 `3fc08529`。

**已知限制**：建议卡是当前这一轮的派生 UI，刷新页面后不会回滚（已应用的改动会留在简历里）。

---

## 2026-12-07 — 支持 PDF 简历上传

- 新增 `backend/static/js/pdftext.js`：动态 import 本地 vendored pdf.js，在浏览器里抽 PDF
  文本（避开通 pyodide 解析 PDF 的 CPU 开销）。
- `chat.js`：选中 PDF 时先抽文本，再 POST JSON `{text, filename}`；抽不出文字（扫描件）/
  文件损坏时给明确提示，引导改传文字版 PDF 或 md/txt。
- `api_write.persona_init`：支持 JSON 文本（上限 200KB），multipart md/txt 路径不变。
- `index.html` / `intro.js`：`accept` 加 `.pdf`，文案改成「PDF / md / txt」。
- 资源：`backend/static/vendor/pdfjs/`（`pdf.min.mjs` 352KB + `pdf.worker.min.mjs` 1.37MB，Apache-2.0）。

- 修复：附件在时输入框的文字被吞——现在附件解析完，文字照常作为一条消息发出。

**验证**：线上资源 `content-type: text/javascript`；空文本 POST → 400；JS / py 语法检查通过。
已部署 `1cb01bd6`。

**限制**：扫描件 / 图片型 PDF 抽不出文字，会提示换文字版或 md/txt。

---

## 2026-12-07 — Career 生成改队列后台（最终方案）

前两次尝试（SSE 长连接、`ctx.waitUntil`）都失败：手机上切走 fetch 断；`waitUntil`
响应一返回就被运行时收走。最终改用 Cloudflare Queue：

- `wrangler.jsonc` 加 `queues`（生产者/消费者 `argus-careers`，batch=1）。
- `POST /api/careers/generate` 只写状态 + 入队，立刻返回 `{"status":"queued"}`；
  新增 `GET /api/careers/status`；前端 `career.js` 改轮询（切走回来自动接上）。
- 队列消费者 `Default.queue`（最长 15 分钟）：`_load_store` 灌该用户数据 →
  `careers_build.generate` → 写状态。
- LLM 调用回到**非流式**并给可配置超时（`call_llm_async(..., timeout=240)`）——
  队列消费者里流式 `js_fetch` 不可靠；消费者能等，20s 默认超时会误杀。
- 保留：`max_tokens=16384`、`clean_llm_json(strict=False)`、输入封顶 60、能力并发。

**验证**：线上 riceball 真实跑通——`queued → cluster(~37s) → capabilities 并发 → done`，
总 **~82s**；3 个 Career，能力 20/14/12；R2 落 `users/riceball/careers.json`。
版本 `bd6b369c`。

**注意**：`_run_generation_for` 里对每个消息 ack，失败只写状态不重试（生成内部已有模型容灾）。

---

## 2026-12-07 — 修 Career 生成「所有模型均不可用」

**症状**：线上点生成 Career，报「所有模型均不可用 … gemini-3.5-flash HTTP 400 location …」。
gemini 只是最后兜底；实际是链首的 `glm-5.3-flash` 先挂了。

**根因**：Career 的聚类 / 能力抽取用的是 `call_llm_async`（非流式）。reasoning 模型
非流式要等整段生成完才回到响应头，实测一次能力抽取要 **34.8s**，撞上 `_fetch_create`
的 20s 超时；随后整条链逐个失败，最后 gemini 因地区限制收尾。

**修复**

- Career 两处调用改 `call_llm_stream_async` + 空回调，首 token 即回头，绕开 20s 头等待。
- `max_tokens=16384`：8192 会被 reasoning tokens 吃光、JSON 截断（实测 27 岗一次推理 ~5000 token）。
- `clean_llm_json` 改 `strict=False`：reasoning 模型会在 JSON 字符串里吐裸换行，严格模式报
  `Invalid control character`。
- 聚类输入按列表等距抽样封顶 `MAX_CLUSTER_JOBS=60`；能力抽取改 `asyncio.gather` 并发
  （3 个 Career 从串行 ~5 分钟压到 ~1 次耗时）。
- SSE 心跳从 `: keepalive` 注释改成 `progress` data 事件（部分代理不把注释算数据流）。
- Career 生成错误信息截断从 200 放宽到 1000，能看到完整「经过」。

**验证**

- 线上 `/api/debug/llm` 用同尺寸 prompt 流式跑通（48–56s，HTTP 200）。
- 用 riceball 真实 27 岗输入离线跑真实 `generate()`（真 opencode 模型）：4 次调用 → 3 个 Career，
  能力 17/17/21；总 355s（串行）→ 改并发后应显著下降。
- 桩测：streaming / max_tokens / cap / `strict=False` / 并发 gather 全过。
- 已部署 `80411e58`（含上述全部修复）。

**已知风险**：生成本身有 2–3 分钟，长 SSE 依赖客户端不断线；本机经代理测试约 30s 会被
掐（直连被墙），无法在此环境端到端复现，需在浏览器里验证。

---

## 2026-12-07 — Career 一键生成 + 模型链切 OpenCode Go

**Career（S1）**

- 新增 `backend/careers_build.py`：把聚类 prompt / `build_messages` / `verify` /
  `CAPABILITY_PROMPT` 收敛成共用模块；`generate(on_progress)` 一次跑完「按意向过滤
  共享池 → 聚类 → 逐个 Career 抽能力 → 回填卡片字段 → 落该用户 `careers.json`」。
- `POST /api/careers/generate` 改成 SSE（`_careers_generate_stream`，5s 心跳），推
  `progress`/`reply`/`error`；前端 `career.js` 无 Career 时软引导（无意向→去选方向；
  有意向→生成按钮），生成时显示进度条 + 已用时 + 预估剩余。
- 离线 `build_careers.py` / `extract_capabilities.py` 改为从 `careers_build` 引入，
  不再各存一份 prompt。
- `index.html` 的 Career 占位文案从「去跑 build_careers.py」改成「加载中…」。

**模型链**

- `common.MODEL_CHAIN` 链首切到 OpenCode Go 网关：`glm-5.3-flash` → `qwen3.8-flash`
  （`https://opencode.ai/inference/go/openai/v1`，OpenAI 兼容，需 `x-opencode-session`
  路由头），原链保留兜底。
- 端点 key：离线 `.env` 的 `opencode_apiKey`；Worker secret `OPENCODE_API_KEY`。
- `parse_resume` / `critique` / 起标题的 pin 未动（reasoning 模型短 `max_tokens` 易只吐
  reasoning，结构化 JSON 也更毛刺）。

**验证**

- 直连探针：两模型 200；tools、流式、streaming tool_calls、temperature 均正常。
- 接线测试（桩 fetch）：glm 失败自动降级 qwen，URL / Authorization / session 头正确。
- `py_compile` 通过。
- 已部署 `56c9040c`，`OPENCODE_API_KEY` 已设；线上 `/api/debug/llm` 命中 `glm-5.3-flash`。
- 未在线上触发 `/api/careers/generate`（会覆盖 lbb 现有 `careers.json`，留给用户在 UI 里点）。

**注意**

- 线上要用新模型必须先 `wrangler secret put OPENCODE_API_KEY`，否则 opencode 缺 key
  立即降级回原链（功能不受影响，但没用上）。
- `resume.ensure_all` 仍在打开 Career/Resume 时给所有 Career 建底稿，和「只建相关
  一两份」的软策略还不一致。

---

## 2026-12-07 — Jobs 接入共享岗位池与意向过滤

把 `market/sampled_final/all_social.jsonl` 变成全员共享的岗位池，Jobs 页从「每用户 BOSS 采集 + 登录引导」改为「共享池按意向过滤」。

**变更**

- 新增 `scripts/r2_push_market.sh`：池推到 R2 `_shared/market_jobs.jsonl`。
- `backend/jobs.py`：`market_cards()` 读池、映射字段、按 `primary_direction` + `city` 精确过滤；`/api/jobs` 返回 `total`。
- `backend/entrypoint_worker.py`：`/api/jobs` 按需拉共享池（`_refresh_market`）；`MARKET_KEY` 收敛到 `jobs.py`。
- `backend/utils.py`：加 `store_get()`。
- 前端 `jobs.js`：空态换成意向选择器（13 方向 × 4 family 多选 + 城市），走 `PATCH /api/persona/targets`；页头标「命中 N · 池 M（快照，非市场总量）」。
- `job.js`：来源标签与 CTA 按实际来源显示。
- `app.js`：修冷启动竞态——`authReady` 三态，未认出身份时不把用户误送 Me。
- `clean_jd.py`：`city` 空时按 `location` 前缀回填（空 51→2；上海 111 / 北京 27）。

**决定**

- 过滤用 `primary_direction`（主方向）精确匹配，不用多标签 `directions`——后者会把弱相关的数分商分岗串进算法/DS。
- 不做「用户提交即现场爬」：违反无人看管、重复采、ToS 风险。改为需求驱动离线补采（TODO 已记 `market_plan.md`）。
- Jobs 定位为「意向方向的市场样本 / 代表岗位」，不是实时全量招聘板。

**验证 / 部署**

- `py_compile`、`node --check`、离线/Worker 模拟 `market_cards` 通过。
- 线上版本 `0ce3379c`（Jobs 说明）、`bc3d385a`（冷启动路由修复）；共享池 `_shared/market_jobs.jsonl` 已推。

**未完成**

- BOSS 采集需登录态 Chrome；本轮因登录过期未采，直连 API 仅 staging（美团 运筹 +13）。
- Career 仍读各账号 `boss_jobs.json`，与 Jobs 共享池暂不一致。

---

## 2026-12-05 — 产品方向与定位定稿

把产品方向固化为 `product.md`，并同步 `README.md` / `tech_doc.md` / `workflow.md` /
`data/README.md`。本次**只改文档**，不碰代码与 `data/` 数据。

**决定**

- 人群：算法 / 数据分析 / 商业分析 / AI 开发；20–30 人/月，并发上限 100。
- 形态：无人看管 SaaS；注册 → 传简历 → 选方向 → 直接用。
- 商业模式：20 / 49 元一次性买断、用到上岸；20 诊断、49 完整陪跑；配合理使用上限。（2026-12-18 更新：改为 19.9 元 / 30 天月会员，不自动续费；简历诊断 9.9 元可抵扣。）
- 岗位供给：从每用户采集改为共享岗位池 + 个人意向过滤（待实现）。
- 定位为「验证 + 案例 + 获客」的小而美产品，不以规模化为目标。

**现状**

- 代码仍是每用户采集，集中岗位池尚未实现。

---

## 2026-10-09
整体信息处理流程：
先根据 boss_jobs.json先制定几个岗位族，这个时候应该先不管用户 Persona。每个岗位簇确定好核心能力要求和定位。然后我们用这个岗位族的定义和要求来结合用户 Persona 分析优劣势，gap 在哪，针对目标岗位设计微调简历，做出候选人补足 gap 后对该岗位族最有竞争力的简历，然后在每个岗位族下遍历 job ，根据简历与要求制定面试策略，找出优势，弥补劣势，这时候就不去改简历了，而是通过策略性面试来增加获取工作的机会。这个框架和流程合理吗

## 2026-10-03 — Session 1: 前后端链路打通

**做了什么**

读 README 确认目标（Argus = AI-native career copilot，MVP Phase 1 = Persona / Job
Intelligence / Gap Analysis / Career Plan / Interview Prep）。用户选择「先只验证链路」，
所以本 session 不碰 Persona 逻辑。

- `backend/main.py` — FastAPI app + `POST /api/echo` + mount `static` 到 `/`
- `backend/static/index.html` — input + button + fetch，够点通即可
- `tech_doc.md` / `dev_log.md` — 建立

**验证结果**

```
POST localhost:8010/api/echo  {"message":"ping"} -> {"echo":"ping"}
GET  localhost:8010/          -> HTTP 200
GET  localhost:8010/docs      -> HTTP 200
```

**踩的坑**

1. **`localhost:8000` 被别人的进程劫持。** 首次 curl 拿到 `501 Unsupported method`，
   来自一个遗留的 `python -m http.server 8000`（PID 76215，listen 在 IPv6 `*:8000`）。
   它抢在 uvicorn（只 listen `127.0.0.1`）前面被解析到。改用 **8010** 解决。
   该进程不是本次 session 起的，**未 kill**，留给用户决定。
2. `StaticFiles` mount `/` 必须写在 API 路由之后，否则遮蔽 `/api/*`。

**下个 session 从哪继续**

前后端链路与交互形状已完成（见下方补记 2）。**建表仍推迟：schema 未定，不在数据形状
定下来前建表。** `.env` 的智谱 key 目前完全未被使用——下一步应先定 Persona 数据形状，
再决定先接 LLM 抽取还是先建表。

---

## 2026-10-03 — Session 1 补记：类重命名 + Storage 决策

**`Echo` → `EchoRequest`**（`backend/main.py:10,15`）。`Echo` 与 conda env `echo`
撞名会误导。路由 `/api/echo`、函数名 `echo`、响应键 `echo` 保持不变——纯重命名，
零行为变化，`/docs` schema 名已确认变成 `EchoRequest`。

**Storage 决策：裸 stdlib `sqlite3`，不上 ORM。** 用户选定。理由见 `tech_doc.md`。

**流程教训：我给SQLite 的理由太薄，且漏写了它的隐藏条款。**
当时只写"Postgres 要起服务"，没说清真正含义是"这决定了要不要上 ORM"。
用户追问「为啥要 SQLite」才暴露出：换库成本完全取决于第0 天怎么写 SQL。
**教训：给技术选型写理由时，必须连带写出它的代价和触发条件，
否则用户批准的是一个自己没看清的选项。** 已补进 `tech_doc.md` 的「Storage 已知债务」。

---

## 2026-10-03 — Session 1 补记 2：换成真实 Argus 交互形状（Slice 3）

**做了什么**

建表被用户砍掉——「现在还没定要存什么样的数据」。改为把 echo 占位换成真实交互形状，
**零存储、零 LLM 调用**：

- `POST /api/chat`（`backend/main.py:24`）— canned 回声，`ChatRequest` 校验 422 仍在
- `GET /api/persona`（`backend/main.py:31`）— 返回 `PERSONA_MOCK`
- `backend/static/index.html` — 左侧聊天气泡流 + 右侧 persona 面板
- `POST /api/echo` 已移除（现在返回 405）

**验证**
```
POST /api/chat {"message":"我在字节做过三年数据分析师"} -> {"reply":"收到：..."}
POST /api/chat {}   -> 422 missing
GET  /api/persona   -> 11 fields
GET  /             -> 200        POST /api/echo -> 405
```

**`PERSONA_MOCK` 的 11 个字段是 UI mock，不是 schema 决定。**
抄自 README 的 Persona 分类（experience/skills/knowledge/projects/domain_expertise/
communication/career_preferences/strengths/weaknesses/evidence/goals），全部空值。
页面上标了「schema 未定稿」。**要改就改 `backend/main.py:9` 一个 dict。
别在没讨论过的情况下照它建表。**

**做过头的地方**：我在提议里说"不碰 schema"，但写下 11 个字段本身已经是在预设立场。
用户批准的是 UI mock，所以我把它标成未定稿来对冲——但这是我自己造成的张力，记下来。

**依赖现状**：没有 `requirements.txt`（用户决定先不做）。依赖全靠 `echo` env裸奔，
换机器/重建 env 会断。
---

## 2026-10-03 — Session 1 补记 3：首页移植自 FluentChat（Slice 4）

**做了什么**

把 FluentChat 的设计系统搬过来，只做首页（NPC + 招呼语）。

- `css/app.css` — 268 行，从上游 317 行移植，**除注释外逐字节相同**
- `js/greeting.js` — `cp` 上游文件，逐字节相同
- `js/app.js` — 上游删掉 `initUnits` 两行（不抄 `live.js`）
- `index.html` — 3 tab 改 chat/jobs/me，Jobs/Me 用上游现成 `.placeholder`
- `assets/argus-anime.jpeg` — 源图，从仓库根目录移入
- `assets/argus-anime.webp` — 生成，带 alpha

**验证**
```
/                 200 text/html 3088B
css/app.css       200 text/css 5806B
js/app.js         200 text/javascript 810B
js/greeting.js    200 text/javascript 2028B
assets/…webp      200 image/webp 51078B  RGBA, alpha 0-255, 45% 透明
POST /api/chat    {"reply":"收到：hi"}    ← 静态 mount 未遮蔽 API
```

**抠图方法（已写进 tech_doc，别再用错方法）**

PIL 的 `ImageDraw.floodfill` **不可靠**：实测 thresh=8 下把中心像素 (250,237,221)
也填掉，蓝通道差 34 本该拦住，整图被吞光（背景判定 100%，webp 只剩 2KB）。
改用 scipy 连通域：判白 `min(RGB)>=246` → `ndi.label` → **只保留触边连通域**。
结果：45.0% 抠掉，触边连通域 1 个，内部白斑 12 个**正确保留**，
实体内部（腐蚀 4px）**破洞 0 个**。

**我看不到图，怎么确认抠对了**：ASCII 打alpha 轮廓 + 明暗，肉眼读出两只耳朵、
圆润身体、右侧尾巴、底部地面阴影 —— 与用户描述的"宝可梦小狗蹲坐"一致。
这是代替肉眼看图的替代手段。

**关于"我看不到图"这件事本身**：用户以为我看到了 NPC 并给了设计意见。
实际上模型不支持图像输入，我全程靠 PIL 测量 + ASCII 轮廓工作。
**这个局限必须让用户知道，不能默认自己"看过了"。**

**没做**：Chat 视图的对话气泡/persona 面板（用户说先不管）、Jobs 岗位聚类卡片
（`.unit*` 样式已从 CSS 删除，做 Jobs 时从上游再拿）、Me 页。
`main.py` 一行没动，`/api/*` 全部保留但首页不调用。

**待定**：`--accent` 仍是 FluentChat 的 `#5e5ce6` 紫，Argus 品牌色未定。

---

## 2026-10-03 — Session 1 补记 4：Chat 视图（Slice 5）

**做了什么**

- `index.html` — `#view-chat` 重构：hero(空状态) + `.msgs` + `.composer`
  （上传按钮 / 输入框 / 发送），去掉该 view 上的 `view--center`
- `css/app.css` — +130 行，全新：`.chat` `.msgs` `.msg` `.bubble` `.avatar`
  `.composer*` `.icon-btn` + `bubbleIn` 入场动画 + 两个新 token
- `js/chat.js` — 新模块：气泡渲染、调 `/api/chat`、首条后收 hero、文件名 chip
- `js/app.js` — +1 行 `import "./chat.js"`

**验证**
```
/  css/app.css  js/app.js  js/chat.js   全部 200
POST /api/chat  ->  {"reply":"收到：我在字节做过三年数据分析师"}
死代码扫描: CSS 未引用 class 无 / 引用但未定义 无 / 未用变量 无 / id 双向匹配 无
```

**FluentChat 这次没什么可抄的**：它是语音应用，`bubble|msg|composer|avatar|header`
在 css/js/html 里命中 **0**。能抄的只有 token、`.view` 入场动画、`.tabbar`。
所以这片 CSS 是新写的，上一片那种"逐字节移植"不适用——**别再默认能抄**。

**头像不做人脸裁切**：NPC 源图 1024×1024，**脸在哪个位置我不知道**（读不了图）。
从 alpha 轮廓只能测出耳朵在 y≈73-184。选方形圆角显示完整角色，零猜测。
若要圆形裁脸，需先拿到脸的坐标。

**发现并修掉一个我自己写错的数字**：CSS 注释里写暗色气泡"~6.5:1"，
实算是 **5.97:1**。注释里的错数字比没注释更糟，已改。

**为什么 `--bubble-me` 要和 `--accent` 分开**：暗色 `--accent: #7d7aff` 配白字
只有 **3.44:1**，不过 WCAG AA。实测后单独压深到 `#514ee0`(5.97:1)。
对比度是算出来的，不是估的。

**扫描里两个假警报**（记下来免得下次又被绊）：
- `msg--me` / `msg--them` 被报"CSS 未引用"——实际由 `chat.js:11` 的
  模板字符串 `` `msg msg--${who}` `` 运行时生成，正则看不穿模板
- `view-chat/jobs/me` 被报"JS 未用"——实际由 `app.js:24` 的 `dataset.view` 动态取

**真死代码 1 处**：`index.html` 的 `id="send"` 没有任何 JS 引用（按钮靠
`type="submit"` 触发表单处理器，不需要 id）。**故意留着**，将来做浏览器自动化测试
要当选择器。8 个字符，不值得为洁癖删掉。

**后端零改动**。`/api/persona` 和 `PERSONA_MOCK` 现在前端一处都不调——
Persona 更新逻辑尚未设计，这是下一件事。

---

## 2026-10-03 — Session 1 补记 5：首页/Chat 分离 + 修一个真 bug

**首页与 Chat 拆成两个 view**

顶部加全局 `.topbar`，纯文字 "Argus" 标识是**回首页的唯一入口**。
首页 `#view-home`（hero）不再和 Chat 共用。Chat 页 `.topbar` 换成 `.chat__head`
（返回键 + Argus 头像 + 名字），`.tabbar` 隐藏、composer 顶替。
新增 `js/nav.js` 的 `go(name)` 统一切页 —— 原来 tab 循环假设"每个 view 对应一个 tab"，
首页（无 tab）和 Chat（无 tab 且要藏 tabbar）都打破了这个假设。
`app.js` 和 `chat.js` 从 `nav.js` import，不走循环依赖。

**BUG：Chat 页回车会跳回首页**

根因：Slice 6 重写 `app.js` 时**漏掉了 `import "./chat.js"`**，chat.js 从未被浏览器下载。
后果链条：
```
chat.js 未加载 → 无 submit 监听 → 回车触发原生表单提交
→ <form> 无 action，提交到当前 URL → 页面重新加载
→ 默认激活 #view-home → 看起来像"回车送我回首页"
```
同时被弄死：返回键、`+` 上传、文件名 chip。

**为什么我的检查没抓到**：我验的三件事（DOM 目标存在、`go()` 指向真实 view、
死代码双向匹配）**没有一条检查"文件会不会真的被下载"**。
文件在磁盘上、代码看起来完全合理，但不在模块图里。

**我的检查脚本自己也是瞎的**（第二层 bug）：它只匹配 `from "..."`，
看不见 `import "./chat.js"` 这种**裸副作用导入**。修好正则才真正验到。
**教训：模块图可达性要同时匹配 `from "..."` 和 `import "..."`。**
已写进 `tech_doc.md` 的「约定」。

**顺手清的死代码**：`.msgs[hidden]`（msgs 不再被隐藏，hero 收起逻辑已删）；
`id="send"` 上一轮就确认无引用、故意留作测试选择器。

**端口改为 7800**：本机另一个程序也在跑 localhost 测试（7000 已被占，PID 570）。
代码里没有硬编码端口，只改了 `tech_doc.md` 的 Run 一节。8010 已释放。

**仍然验不了的**：没有浏览器，渲染、滚动、tap 手感全靠读代码推。
导航矩阵是推演出来的，不是跑出来的。

---

## 2026-10-03 — Session 1 补记 6：品牌色改暖色（奶油 + 摩卡棕）

用户选定「温暖一点」。靛紫 `#5e5ce6` 全废弃，改暖色体系。
实现在 `css/app.css` 的 token 块，明细已进 `tech_doc.md`。

**关键约束：单一暖色无法同时在亮底和暗底过 AA。** 实测：

| 候选 | 亮底 #fbfbfd | 暗底 #000 | vs NPC奶油 |
|---|---|---|---|
| 奶油 #F5E6D3 | **1.19** | 17.14 | **1.03** |
| 浅棕 #D2B48C | **1.91** | 10.65 | 1.57 |
| 焦糖 #C68E5D | 2.74 | 7.43 | 2.25 |
| 摩卡 #8B6F47 | 4.55 ✓ | 4.46 | 3.75 |
| 可可 #6F5545 | 6.64 ✓ | 3.06 | 5.46 |

所以 `--accent` 分两档：亮色 `#8b6f47`、暗色 `#d2b48c`。

**顺带修掉两个既有缺陷**（都是我自己上轮埋的）：
1. **暗色模式从来没做对比度适配。** 靛紫暗底只有 4.15:1，不达标——
   上轮我只算了亮色就宣布做完了。这次两个模式都算。
2. **有硬编码的品牌色。** `app.css` 里 NPC 的暗色辉光写死 `rgba(125,122,255,.34)`
   （纯靛紫），改 token 它不会变。已提成 `--npc-shadow`，
   顺带**删掉一条暗色覆盖规则**——两模式只切一个 token。

**奶油色不能当图标色**：NPC 身体实测就是奶油（min-channel 200-243），
奶油压亮底 1.19:1、压 NPC 1.03:1，两头都糊。奶油只做底色（气泡/光晕）。

**`--on-accent` 与 `--on-bubble` 不能合并**：send 按钮是「accent 底 + 白字」，
气泡是「奶油底 + 深墨字」。合并必然有一个不达标。

**验证**：CSS 里已无硬编码颜色（只剩注释中的色号说明）；
靛紫/冷灰残留 grep 0 命中；死代码扫描 6 项干净（老两个假警报照旧）；
服务的 CSS 与磁盘 diff 一致。

**仍然验不了的**：配色实际观感。全部对比度是算的，但"看起来暖不暖"只能你判断。

**操作坑：后台起服务必须 `disown`。**
`nohup uvicorn ... &` 起的进程会随 bash 工具调用的 shell 结束而被连带杀掉
（日志里表现为 `Shutting down` / `Finished server process`）。
后果是我在同一次调用里 curl 验证全绿，但用户点链接时服务已经没了——
**验证通过 ≠ 用户能访问**。正确写法：

```bash
source activate echo && nohup uvicorn main:app --app-dir backend --port 7800 \
  > /tmp/argus-uvicorn.log 2>&1 & disown
```

`disown` 后要**另开一次工具调用**复查进程还在，才算真的起来了。

---

## 2026-10-03 — Session 1 补记 7：Persona schema 定稿（A 片）

`persona.md` 原本是用户草拟的 52 行 YAML 草图。评审后发现三个结构性问题，
逐一确认后定稿。模型落在 `backend/persona_model.py`，`persona.md` 和
`backend/persona_schema.json` 都是导出产物。

**评审发现的三个真问题：**

1. **gaps 和 interventions 不该住在 persona 里。** 用户原本想移出去，
   但明确要求「持久化、短期内固定、LLM 评估通过后不再是 gap」——
   这是**快照语义**。快照下 `current_level` **必须冗余存储**，
   从 capabilities 反查会让 gap 状态机依赖的值被偷改。
   → 修正了最初「不该存在」的意见，保留但改写。
2. **多目标无处安放。** `gaps` 是 persona 下的扁平列表，`capability` 隐式外键
   指向能力而非目标。用户会同时考虑 DA 和 PM，两套 gaps 没有地方放。
   → 引入 `targets[]`，gap 按 target 分片。
3. **5 个 README 组件没落点**：Knowledge / Domain Expertise / Communication /
   Strengths / Weaknesses。其中 Communication 最关键——
   README 144 行定义它为「能力存在，但无法在简历、沟通或面试中有效表达」，
   是唯一把能力和表达分离的 gap 类型，而 `level` 是单标量，塌缩了。
   → 新增 `expression[]` 独立结构（capability × channel × level）。

**几个次要但会咬人的地方：**

- 全 schema 无时间戳。README 385 行要回答「Am I getting better?」，
  没有时间就无法回答。→ 补 `occurred_at` / `evaluated_at` / `updated_at`。
- `level` 有三套量纲（资历/熟练度/gap端点）共用一个名字。→ 统一 1-5 带锚点。
- `gaps.importance` / `estimated_effort` 自由文本无法排序。→ 改枚举。
- `development.progress` 与 intervention 无 FK 关联。→ 删除，证据回流走
  `intervention.new_evidence`（README 350 行那条箭头）。
- `preferences.note` 是自由文本垃圾桶。→ 改 `notes` 并标注「LLM 禁写」。

**踩坑：**

- **`StrEnum` 在 Python 3.10 不存在**（3.11+ 才有）。改用 `(str, Enum)`，
  Pydantic 2 会正常取 `.value`。
- **相对导入在 `--app-dir backend` 下炸**。`--app-dir` 把 `backend/` 变成
  sys.path 起点，此时 `backend` 不是包，`from .persona_model` 报
  `attempted relative import with no known parent package`。
  → `main.py` 用 `from persona_model import Persona`（绝对），
  而工具脚本和测试从仓库根跑，用 `from backend.persona_model import`。
  两套并存是因为 uvicorn 的启动方式和脚本不同，不是没统一。
- **第一版测试全是假失败**：我写的 `check()` 把「抛 ValidationError」
  记成 FAIL，但那些 case 本来就该抛。测试自身写反了，不是模型问题。
  重写后 46 项全过。
- **pytest 没装**，且用户明确要求不动依赖。写了 `run_persona_checks.py`
  做等价验证，等 pytest 装上以 `test_persona_model.py` 为准。

**验不了的：** `dangling_refs()` 只报不抛（Pydantic 不自动拦），
这条取舍靠代码约定保证，B 片落库前必须显式检查。schema 的实际可用性
要等真实 JD 数据和 LLM 抽取跑一遍才知道。

**验证：** 46 项约束检查全过；导出幂等；README 10 条设计原则逐一有落点；
`/api/persona` 返回 200 且结构与模型一致；旧的 `PERSONA_MOCK`（11 个
与新结构冲突的字段）已删除。


**⚠️ 遗留未决（不是本次改动）：** `.gitignore` 第 221 行多了一条 `assets/`，
非本次任务产生，来源未确认。它会忽略整个 `assets/` 目录——
现有 `argus-anime.jpeg` / `.webp` 因已被跟踪而幸免，但**任何新资产都会被静默吞掉**。
已向用户提出，建议撤掉；等用户确认，勿擅自提交。

---

## 交接：当前状态（补记 7 结束时）

### Git

`main` 与 `origin/main` 同步在 `367af2d`。**A 片全部未提交**，工作区：

```
 M .gitignore          ← 非本次改动，见上，建议撤
 M backend/main.py     ← 删 PERSONA_MOCK，改用 Persona
 M dev_log.md
 M tech_doc.md
?? backend/persona_model.py
?? backend/persona_schema.json
?? backend/tests/
?? backend/tools/
?? persona.md
```

**A 片尚未 commit，等用户先看 persona.md。**

### 服务

`uvicorn main:app --app-dir backend --port 7800`，PID 随会话变化。
起法必须带 `disown`（见补记 6）：

```bash
source activate echo && nohup uvicorn main:app --app-dir backend --port 7800 \
  > /tmp/argus-uvicorn.log 2>&1 & disown
```

**验证 200**：`/`、`/api/persona`、`/api/chat`。注意 `/api/persona`
现在返回真实 Persona 结构（`schema_version: 1`，空档案），
不再是旧的 11 字段 `PERSONA_MOCK`。

### 跑检查

```bash
source activate echo && python -m backend.tests.run_persona_checks   # 46 项，应全过
source activate echo && python -m backend.tools.export_persona_schema  # 幂等，git diff 应为空
```

pytest 未装（用户要求不动依赖），`run_persona_checks.py` 是等价过渡实现。
pytest 装上后以 `backend/tests/test_persona_model.py` 为准。

### 下次开工前必须知道的三件事

1. **A 片未提交**，且 `.gitignore` 那行 `assets/` 待用户裁决。
2. **`dangling_refs()` 只报不抛。** Pydantic 不自动校验跨对象引用。
   B 片落库前必须显式调一次，否则悬空引用会静默进库。
3. **`capabilities[].id` 是承重外键**，改 id 会让 `expression` 和 `gaps`
   全部悬空。必须走 `capability_slug()` 派生，禁用 UUID。

### 下一片：B（存储）

SQLite 单行 JSON 列 + `schema_version`。落库时按上面第 2 条显式检查
`dangling_refs()`。零新依赖（`sqlite3` 是标准库）。

未批准，不要自行开始。

---

## 2026-10-05 — Boss 直聘受限，暂切猎聘

Boss 7 链路全验封：`web/geek/job`/`c101020100`→8k SPA 壳/10k 登录重定向，`premium+render`→44k 安全验证滑块页，`wapi`→`{"code":37,"zpData":{"seed":...}}`，`ultra_premium`→403 `plan not allow`。已试 `wait_for`/`session_number`/`keep_headers` 均同。ScraperAPI 当前破不了 zpData。已验 `猎聘 Liepin premium+render 196k → LLM 8条` 可 work（`上海 数据分析`）。当前 crawler 仅猎聘为实际可用源，Boss 暂停但保留 TODO（见 `crawler.py:TODO Boss`）。证据 `/tmp/boss_html/*` `/tmp/boss_deep*.log`。

---

## 2026-10-09 — 岗位详情页 + 公网入口免域名化

### 岗位详情页（纯前端，后端零改动）

卡片点开不再跳 boss直聘，改进站内详情页，投递才是唯一离开本站的动作。

**关键前提：`jd` 全文一直存在 `data/boss_jobs.json` 里。** 30 个岗位 JD 长度
263–1151 字，含「职位描述 + 职位要求」，一个不缺，`/api/jobs` 本来就全量返回。
所以详情页不需要任何新后端接口 —— 一开始就按这个前提设计，省掉了整个 endpoint。

- `cards.js`：`a.href` 从 `job.link` 改成 `#job/<id>`，去掉 `target="_blank"`。
  **元素仍是 `<a>`**，所以 `.jobcard` 的样式一行没动，长按/右键行为照旧。
  渲染时顺手 `remember(job)` 存内存，深链接直接命中，未命中的才回落 `/api/jobs`
- `job.js`（新）：hash 路由 + 渲染。详情展示标题/薪资/公司/地点/要求/技能标签/
  公司规模/融资阶段/行业/福利/HR/HR活跃/来源/采集时间 + JD 全文 + 底部固定投递按钮
- `nav.js`：加了 `last` 记住详情页的来源视图，详情页归入「沉浸式」和 Chat 一起
  隐藏 tabbar。**这一步不是可选的**：不隐藏的话，在详情页点 Jobs tab 会撞上
  `app.js` 里「已选中就 return」的短路，直接卡死
- `main.py`：`normalize()` 补 8 个字段（`company_scale`/`company_stage`/
  `company_industry`/`welfare`/`boss_title`/`job_labels`/`skills`/`company_link`）。
  抓取器一直在返回这些（`boss_cdp_raw.py:614-649`），只是没存。**要重跑采集才有数据**

**JD 康熙部首乱码**：抓取器的字体解码把常用字还原成 `⽬⽤⾏⼯` 之类（`建⽴⽬标`）。
修法是对命中的码位段逐字 NFKC，**不能整串 NFKC** —— 那会把全角逗号也压成半角。
实测 30 个岗位全覆盖，全角标点数量前后一致。

### 踩坑：正则字面量被编辑器吞成反向区间

写 `/[⺀-⿿　-⿟...]/` 时 IDE 把 `⺀`(2E80) 和 `⺁`(2E81) 之间的字符规范化了，
落盘变成 `3000-2FDF` —— **反向区间，静默失效**。改用显式 `new RegExp("\\u2E80-...")`
构造。教训：CJK 码位区间不要写字面量。

### 踩坑：静态资源没 Cache-Control，前端改动不生效

「改了还是跳 boss直聘」，查下来代码是对的 —— 公网 `cards.js` 实拉确认第 11 行已是
`a.href = "#job/..."`。真因是静态资源**没有 `Cache-Control`**，浏览器用 `Last-Modified`
做启发式缓存：文件刚改过（Last-Modified 是十几分钟前）就仍算「新鲜」而继续跑旧副本。
应用还是 PWA（`apple-mobile-web-app-capable`），Safari 判得更松。

`main.py` 加中间件给所有响应打 `no-store`。这类问题的排查顺序应该是：
**先 `curl` 公网实拉目标文件**，确认服务端是新的，再怀疑缓存。

### 公网入口：不再需要每次重启重新部署

`https://argus-proxy.luent-hat.workers.dev` 是 workers.dev 子域，账号自带、免费、
**本来就固定**。不稳的是它背后的上游 —— `cloudflared --url` 每次随机，所以旧
`restart.sh` 必须每次 `wrangler deploy` 把新地址 `sed` 进 `worker.js`。

**改成上游地址存 KV**（`ORIGIN_KV` binding）。换上游 = 写一次 KV，不部署。
实测 `wrangler deployments list` 确认换上游后没有新增部署，而公网照常返回。

这同时消掉了最危险的那个失败模式：旧脚本部署中途失败会把 `ORIGIN` 洗成空串并推上线，
公网入口直接瘫（这次真发生过）。KV 写失败则线上代码毫发无损。

`restart.sh` 现在任何一步失败都在写 KV 之前退出：`--url` 拿不到地址就整段放弃；
探测可达后才 `sed` + deploy。注意探测要走 `127.0.0.1:8118` 代理 —— 直连 trycloudflare
在本地网络下几乎必超时，拿它当判据会把好隧道误杀。

### 研究：为什么免不了 named tunnel 的稳定上游

用户想要「本机当引擎 + 稳定域名」。稳定域名**已经有了**，缺的是稳定上游。三条路都实测过：

| 方案 | 结果 |
|---|---|
| Worker → quick tunnel（旧） | 能用，但每次重启要部署 |
| Worker → `UUID.cfargotunnel.com` | **403 / 1102**，文档说该子域只代理同账户内的 DNS 记录 |
| Worker → VPC Networks 绑 tunnel | wrangler 报 **10002**，本账户不可用 |
| Cloudflare free subdomain | **产品不存在**，`/accounts/{id}/subdomain` 返回 `7003` |

结论：不买域名无法让 Cloudflare 边缘把流量送进隧道 —— 卡点是需要一个 DNS 记录。
KV 是免费额度内唯一能消除重新部署的路径。

### 顺手清理

- `chat.py`：删未用的 `import re` 和 `MODEL_CHAIN`
- `jobs.py`：删无人调用的 `save_batch`（`save_snapshot` 的转发别名）
- `tech_doc.md`：Storage 那节原写 SQLite，但 `backend/` 里没有任何 `sqlite3` 引用，
  那是早期计划不是现状，已改为 JSON 文件并说明覆盖快照语义；Layout 补齐 6 个新文件；
  Jobs tab 状态从「爬虫未接」更新

### 未完成

- `example.com` 这个 zone 要删（IANA 保留域名，状态永远 `pending`）。OAuth token 只有
  `zone:read`，无 `zone:delete`，API 删不掉（9109），需手动在 dashboard 删
- KV 是最终一致，刚写完有几秒读到旧值。`restart.sh` 末尾重试 8 次 × 4s 兜底，
  实测一次过，弱网下 32s 够不够没验证

## 2026-10-19 — Chat 会话侧栏（多会话 + 删除 + R2）

**做了什么**

chat 之前是「单会话 + 清空」。改成 ChatGPT 式多会话：侧栏列 R2 上真实存在的
会话，当前看哪个记 localStorage（空会话不落 R2、不进列表）。

- 后端：`sessions.py` 去掉 7 天 TTL，加 `list_all()`（R2 前缀列举 + 逐个读，
  内存兜底）与 `delete()`；`chat.py` 删 `clear()`、加首轮标题生成（groq
  `openai/gpt-oss-20b`，失败退回首条用户消息截断）与 `session_list`/`delete_session`；
  `api_chat.py` 加 `GET /api/chat/sessions`、`POST /api/chat/delete`（body `{"sid"}`），
  删 `/api/chat/clear` 及其路由。
- 前端：侧栏（手机滑出抽屉 / 桌面常驻可折叠，`@media 768px` 用 `.app` 左内边距
  顶开内容）；topbar 垃圾桶改「新建会话」，垃圾桶下沉到会话行；删除走**乐观移除
  + 5s 撤销**。
- 性能：`entrypoint_worker` 加 `NO_STORE_PATHS`——会话列表/删除/历史等只读会话
  对象的端点跳过每请求的 `_refresh()` 全量 store 拉取。

**本次提交还带上了工作区里此前未提交的一版改动**：详情页真路径路由（`/job/<id>`、
`/resume/<id>`，`pushState`）、去 Me 页自检 UI、`readJson` + api 冷启动重试、
`CHAT_ENDPOINTS` + `allow_endpoints`、空响应降级。`common.py` 的 `allow_endpoints`
与 `chat.py` 是耦合的，拆开提交中间态编不过，故合为一版；`tech_doc.md` 里过时的
hash 路由描述、`wrangler.jsonc` 注释一并对齐。

**验证**

- `py_compile` + `import chat`：通过；`sessions.list_all/delete` 离线功能测试通过
- `node --check`（chat.js / nav.js / app.js）、`wrangler deploy --dry-run`：通过
- 已部署线上（版本 `b96d6cb0`），用户实测通过

**决定**

- 会话**没有 TTL**：可见、可删的东西就该一直在，静默过期反而是数据丢失
- 删除不弹阻塞确认，改乐观移除 + 5s 撤销——误触靠撤销兜，比逐字确认便宜
- 标题生成是「不带工具的 subagent 调用」，pin groq（`CHAT_ENDPOINTS` 特意把它
  排除在带工具的主 agent 之外）

**未完成**

- 删除/切会话的剩余延迟来自 pyodide 冷启动（免费档），客户端只能靠乐观更新兜

## 2026-10-19 — groq 进 chat 链 + 回复下方标注来源模型

**做了什么**

- chat 容灾链补回 groq：`common.CHAT_ENDPOINTS` 加入 `"groq"`（gemini 仍首轮
  pinned；gemini/agnes 挂时落到 `gpt-oss-120b`）。「上下文超 8K 屏蔽 groq」不写
  新代码——groq 三条本就带 `max_input_tokens=7000`，`_run_chain` 自动跳过。
- 回复气泡下方加一行灰色小字标注本条来源模型 id：`_finish` 把 `model` 存进
  assistant 历史条目，`_messages` 发 provider 前剔除该字段（防未知字段 400），
  `history`/`full_history` 回传；前端 `appendModel()` 在流式/历史重建/断线重捞
  三条路径都挂上，`.msg--them` 改 grid 让灰字落在气泡正下方。

**验证**

- `py_compile`（common/chat）、`node --check`（chat.js）、`wrangler deploy
  --dry-run` 均通过；dry-run bundle grep key 无泄漏。
- 已部署线上（版本 `88e15f00`），用户实测通过。

**决定 / 实测**

- groq context window 是 128K（`/v1/models` 实测 `131072`），卡的是免费档 TPM=8K：
  单条请求总 token 超 8K 直接 413（实测 `Limit 8000, Requested 12088`）。二者不是
  一回事，此前混过。详见 `tech_doc.md` 的「LLM 容灾链」。
- `gpt-oss-120b` 带 tools 实测正常（带工具问「你好」纯文本回复、不瞎调工具；问
  履历问题正确发起 tool_call）——旧注释里「groq 带 tools 四步跑满」针对的不是它。

**未完成**

- gemini 恢复后，若某轮 gemini 先产出带 thought_signature 的 tool_call、循环中途
  换到 groq，可能 400；当前 gemini 开跑即挂（不产 tool_call），触发不到。
