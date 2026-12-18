#!/usr/bin/env python3
"""backend/market_refresh.py 的离线单测（假 fetch，不访问网络）。"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
import market_refresh as mr  # noqa: E402


NOWCODER_HTML = """
<div class="job-card-item">
  <a href="https://www.nowcoder.com/jobs/detail/327792"><span class="job-name">数据分析师</span>
    <div class="job-info-item">北京</div><div class="job-info-item">1-3年</div>
    <div class="job-info-item">数据</div></a>
  <a href="https://www.nowcoder.com/enterprise/179"><span class="company-name">美团</span></a>
</div>
"""


def _tencent():
    return {"Data": {"Posts": [
        {"PostId": "t1", "ComName": "腾讯", "RecruitPostName": "数据分析师",
         "LocationName": "深圳", "Responsibility": "SQL 数据分析 指标体系",
         "Requirement": "3年经验", "CategoryName": "数据", "LastUpdateTime": "2026-12-01"},
    ]}}


def _meituan():
    return {"data": {"list": [
        {"jobUnionId": 1, "projectName": "美团", "name": "推荐算法工程师",
         "cityList": [{"name": "北京"}], "jobDuty": "推荐系统 召回 排序",
         "jobRequirement": "机器学习", "jobFamily": "算法"},
    ]}}


def _beisen():
    return {"Code": 200, "Data": [
        {"JobAdId": 10, "JobAdName": "商业分析师", "LocNames": ["上海"],
         "Duty": "经营分析 商业分析", "Require": "SQL", "Category": "分析",
         "Kind": "全职", "PostDate": "2026-12-01", "YearsOfWorking": "3-5年"},
    ]}


def _moka():
    return {"total": 1, "jobs": [
        {"id": 20, "title": "大模型应用工程师", "locations": [{"city": "杭州"}],
         "description": "<p>RAG Agent 大模型应用</p>",
         "department": {"name": "AI"}, "zhineng": {"name": "算法"},
         "minExperience": 3, "maxExperience": 5},
    ]}


class FakeFetch:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    async def __call__(self, url, **kwargs):
        self.calls.append(url)
        if any(f in url for f in self.fail):
            raise RuntimeError("boom")
        if "careers.tencent.com" in url:
            return json.dumps(_tencent(), ensure_ascii=False)
        if "city/search" in url:
            return json.dumps({"data": [{"code": "001009", "name": "上海市"}]}, ensure_ascii=False)
        if "zhaopin.meituan.com" in url:
            body = json.loads(kwargs.get("body") or "{}")
            city = ((body.get("cityList") or [{}])[0] or {}).get("code")
            if city == "001009":
                return json.dumps({"data": {"list": [
                    {"jobUnionId": 1000 + i, "projectName": "美团",
                     "name": f"上海推荐算法工程师{i}", "cityList": [{"name": "上海市"}],
                     "jobDuty": "推荐系统 召回 排序 广告算法",
                     "jobRequirement": "推荐算法 机器学习", "jobFamily": "算法"}
                    for i in range(8)
                ]}}, ensure_ascii=False)
            return json.dumps(_meituan(), ensure_ascii=False)
        if ".zhiye.com" in url:
            return json.dumps(_beisen(), ensure_ascii=False)
        if "api.mokahr.com" in url:
            return json.dumps(_moka(), ensure_ascii=False)
        if "nowcoder.com" in url:
            return NOWCODER_HTML
        if "v2ex.com" in url:
            return json.dumps([{"id": 99, "title": "数据分析师", "content": "SQL 数据分析",
                                "created": 1700000000, "url": "https://www.v2ex.com/t/99"}],
                              ensure_ascii=False)
        raise RuntimeError(f"unexpected {url}")


class ParseTests(unittest.TestCase):
    def test_parse_nowcoder(self):
        rows = mr.parse_nowcoder(NOWCODER_HTML)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_id"], "327792")
        self.assertEqual(rows[0]["company"], "美团")
        self.assertEqual(rows[0]["location"], "北京")

    def test_fill_city_and_clean(self):
        row = {"location": "上海·浦东新区", "city": None}
        self.assertTrue(mr.fill_city(row))
        self.assertEqual(row["city"], "上海")
        row2 = {"location": "安徽省·合肥市、北京市", "city": None}
        mr.fill_city(row2)
        self.assertEqual(row2["city"], "合肥")
        self.assertEqual(row2["cities"], ["合肥", "北京"])
        row3 = {"location": "北京市·上海市", "city": None}
        mr.fill_city(row3)
        self.assertEqual(row3["cities"], ["北京", "上海"])
        self.assertEqual(mr.clean("职责\nBOSS 安全提示\n噪声"), "职责")


class RunTests(unittest.TestCase):
    def test_full_run_with_fake_sources(self):
        fake = FakeFetch()
        phases = []

        async def on_progress(phase, pct, detail=""):
            phases.append((phase, pct, detail))

        with mock.patch.object(mr, "fetch", fake):
            rows, stats = asyncio.run(mr.run(on_progress))

        self.assertGreaterEqual(len(rows), 4)
        self.assertEqual(stats["sources"]["tencent"]["count"], 1)
        self.assertEqual(stats["sources"]["meituan"]["count"], 1)
        self.assertEqual(stats["sources"]["nowcoder"]["count"], 1)
        self.assertTrue(all(r.get("primary_direction") for r in rows))
        self.assertTrue(all(r.get("city") for r in rows if r["source"] != "v2ex"))
        self.assertTrue(any("分类" in p[0] for p in phases))
        self.assertEqual(stats["sampled"], len(rows))

    def test_one_source_failure_does_not_abort(self):
        fake = FakeFetch(fail=("v2ex.com",))
        with mock.patch.object(mr, "fetch", fake):
            rows, stats = asyncio.run(mr.collect_all())
        self.assertTrue(rows)
        self.assertEqual(stats["v2ex"]["count"], 0)
        self.assertIn("error", stats["v2ex"])

    def test_sampling_filters_campus_and_outsourcing(self):
        base = {"source": "x", "source_id": "1", "company": "甲公司", "title": "数据分析师",
                "location": "上海", "city": "上海", "description": "SQL 数据分析",
                "requirement": "数据分析", "experience": "3-5年", "collected_at": ""}
        rows = [
            {**base, "source_id": "1"},
            {**base, "source_id": "2", "title": "数据分析实习生", "experience": "在校/应届"},
            {**base, "source_id": "3", "company": "某外包公司"},
        ]
        classified = mr.classify_all(rows)
        _, selected, summary = mr.sample_rows(classified)
        self.assertEqual([r["source_id"] for r in selected], ["1"])
        self.assertEqual(summary["sampled"], 1)


class DemandTests(unittest.TestCase):
    def test_demand_cells_maps_target_tokens(self):
        personas = [
            {"target": ["推荐/搜索/广告", "数据科学/实验建模"], "target_base": "上海"},
            {"target": ["商业分析"], "target_base": "上海市"},
            {"target": ["数据分析"], "target_base": ""},
        ]
        cells = mr.demand_cells(personas)
        self.assertEqual(cells, {
            ("推荐/搜索/广告", "上海"): 1,
            ("数据科学/实验建模", "上海"): 1,
            ("商业分析/经营分析", "上海"): 1,
        })

    def test_demand_cell_reserved_in_sample(self):
        def row(i, city):
            return {"source": "x", "source_id": str(i), "company": f"公司{i % 3}",
                    "title": f"推荐算法工程师{i}", "location": city,
                    "description": "推荐系统 召回 排序 广告算法",
                    "requirement": "推荐算法 机器学习", "experience": "3-5年",
                    "collected_at": ""}
        rows = [row(i, "上海") for i in range(3)] + [row(100 + i, "北京") for i in range(20)]
        classified = mr.classify_all(rows)
        _, selected, summary = mr.sample_rows(
            classified, demand={("推荐/搜索/广告", "上海"): 1}, cell_min=3)
        sh = [r for r in selected if r.get("primary_direction") == "推荐/搜索/广告"
              and "上海" in (r.get("cities") or [])]
        self.assertEqual(len(sh), 3)
        self.assertEqual(summary["shortages"], [])

    def test_norm_title_keeps_department_prefix(self):
        self.assertNotEqual(mr.norm_title("点评技术-推荐算法工程师"),
                            mr.norm_title("点评技术-搜索算法工程师"))
        self.assertNotEqual(mr.norm_title("商业分析师（信息流产品方向）-大众点评"),
                            mr.norm_title("商业分析师(星级作者方向)-大众点评"))

    def test_demand_matches_any_direction(self):
        row = {"source": "x", "source_id": "1", "company": "美团",
               "title": "大模型搜推应用", "location": "上海",
               "description": "推荐系统 搜索 排序 大模型应用",
               "requirement": "机器学习 推荐算法", "experience": "3-5年",
               "collected_at": ""}
        classified = mr.classify_all([row])
        classified[0]["primary_direction"] = "AI 应用/大模型工程"
        classified[0]["directions"] = ["AI 应用/大模型工程", "推荐/搜索/广告"]
        _, selected, summary = mr.sample_rows(
            classified, demand={("推荐/搜索/广告", "上海"): 1}, cell_min=1)
        self.assertEqual(len(selected), 1)
        self.assertEqual(summary["shortages"], [])

    def test_run_targeted_collection_closes_cell_shortage(self):
        fake = FakeFetch()
        phases = []

        async def on_progress(phase, pct, detail=""):
            phases.append((phase, pct, detail))

        personas = [{"target": ["推荐/搜索/广告"], "target_base": "上海"}]
        with mock.patch.object(mr, "fetch", fake):
            rows, stats = asyncio.run(mr.run(on_progress, personas=personas))

        self.assertEqual(stats["shortages"], [])
        cell = stats["demand_cells"][0]
        self.assertEqual((cell["direction"], cell["city"]), ("推荐/搜索/广告", "上海"))
        self.assertGreaterEqual(cell["have"], 8)
        self.assertIn("demand", stats["sources"])
        self.assertTrue(any("定向补采" in p[0] for p in phases))
        self.assertTrue(rows)


if __name__ == "__main__":
    unittest.main()
