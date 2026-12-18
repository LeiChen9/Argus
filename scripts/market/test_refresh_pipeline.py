#!/usr/bin/env python3
"""队列分片刷新流水线单测（假 env/R2/queue，覆盖缺口 round1 与清理）。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

js = types.ModuleType("js")
js.performance = SimpleNamespace(now=lambda: 0.0)
js.fetch = None
sys.modules.setdefault("js", js)
workers = types.ModuleType("workers")
workers.Response = type("Response", (), {})
workers.WorkerEntrypoint = type("WorkerEntrypoint", (), {})
workers.env = SimpleNamespace()
sys.modules.setdefault("workers", workers)
pyodide = types.ModuleType("pyodide")
ffi = types.ModuleType("pyodide.ffi")
ffi.to_js = lambda x: x
sys.modules.setdefault("pyodide", pyodide)
sys.modules.setdefault("pyodide.ffi", ffi)

import entrypoint_worker as ep  # noqa: E402
import jobs  # noqa: E402
import market_refresh as mr  # noqa: E402


class _Obj:
    def __init__(self, text):
        self._text = text

    async def text(self):
        return self._text


class _Bucket:
    def __init__(self):
        self.data = {}
        self.deleted = []

    async def get(self, key):
        text = self.data.get(key)
        return _Obj(text) if text is not None else None

    async def put(self, key, text):
        self.data[key] = text

    async def delete(self, key):
        self.deleted.append(key)
        self.data.pop(key, None)

    async def list(self, opts=None):
        prefix = (opts or {}).get("prefix", "") if isinstance(opts, dict) else ""
        return SimpleNamespace(objects=[SimpleNamespace(key=k) for k in self.data
                                        if k.startswith(prefix)])


class _Queue:
    def __init__(self):
        self.sent = []

    async def send(self, body):
        self.sent.append(body)


class _Env:
    def __init__(self):
        self.DATA = _Bucket()
        self.CAREER_QUEUE = _Queue()
        self.JOBS_QUEUE = _Queue()


def _row(i, city, source_id=None):
    return {
        "source": "x", "source_id": source_id or str(i), "company": f"公司{i}",
        "title": "推荐算法工程师", "location": city,
        "description": "推荐系统 召回 排序 广告算法",
        "requirement": "推荐算法 机器学习 推荐系统", "experience": "3-5年",
        "collected_at": "",
    }


class _Msg:
    def __init__(self, payload):
        self.body = SimpleNamespace(to_py=lambda: payload)
        self.acked = False

    def ack(self):
        self.acked = True


async def _drain(worker, env):
    while env.JOBS_QUEUE.sent:
        msg = _Msg(env.JOBS_QUEUE.sent.pop(0))
        await worker.queue(SimpleNamespace(messages=[msg]), env, None)
        if not msg.acked:
            raise AssertionError("queue message not acked")


class RefreshPipelineTest(unittest.TestCase):
    def test_user_gap_refresh_merges_pool_and_cleans_up(self):
        env = _Env()
        env.DATA.data[jobs.MARKET_KEY] = ""
        ep.utils.bind_user("u1")
        ep.utils.bind_store({})
        worker = object.__new__(ep.Default)
        worker.env = env
        extra = [_row(2, "上海", "sh-2")]
        persona = {"target": ["推荐/搜索/广告"], "target_base": "上海"}

        async def collect_demand(shortages, progress, max_fetches=0):
            await progress("正在为缺口需求格定向补采…", 85)
            return extra

        with mock.patch.object(mr, "collect_demand", collect_demand), \
                mock.patch.object(ep.persona, "get_persona", lambda: persona):
            started = asyncio.run(worker._start_jobs_refresh())
            self.assertTrue(started["accepted"])
            asyncio.run(_drain(worker, env))

        state = json.loads(env.DATA.data[jobs.refresh_key("u1")])
        self.assertEqual(state["status"], "done", state.get("detail"))
        self.assertEqual(state["stats"]["sources"]["demand"]["count"], 1)
        self.assertGreaterEqual(state["stats"]["merge"]["added"], 1)
        pool = [json.loads(line) for line in env.DATA.data[jobs.MARKET_KEY].splitlines() if line]
        self.assertTrue(any(r.get("source_id") == "sh-2" for r in pool))
        self.assertFalse([k for k in env.DATA.data if k.startswith("_shared/market_refresh_work/")])

        with mock.patch.object(ep.persona, "get_persona", lambda: persona):
            again = asyncio.run(worker._start_jobs_refresh())
        self.assertFalse(again["accepted"], again)
        self.assertGreater(again.get("retry_after", 0), 0, again)

    def test_scheduled_full_refresh_merges_pool(self):
        env = _Env()
        env.DATA.data[jobs.MARKET_KEY] = ""
        env.DATA.data[jobs.REFRESH_KEY] = json.dumps({
            "status": "queued", "run_id": "sched-1", "updated_at": time.time()})
        env.JOBS_QUEUE.sent.append({
            "kind": "jobs", "run_id": "sched-1", "user": jobs.SHARED_USER})
        worker = object.__new__(ep.Default)
        worker.env = env

        async def collect_all(progress):
            await progress("正在采集岗位…", 10)
            return [_row(1, "上海")], {"x": {"count": 1}}

        async def collect_demand(shortages, progress, max_fetches=0):
            return []

        async def personas(_env):
            return [{"target": ["推荐/搜索/广告"], "target_base": "上海"}]

        with mock.patch.object(mr, "collect_all", collect_all), \
                mock.patch.object(mr, "collect_demand", collect_demand), \
                mock.patch.object(ep, "_demand_personas", personas):
            asyncio.run(_drain(worker, env))

        state = json.loads(env.DATA.data[jobs.REFRESH_KEY])
        self.assertEqual(state["status"], "done", state.get("detail"))
        pool = [json.loads(line) for line in env.DATA.data[jobs.MARKET_KEY].splitlines() if line]
        self.assertEqual(len(pool), 1)
        self.assertEqual(pool[0]["status"], "active")


class JobPoolRulesTest(unittest.TestCase):
    def _pool_row(self, sid, days_old, city="上海"):
        seen = datetime.now(timezone.utc) - timedelta(days=days_old)
        return {"source": "x", "source_id": sid, "title": "数据分析师",
                "directions": ["数据分析"], "city": city,
                "last_seen_at": seen.isoformat()}

    def test_coverage_uses_three_day_freshness(self):
        now = datetime.now(timezone.utc).timestamp()
        fresh = self._pool_row("1", 2)
        old = self._pool_row("2", 4)
        gaps = jobs.coverage_gaps([fresh, old], ["数据分析"], "上海",
                                  ["数据分析"], need=8, now=now)
        self.assertEqual(gaps[0]["have"], 1)

    def test_merge_updates_seen_rows_but_only_adds_selected(self):
        old = {"source": "x", "source_id": "1", "title": "旧标题",
               "first_seen_at": "2026-01-01T00:00:00+00:00", "status": "active"}
        seen = {"source": "x", "source_id": "1", "title": "新标题"}
        unseen = {"source": "x", "source_id": "2", "title": "没被选中"}
        rows, _ = jobs.merge_market_rows([old], [seen, unseen], set())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "新标题")
        self.assertEqual(rows[0]["first_seen_at"], old["first_seen_at"])
        rows, _ = jobs.merge_market_rows(rows, [unseen], {jobs.row_key(unseen)})
        self.assertEqual(len(rows), 2)

    def test_prune_marks_stale_and_removed(self):
        rows = [self._pool_row("1", 15), self._pool_row("2", 31)]
        rows, stats = jobs.prune_market_rows(rows)
        self.assertEqual([r["status"] for r in rows], ["stale", "removed"])
        self.assertEqual(stats, {"stale": 1, "removed": 1})
        self.assertEqual(len(jobs.live_market_rows(rows)), 1)


if __name__ == "__main__":
    unittest.main()
