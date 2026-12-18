"""按方向即时抽能力：让「挖」不必等 Career 聚类生成。

方向 = 用户在 Jobs 选的目标（persona.target 里的字符串，对应岗位池的 primary_direction）。
能力从共享池该方向的岗位 JD 现场抽一次，快照存进这份简历本身（简历是用户的文件，
自带它当时的「方向要求」），之后 critique 读它，不再依赖 careers.json。

career_id 用方向名的稳定 slug（d + sha1[:12]），因为 resume 文件名只收 ASCII。
"""

from __future__ import annotations

import hashlib

import careers_build
import jobs

# 抽能力最多喂多少条：方向选得宽时命中池可能很多，全塞会顶爆上下文、也拖慢工具调用。
_MAX_JOBS = 20


def slug(name: str) -> str:
    """方向名 → 稳定 career_id（ASCII，符合 resume 文件名约束）。"""
    return "d" + hashlib.sha1((name or "").encode("utf-8")).hexdigest()[:12]


def name_for(career_id: str, targets: list[str]) -> str:
    """反向找：某个 slug 对应哪个方向。找不到返回空串。"""
    return next((t for t in targets or [] if slug(t) == career_id), "")


def _rows(direction: str) -> list[dict]:
    """该方向在共享池里的岗位卡片。池需已灌进 store（chat 请求已在入口预载）。"""
    return [jobs._market_card(r) for r in jobs.market_rows()
            if jobs.direction_hit(r.get("primary_direction"), [direction])][:_MAX_JOBS]


async def capabilities(direction: str) -> tuple[list[dict], str]:
    """按方向现场抽能力清单（一次 LLM）。返回 (capabilities, coverage_note)。"""
    cards = _rows(direction)
    if not cards:
        raise ValueError(f"「{direction}」方向池里没有岗位，先换个方向或换城市")
    by_id = {c["id"]: c for c in cards}
    career = {
        "career_id": slug(direction), "name": direction,
        "positioning": "", "membership_criteria": "",
        "jobs": [{"job_id": c["id"]} for c in cards],
    }
    return await careers_build.extract_capabilities(career, by_id)
