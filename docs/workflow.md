# Argus — 求职流程

README 的 The Career Loop（Observe → Understand → Model → Diagnose → Intervene →
Practice → Measure → Update）是八步愿景循环。本文档只细化其中当前可执行的一段：

```text
Observe（已有 boss_jobs.json）
    ↓
Model   → S1 Career
Diagnose→ S2 Career × persona 的 gap，S3 补 persona
Intervene→ S4 Career 级简历
Practice→ S5 Career 级面试 playbook + job 级 delta
```

`Measure` / `Update` 需要投递与面试的真实数据，见 §5「已知缺失」。

---

## 1. 三类产物

流程能立住，靠的是按「会不会过期」把东西分开。

| 类别 | 产物 | 语义 |
| --- | --- | --- |
| **事实源** | `data/persona.json` | 不可删，只增。每条经历带 `source`（上传 / 追问） |
| **岗位侧** | `data/careers.json` | 与人无关。Career 定义 + `job_id → career` 映射 |
| **用户的文件** | `data/resumes/{career}.json` | 6 个 Career 各一份底稿（逐字拷 persona 去掉求职意向），
  **用户亲手改**。改过之后删掉就是删掉他的劳动，别当缓存清。 |

承重的一句话：**Career 定义变了，已生成的简历立刻作废，但 persona 不受影响。**
——但这句话只在简历还是「派生物」时成立。现在简历是用户的文件，
改简历由他自己在 Resume 页动手，AI 只出建议不落盘（见 `dev_log.md` 2026-10-11）。
`data/playbooks/{career}.json`（S5 面试 playbook）仍是可随时删了重生成的派生物。

派生物和事实源分开是唯一的结构性约束：LLM 改了 Career 定义时，
`boss_jobs.json` 和 persona 都不能跟着漂。

### 为什么 persona 需要 `source`

S4 的硬约束是「简历里每一行都能追溯到 persona 的一条事实」。
prompt 里写「不要编造」是自觉，不是检查；`source` 字段让追溯成为可核对的事。
它比一套 confidence 评分体系省事得多，后者要维护、也要不了多少准确性。

---

## 2. 六阶段

| 阶段 | 输入 | 动作 | 输出 | 人工卡点 | 怎么验证算过 |
| --- | --- | --- | --- | --- | --- |
| **S0** 硬过滤 | `boss_jobs.json` | 规则匹配，**零 LLM** | 存活 job 列表 | 无 | 数砍了几个、砍的理由 |
| **S1** 建 Career | 存活 job 的 JD | 1 次 LLM 读全部 JD → Career 定义 + 归属 | `careers.json` | **人可编辑** | 逐个读：内里像不像一类，彼此分得开吗 |
| **S2** Career × persona | Career 要求 + persona | 1 次 LLM / Career | Career 级 gap + **追问清单** + 表达建议 | 人决定投哪几个 Career | 追问清单每条是否真的指向某段经历 |
| **S3** 补 persona | 追问清单 | 用户作答 | persona 增条，带 `source` | 必须人回答 | 新经历能否追溯到具体回答 |
| **S4** 简历 | persona + Career 要求 | **零 LLM** | `resumes/{career}.json`，用户在 Resume 页亲手改 | 人读 | 逐行追溯到 persona 一条（`source` 字段） |

S4 不再调 LLM：简历是用户的文件，不是 AI 的产物。AI 在简历上只剩两个动作——
**问**（S2 的追问清单）和**评**（`critique_resume`，筛简历那步，只读不写）。
改简历的请求只在用户点「提交」时才发（`POST /api/resumes/{id}/edits`），
详见 `dev_log.md` 2026-10-11。
| **S5** 面试 | 简历 + Career 要求 + 本岗 JD | 1 次 LLM / Career + 轻量 diff / 岗 | playbook + per-job delta | 人读 | playbook 里的问题你自己答得上来吗 |

### S0 硬过滤

免费的一刀，先砍掉后面所有 LLM 成本里注定无用的部分。

对当前 `boss_jobs.json`（30 个岗位）的实际效果：

- **地点非上海**：数据分析专家（北京）、阿里国际-AI经营分析-杭州、服装电商数据分析师 → 砍 3 个
- **岗位性质不符**：AI数据产品经理（65-95K，是产品岗不是分析岗）→ 砍 1 个
- **薪资明显低于目标**（target_salary 25k-30k）：淘宝闪购-KA（15-25K）、
  数据分析（商业分析）（15-30K）、数据科学-中国销售业务平台（15-30K）→ 砍 3 个

薪资目标定得低于几乎所有岗位，所以这条只砍上限明显低于 30k 的，
「下限 20k 但上限 30-40k」的岗位与目标区间重叠，不砍。

### S1 建 Career

**按岗位职能切**，不按行业切——职能相同则能力要求相近，S4 的简历可复用。

一次调用读全部 JD（当前 30 岗合计 14515 字符，一次读得完），
**不是每岗一次调用**。与旧聚类脚本当初拒绝逐岗调用的理由不冲突：
当时是 30 个独立调用、彼此无参照系，现在是**一次调用产出全局划分**。

输出必须包含 `job_id → career` 的映射并落盘。归属结果不能每次重算：
`boss_jobs.json` 一长大重跑聚类，所有 Career 的边界都会漂。

**S1 分两步跑。** ① `build_careers.py` 只切边界，输出里 `capabilities` 字段整个
不存在；② 能力由 `extract_capabilities.py` 另跑一次、逐个 Career 补齐，读的是
**磁盘上当前的边界**。边界因此可以先按人读的判断手改，再抽能力，不必为了补能力
而接受一次边界漂移。② 的离线版 `extract_capabilities.py` 已实现；Worker 的
`/api/careers/generate` 把两步一次跑完（共用 `backend/careers_build.py`），
用户触发一次即得到带能力清单的 Career。

### S2 / S3 是回环

S2 **只出追问清单和表达建议，不生成简历**。

S2 就生成简历的话，它只能在旧 persona 上做重排，
等于放弃了「挖出没写的东西」——那是本项目的核心功能之一。

### S4 简历

**简历是用户的文件，不是 AI 的产物。** 每个 Career 默认一份底稿（`ensure_all`，
逐字拷 persona 去掉求职意向，零 LLM），用户在 Resume 页亲手改。
AI 在简历上只剩两个动作：**问**（S2 的追问清单）和**评**（`critique_resume`）。
改简历的请求只在用户点「提交」时才发，取消不触发任何网络请求。

硬约束：每行可追溯到 persona 一条事实（`source` 字段核对，不靠 prompt 自觉）。
底稿由 `copy_from_persona` 逐字拷贝，所以追溯是自动成立的——用户改的是他自己的文件，
改完的每一行仍然来自 persona 里那条事实。

### S5 面试

**job 级阶段是 diff，不是重算。** S1 已经把每个 JD 的要求归到了某个 Career，
job 级只算「这份 JD 相对本 Career 要求，多强调了什么 / 换了什么说法」。

这比每个岗位从 persona 整算一遍 `interview_strategy` 省得多，
也保证同一 Career 内 5 个岗不会讲出 5 套互相矛盾的话。

---

## 3. 三条承重约束

最容易在后续实现里被违反的三条。

### 3.1 Persona 不完备，S2 → S3 是回环

persona 是用户**自己上传的、他觉得做得好的项目集合**。它天然不完备：
- 符合岗位需求但用户根本没写的经历
- 能力足够、但因为表达没对上面试官偏好而失利的情况

项目要补的正是这两步。因此 S4 必须等 S3 之后——S4 在旧 persona 上重排，
只能拿到「重新表述过的已有内容」，拿不到「挖出来的新经历」。

### 3.2 追问问细节，不问确认

「你会 SQL 吗」必然得到「会」，零信息量。要问：

> 最近一次用 SQL 是什么时候、处理了什么表、多大数据量？

编不出来的具体性本身就是防幻觉护栏，比任何 prompt 约束都硬。

- 问题从 gap 反推，每条 gap 出 1–2 个
- 必须指向具体经历，不能指向能力名词
- **「没有」也要记录**：是信息，能防重复追问，也告诉 LLM 哪些是真空白

### 3.3 简历每行可追溯

靠 `source` 字段核对，不靠 prompt 自觉。见 §1。

---

## 4. 数据现状

- `data/boss_jobs.json` — 30 个岗位，覆盖快照，仅保留带 `jd` 的开放岗
- `data/careers.json` — S1 产物：6 个 Career，各带定位、归属判据与成员岗位。
  由 `scripts/careers/build_careers.py` 生成，**人可编辑**，Career 页直接读它展示（见 `tech_doc.md`）
- `data/job_gaps.json` — legacy 数据；生成脚本已删除，只保留历史参考。

---

## 5. 已知缺失：反馈闭环（S6）

**本期明确不做。**

面试完会知道市场实际问了什么，但目前没有任何东西把它写回 `persona.json`
或 Career 定义。不加投递记录，重跑管线只会得到一模一样的答案。

不做的原因：投递与面试数据尚未产生，现在设计 schema 等于凭空猜形状——
`tech_doc.md` 里作废的 Persona Schema 就是这么来的。

触发条件：S4 / S5 产物落地、且真实跑过一轮投递面试之后。
届时需要的最小记录：job_id、Career、简历版本、走到哪一轮、实际被问了什么。
旧 `job_gaps.json` 里的 `requirements_deep_dive` 可作为历史参考（脚本已删除）。

---

## 6. 尚未决定（不要自行假设）

- **追问清单的载体**：CLI 脚本 / Chat UI（复用 `backend/chat.py`）/ 手工填 JSON。
  决定 S3 要不要碰 `backend/`，与 S0–S2 无关，可以最后再定。
- **Career 的数量上界**：30 个岗位预计落 4–6 个职能 Career。上界未定，
  影响 S2 的调用次数。S4 不再调 LLM（简历是用户自己写的），所以数量只影响
  用户要改几份，不影响成本。
- **简历版本管理**：已定。`resumes/{career}.json` **覆盖式**，但每次改动追加一条
  `edits` 记录（时间 / 原因 / 改了哪些 path），不单独留档。
  用户点「取消」时不发请求，未提交的改动直接丢弃——**没有撤销**。
- **选哪几个 Career 投入 S3/S4**：由人决定，LLM 只给证据。
  Career 多了会做多份没人用的简历。

---

## 7. 产品方向对流程的影响（2026-12-05，2026-12-07 更新）

Jobs 已切到「共享岗位池 + 个人意向过滤」（`_shared/market_jobs.jsonl` → `/api/jobs`，按方向 + 城市精确匹配）；Career 生成已进 Worker（`/api/careers/generate`）。

- **S1 供给**：Jobs 已用共享池；Career 生成已进 Worker（按意向过滤共享池后聚类 + 抽能力），离线脚本共用同一份逻辑。
- **人群扩展**：从数分 / 商分扩展到算法 / 分析 / AI 开发；`MAX_CAREERS=3` 可能要随方向重估。
- **S6**：反馈闭环继续暂缓，等真实付费用户跑出数据再做。
- **详见** [`product.md`](product.md)。
