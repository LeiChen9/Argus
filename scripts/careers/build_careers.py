"""岗位聚类：把 boss_jobs.json 的岗位按**职能**划成 Career（workflow.md 的 S1）。

聚类逻辑（prompt、build_messages、verify）已收敛到 `backend/careers_build.py`，
与 Worker 的 /api/careers/generate 共用一份，避免两处 prompt 漂移。本脚本只负责
离线入口：读 data/<用户>/boss_jobs.json，跑一次聚类，写 data/<用户>/careers.json。

「切边界」与「补能力」仍分两步：本脚本只切边界，capabilities 由
scripts/careers/extract_capabilities.py 逐个 Career 另跑一次补齐。

用法（项目根执行）：python3 scripts/careers/build_careers.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import os
from common import active_chain, call_llm, clean_llm_json  # noqa: E402
from careers_build import build_messages, verify  # noqa: E402

# 离线管线服务于单个账号：产物落 data/<用户>/，与 R2 上的命名空间一致。
# 默认 lbb；给别的账号跑离线脚本就 ARGUS_USER=xxx python3 …（Worker 侧由 cookie 决定）。
USER = os.environ.get("ARGUS_USER", "lbb")

JOBS_PATH = ROOT / "data" / USER / "boss_jobs.json"
OUT_JSON = ROOT / "data" / USER / "careers.json"


def main() -> None:
    store = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
    jobs = [j for j in store["jobs"].values() if j.get("jd")]

    chain = [i["name"] for i in active_chain()]
    print(f"岗位 {len(jobs)} 个 · 容灾链 {' → '.join(chain)}")

    t0 = time.perf_counter()
    msg = call_llm(build_messages(jobs), temperature=0.2)
    result = clean_llm_json(msg["content"])
    verify(result, jobs)

    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "model": msg["model"],
        "source_jobs_at": store.get("updated_at", ""),
        "total_jobs": len(jobs),
        "careers": result["careers"],
    }
    OUT_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    kept = {j["job_id"] for f in result["careers"] for j in f.get("jobs") or []}
    dropped = [j["id"] for j in jobs if j["id"] not in kept]
    print(
        f"耗时 {time.perf_counter() - t0:.1f}s · {msg['model']} → {OUT_JSON.name}\n"
        + "\n".join(
            f"  {f['career_id']}: {f['name']} · "
            f"{len(f.get('jobs') or [])} 个岗位"
            for f in result["careers"]
        )
        + (f"\n丢弃 {len(dropped)} 个岗位: {', '.join(dropped)}" if dropped else "\n无丢弃岗位")
    )


if __name__ == "__main__":
    main()
