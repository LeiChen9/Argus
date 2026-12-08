"""Career 生成（workflow.md 的 S1）：把岗位按**职能**聚成 Career。

一份逻辑，两个入口共用：

- 离线脚本 `scripts/careers/build_careers.py`：读 `data/<用户>/boss_jobs.json`。
- Worker /api/careers/generate：读共享岗位池里**该用户求职意向命中的子集**。

「不读 persona 给分类信号」仍然成立——聚类时不看用户已会什么，避免分类法向
他收敛。但输入池按意向过滤，这是产品要求：Career 只关于这个用户。

离线脚本把「切边界」和「抽能力」分两步；Worker 的 generate 一次跑完两步。
输入太散会被 MAX_CAREERS 截断，允许丢弃归不进的岗位。
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import jobs
from common import call_llm_async, clean_llm_json
from utils import save_file_async

# 与其它领域模块一致：Worker 侧路径里的账号段会被 utils._store_key 换成本人。
USER = os.environ.get("ARGUS_USER", "lbb")
CAREERS = Path(__file__).resolve().parents[1] / "data" / USER / "careers.json"

JD_MAX_CHARS = 1200

# Career 数量上限。见原脚本 docstring：3 份简历的平台限制 + 用户的注意力预算。
MAX_CAREERS = 3

# 一次聚类最多喂多少岗位。意向选得宽时命中池可能上百条，全塞进去会顶爆上下文、
# 且让模型逐个回填 job_id 的产出长到写不完。按列表等距抽样，保留来源多样性。
MAX_CLUSTER_JOBS = 60


def _cap(cards: list[dict]) -> list[dict]:
    if len(cards) <= MAX_CLUSTER_JOBS:
        return cards
    step = len(cards) / MAX_CLUSTER_JOBS
    return [cards[int(i * step)] for i in range(MAX_CLUSTER_JOBS)]


def build_job_block(job: dict) -> str:
    """一个岗位一块，带 id 便于模型回填归属结果。JD 截断到 JD_MAX_CHARS。"""
    jd = (job.get("jd") or "")[:JD_MAX_CHARS]
    return (
        f"<job id=\"{job['id']}\">\n"
        f"title: {job.get('title', '')}\n"
        f"company: {job.get('company', '')}\n"
        f"salary: {job.get('salary', '')}\n"
        f"location: {job.get('location', '')}\n"
        f"tags: {job.get('tags', '')}\n\n"
        f"{jd}\n"
        f"</job>"
    )


CLUSTER_PROMPT = """
<Role>
你是**岗位分类专家**。任务是把给定的一批真实岗位 JD 划成若干个
**Career**，并为每个 Career 定义其定位与归属判据。你只切边界，
不列能力项——能力由另一次调用按 Career 抽取。
</Role>

<Principles>
1. **job title 只作为辅助参考，主要判据是 JD 正文的职责与能力要求。** title 是各公司自定的
   命名习惯，有可能与实际职责错位。因此**先只读 JD 正文**，
   对每个岗位先推断出「它实际承担什么、被考核什么、需要什么能力」，再据此归类。
   同一 Career 的充分条件是**岗位职责与能力要求一致**。
2. **不按行业切。** 同一个真实职能（如经营分析）在游戏、电商、本地生活里都成立，
   应归入同一 Career。反过来，行业相同但职能不同（电商供应链的商业分析 vs 电商BI
   工程师）不得归入同一 Career。
3. **Career 数量上限 3 个，宁少勿滥。** 内聚性优先于覆盖率：先把职责与
   能力要求最一致的两三类岗位归拢，定义要清晰、不互相重叠。**允许丢弃
   一部分归不进任何 Career 的岗位**——不进 careers.json，也不报错。不得
   为了凑数新建第 4 个 Career，也不得把边缘岗位塞进最像的那个 Career、
   污染它的能力定义。
</Principles>

<Workflow>
1. **逐个岗位先做职责推断** 对每个岗位写一句话：这个岗位实际
   对什么负责、被考核什么、需要什么能力。title 只作为参考，先形成判断再看
   title 复核，而不是反过来。
2. 通读全部推断结果，按「职责与能力要求是否一致」归拢岗位。
3. 为每个 Career 确定 name（职能名，不带行业前缀）、positioning、membership_criteria。
4. 把每个岗位放进它所属的那个 Career 的 jobs。**每个岗位至多出现一次；
   归不进任何现有 Career 的岗位直接丢弃**——不要新建超过 3 个的 Career，
   也不要硬塞进去。
</Workflow>

<Output_Constraint>
必须且仅输出合法 JSON，不得包含 Markdown 代码块标记或任何前言后记。结构如下：

{
"careers": [
    {
      "career_id": "C1",
      "name": "string (职能名，如「经营分析」)",
      "positioning": "string (这个 Career 在职业路径上的定位与典型职责重心)",
      "membership_criteria": "string (什么样的岗位属于这个 Career，判据要可执行；按职责与能力要求描述，不要按 title 字面匹配)",
      "jobs": [
        {
          "job_id": "string",
          "company": "string",
          "title": "string",
          "belongs_note": "string (该岗位为何属于这个 Career；若 title 与实际职能不符，在此说明)"
        }
      ]
    }
  ]
}
careers 数组最多 3 项。未被任何 Career 收录的岗位即为丢弃，不需要在输出中
另行列出。
</Output_Constraint>
"""


def build_messages(jobs: list[dict]) -> list[dict]:
    """instruction 与素材分成两条消息，避免 .format() 撞 JSON 花括号。"""
    blocks = "\n\n".join(build_job_block(j) for j in jobs)
    material = f"<Jobs>\n{blocks}\n</Jobs>\n\n共 {len(jobs)} 个岗位。"
    return [
        {"role": "user", "content": CLUSTER_PROMPT},
        {"role": "user", "content": material},
    ]


def verify(result: dict, jobs: list[dict]) -> None:
    """校验：career 数 ≤ 上限；每个岗位至多归入一个 Career。"""
    careers = result.get("careers") or []
    if not careers:
        raise RuntimeError("career 为空，拒绝覆盖现有 careers.json")
    if len(careers) > MAX_CAREERS:
        raise RuntimeError(f"career 数 {len(careers)} 超过上限 {MAX_CAREERS}")
    cids = [f.get("career_id") for f in careers]
    if any(not cid for cid in cids) or len(cids) != len(set(cids)):
        raise RuntimeError(f"career_id 缺失或重复：{cids}")
    ids = [j.get("job_id") for f in careers for j in f.get("jobs") or []]
    unknown = set(ids) - {j["id"] for j in jobs}
    if unknown or len(ids) != len(set(ids)):
        raise RuntimeError(
            f"job_id 对不上：未知 {sorted(unknown)}，重复 {len(ids) - len(set(ids))} 个"
        )


CAPABILITY_PROMPT = """
<Role>
你是**职业能力建模专家**。给定一个职能（Career）的全部成员 JD，产出这个职能的
能力要求清单。
</Role>

<Rules>
1. **每条能力必须有成员 JD 中的原文依据**，写进 jd_evidence。
2. **需要归纳。** 同一件事在不同 JD 中表述不同时，合并为一条，概括到能够涵盖
   其全部原始表述的程度。输出是能力清单，不是 JD 要点的罗列。
3. **归纳不得丢失信息。** 被合并的原始要求必须全部包含在合并后的那条之中，
   不得因概括而抹掉其中任何一项。
4. **level 由该能力在这个职能日常职责中的位置决定**，与它在多少个 JD 中
   出现过无关。
5. **不设条数。**
</Rules>

<Workflow>
1. 逐个 JD 提取其中提出的全部能力要求，逐条记录，不做合并。
2. 按是否为同一件事归并，概括成统一表述。
3. 为每条能力确定 level。
4. 用第 1 步的记录回查结果，确认每一条都已归入某项能力；未能归入的，
   在 coverage_note 中说明原因。
</Workflow>

<Output_Constraint>
必须且仅输出合法 JSON，不得包含 Markdown 代码块标记或前言后记：

{
  "capabilities": [
    {
      "capability": "string (概括后的能力要求)",
      "level": "core | important | bonus",
      "jd_evidence": "string (该条对应的 JD 原文片段)"
    }
  ],
  "coverage_note": "string (回查结论：归并情况与未归入项的原因)"
}
</Output_Constraint>
"""


def input_cards() -> list[dict]:
    """该用户意向命中的岗位卡片（与 Jobs 页同一套过滤，见 jobs.market_cards）。"""
    return jobs.market_cards().get("jobs") or []


def _notify(on_progress, event: dict) -> None:
    if on_progress is None:
        return
    try:
        on_progress(event)
    except Exception:
        pass


def capability_messages(career: dict, by_id: dict[str, dict]) -> list[dict]:
    """一个 Career 的能力抽取消息：离线脚本与 Worker 共用这一份物料。"""
    ids = [j["job_id"] for j in career.get("jobs") or [] if j.get("job_id") in by_id]
    block = "\n\n".join(build_job_block(by_id[i]) for i in ids)
    material = (
        f'<Career id="{career.get("career_id", "")}" name="{career.get("name", "")}">\n'
        f"positioning: {career.get('positioning', '')}\n"
        f"membership_criteria: {career.get('membership_criteria', '')}\n"
        f"成员 {len(ids)} 个岗位\n</Career>\n\n<Jobs>\n{block}\n</Jobs>"
    )
    return [{"role": "user", "content": CAPABILITY_PROMPT},
            {"role": "user", "content": material}]


async def extract_capabilities(career: dict, by_id: dict[str, dict]) -> tuple[list[dict], str]:
    """给一个 Career 的成员 JD 抽能力清单。"""
    msg = await call_llm_async(capability_messages(career, by_id),
                               temperature=0.2, max_tokens=16384, timeout=240)
    out = clean_llm_json(msg["content"])
    caps = out.get("capabilities")
    if not isinstance(caps, list):
        raise RuntimeError("能力抽取返回里没有 capabilities 数组")
    return caps, out.get("coverage_note", "")


async def generate(on_progress=None) -> dict:
    """按当前意向从共享池聚类，逐个 Career 抽能力，产出并落盘 careers.json。

    一次跑完（聚类 + 能力）：用户能拿到完整的方向地图，代价是等得久一点。
    on_progress 接收 {phase, done, total} 事件，供前端画进度条与预估。

    成员带上完整卡片字段：Career 页的岗位卡要能显示薪资/地点/链接，
    否则只靠 job_id 回填不到共享池里的数据。
    """
    cards = input_cards()
    if not cards:
        raise ValueError("按当前求职意向，岗位池里没有可聚类的岗位；先设方向或换城市")
    used = _cap(cards)

    _notify(on_progress, {"phase": "cluster", "done": 0, "total": 1})
    msg = await call_llm_async(build_messages(used),
                               temperature=0.2, max_tokens=16384, timeout=240)
    result = clean_llm_json(msg["content"])
    verify(result, used)

    by_id = {c["id"]: c for c in used}
    careers = result["careers"]
    total = len(careers)
    done = 0

    async def _extract_one(f):
        nonlocal done
        caps, note = await extract_capabilities(f, by_id)
        f["capabilities"] = caps
        f["coverage_note"] = note
        done += 1
        _notify(on_progress, {"phase": "capabilities", "done": done, "total": total})

    _notify(on_progress, {"phase": "capabilities", "done": 0, "total": total})
    await asyncio.gather(*[_extract_one(f) for f in careers])

    for f in careers:
        for m in f.get("jobs") or []:
            card = by_id.get(m.get("job_id"))
            if card:
                m.update(card)

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "model": msg["model"],
        "source": "shared_pool",
        "total_jobs": len(cards),
        "clustered_jobs": len(used),
        "careers": careers,
    }
    await save_file_async(CAREERS, payload)
    _notify(on_progress, {"phase": "done", "done": 1, "total": 1})
    return payload
