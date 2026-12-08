"""能力抽取：读磁盘上当前的 Career 边界，逐个 Career 补 capabilities。

对应 workflow.md 的 S1 第二步。边界由 build_careers.py 定、由人可改，本脚本
不重新划分。分开跑的理由：一次调用同时切边界和抽能力时两件事抢注意力，
实测同一批 30 岗跑两次，能力条数在 25 与 34 之间跳，边界也跟着漂。

每个 Career 一次独立调用，多个 Career 并发。只写 capabilities 相关键，
name / positioning / membership_criteria / jobs 原样保留。

用法（项目根执行）：python3 scripts/careers/extract_capabilities.py
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from common import active_chain, call_llm, clean_llm_json  # noqa: E402
import os
from careers_build import capability_messages  # noqa: E402  (与 Worker 共用一份)

# 离线管线服务于单个账号：产物落 data/<用户>/，与 R2 上的命名空间一致。
# 默认 lbb；给别的账号跑离线脚本就 ARGUS_USER=xxx python3 …（Worker 侧由 cookie 决定）。
USER = os.environ.get("ARGUS_USER", "lbb")

CAREERS_PATH = ROOT / "data" / USER / "careers.json"
JOBS_PATH = ROOT / "data" / USER / "boss_jobs.json"

MAX_WORKERS = 4


def extract(career: dict, jobs: dict) -> tuple[list[dict], str]:
    msg = call_llm(capability_messages(career, jobs), temperature=0.2)
    out = clean_llm_json(msg["content"])
    return out["capabilities"], out["coverage_note"]


def main() -> None:
    store = json.loads(CAREERS_PATH.read_text(encoding="utf-8"))
    jobs = json.loads(JOBS_PATH.read_text(encoding="utf-8"))["jobs"]
    chain = [i["name"] for i in active_chain()]
    print(f"Career {len(store['careers'])} 个 · 容灾链 {' → '.join(chain)}")

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(lambda c: extract(c, jobs), store["careers"]))

    for career, (caps, note) in zip(store["careers"], results):
        career["capabilities"] = caps
        career["coverage_note"] = note
    CAREERS_PATH.write_text(
        json.dumps(store, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    for career, (caps, _) in zip(store["careers"], results):
        print(f'  {career["career_id"]} {career["name"]}: {len(caps)} 条')
    total = sum(len(caps) for caps, _ in results)
    print(f"耗时 {time.perf_counter() - t0:.1f}s · 共 {total} 条 → {CAREERS_PATH.name}")


if __name__ == "__main__":
    main()