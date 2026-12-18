#!/usr/bin/env python3
"""collect_channels.py 的离线单测（假 fetch，不访问网络）。

运行：
  python3 -m unittest discover -s scripts/market -p 'test_*.py' -v
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect_channels as cc  # noqa: E402


def qs(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}


NOWCODER_HTML = """
<div class="job-card-item" data-v-1a>
  <a href="https://www.nowcoder.com/jobs/detail/327792?deliverSource=1&amp;pageSource=5001" class="job-message-boxs">
    <span class="job-name" data-v-1a>产品经理</span>
    <span class="job-salary">17-27K·15薪</span>
    <div class="job-info-item" style="color:#888">北京</div>
    <div class="job-info-item" style="color:#888"><!---->1-3年</div>
    <div class="job-info-item" style="color:#888">B端产品</div>
    <div class="job-info-item" style="color:#888">需求分析</div>
  </a>
  <a href="https://www.nowcoder.com/enterprise/179" class="company-message-box">
    <span class="company-name" data-v-1a>美团</span>
    <div class="company-info-item">互联网综合</div>
    <div class="company-info-item">10000人以上</div>
  </a>
</div>
<div class="job-card-item">
  <a href="https://www.nowcoder.com/enterprise/1"><span class="company-name">无标题公司</span></a>
</div>
<div class="job-card-item">
  <a href="https://www.nowcoder.com/jobs/detail/454029?channel=x">
    <span class="job-name">数据分析师</span>
    <div class="job-info-item">上海</div>
  </a>
</div>
"""


class TencentTests(unittest.TestCase):
    def test_list_plus_detail_and_dedupe(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            if "ByPostId" in url:
                pid = qs(url)["postId"]
                return {"Data": {"PostId": pid, "Responsibility": f"详情职责-{pid}",
                                 "Requirement": f"详情要求-{pid}", "LocationName": "上海",
                                 "CategoryName": "技术"}}
            page = int(qs(url)["pageIndex"])
            posts = ([{"PostId": "p1", "RecruitPostName": "数据分析", "LocationName": "深圳",
                       "CategoryName": "数据", "Responsibility": "列表职责", "Requirement": None,
                       "RequireWorkYearsName": "3-5年", "ComName": "腾讯",
                       "PostURL": "https://careers.tencent.com/jobdesc.html?postId=p1"},
                      {"PostId": "p2", "RecruitPostName": "算法工程", "LocationName": "北京"}]
                     if page == 1 else
                     [{"PostId": "p3", "RecruitPostName": "推荐算法", "LocationName": "深圳"}])
            return {"Data": {"Count": 3, "Posts": posts}}

        rows = cc.collect_tencent(["数据分析", "大模型"], pages=2, size=2, fetch=fake)
        self.assertEqual([r["source_id"] for r in rows], ["p1", "p2", "p3"])
        first = rows[0]
        self.assertEqual(first["source"], "tencent")
        self.assertEqual(first["company"], "腾讯")
        self.assertEqual(first["description"], "详情职责-p1")
        self.assertEqual(first["requirement"], "详情要求-p1")
        self.assertEqual(first["location"], "上海")
        self.assertEqual(first["category"], "技术")
        self.assertEqual(first["experience"], "3-5年")
        self.assertEqual(first["url"], "https://careers.tencent.com/jobdesc.html?postId=p1")
        self.assertEqual(sum("ByPostId" in u for u in calls), 3)
        self.assertEqual(sum("Query" in u for u in calls), 4)

    def test_pagination_stops_at_count(self):
        queries = []

        def fake(url, **kw):
            if "ByPostId" in url:
                return {"Data": {}}
            queries.append(int(qs(url)["pageIndex"]))
            return {"Data": {"Count": 2, "Posts": [{"PostId": "p1", "RecruitPostName": "A"},
                                                   {"PostId": "p2", "RecruitPostName": "B"}]}}

        rows = cc.collect_tencent(["数据分析"], pages=5, size=2, fetch=fake)
        self.assertEqual(len(rows), 2)
        self.assertEqual(queries, [1])

    def test_without_detail_keeps_list_fields(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            return {"Data": {"Count": 1, "Posts": [
                {"PostId": "p1", "RecruitPostName": "数据分析", "Responsibility": "列表职责",
                 "LocationName": "深圳", "CategoryName": "数据"}]}}

        rows = cc.collect_tencent(["数据分析"], pages=1, size=5, fetch=fake, with_detail=False)
        self.assertEqual(len(rows), 1)
        self.assertTrue(all("ByPostId" not in u for u in calls))
        self.assertEqual(rows[0]["description"], "列表职责")
        self.assertEqual(rows[0]["requirement"], "")

    def test_empty_post_id_is_skipped(self):
        def fake(url, **kw):
            return {"Data": {"Count": 2, "Posts": [{"PostId": "", "RecruitPostName": "无 id"},
                                                   {"PostId": "p2", "RecruitPostName": "有 id"}]}}

        rows = cc.collect_tencent(["x"], pages=1, size=5, fetch=fake, with_detail=False)
        self.assertEqual([r["source_id"] for r in rows], ["p2"])

    def test_detail_failure_keeps_list_row(self):
        def fake(url, **kw):
            if "ByPostId" in url:
                raise RuntimeError("boom")
            return {"Data": {"Count": 1, "Posts": [
                {"PostId": "p1", "RecruitPostName": "数据分析", "Responsibility": "列表职责"}]}}

        with redirect_stderr(io.StringIO()):
            rows = cc.collect_tencent(["x"], pages=1, size=5, fetch=fake)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["description"], "列表职责")


class BeisenTests(unittest.TestCase):
    @staticmethod
    def _job(jid, name="数据分析", loc="江苏省·苏州市·吴中区"):
        return {"JobAdId": jid, "JobAdName": name, "LocNames": [loc], "Duty": "职责",
                "Require": "要求", "Category": "社会招聘", "Kind": "全职",
                "PostDate": "2026-01-02T03:04:05", "YearsOfWorking": "3-5年"}

    def test_multi_tenant_pagination_and_partial_failure(self):
        calls = []

        def fake(url, method="GET", headers=None, body=None, **kw):
            calls.append((url, method, json.loads(body)))
            slug = url.split("//", 1)[1].split(".", 1)[0]
            page = json.loads(body)["PageIndex"]
            if slug == "dead":
                return {"Code": 500, "Message": "boom"}
            if page == 0:
                return {"Code": 200, "Count": 5, "Data": [self._job(1), self._job(2)]}
            return {"Code": 200, "Count": 5, "Data": [self._job(3)]}

        err = io.StringIO()
        with redirect_stderr(err):
            rows = cc.collect_beisen(["数据分析"], pages=5, size=2,
                                     tenants={"dreame": "追觅", "dead": "坏租户"}, fetch=fake)
        self.assertEqual([r["source_id"] for r in rows], ["dreame:1", "dreame:2", "dreame:3"])
        first = rows[0]
        self.assertEqual(first["source"], "beisen")
        self.assertEqual(first["company"], "追觅")
        self.assertEqual(first["location"], "江苏省·苏州市·吴中区")
        self.assertEqual(first["category"], "社会招聘 全职")
        self.assertEqual(first["url"], "https://dreame.zhiye.com/jobs/detail?jobAdId=1")
        self.assertEqual(first["published_at"], "2026-01-02T03:04:05")
        self.assertEqual(first["experience"], "3-5年")
        dreame_calls = [(u, b) for u, m, b in calls if "dreame" in u]
        self.assertEqual(len(dreame_calls), 2)
        self.assertEqual(calls[0][1], "POST")
        self.assertEqual(calls[0][2]["KeyWords"], "数据分析")
        self.assertIn("dead", err.getvalue())

    def test_all_tenants_fail_raises(self):
        def fake(url, method="GET", headers=None, body=None, **kw):
            return {"Code": 500, "Message": "boom"}

        with redirect_stderr(io.StringIO()):
            with self.assertRaises(RuntimeError):
                cc.collect_beisen(["x"], pages=1, size=5, tenants={"dead": "坏租户"}, fetch=fake)


class MokaTests(unittest.TestCase):
    @staticmethod
    def _job(jid="m1"):
        return {"id": jid, "title": "算法工程师", "description": "<p>职责</p><p>要求<br/>加分</p>",
                "locations": [{"province": "北京", "city": "北京市"}],
                "minExperience": 3, "maxExperience": 5, "publishedAt": "",
                "updatedAt": "2026-01-02T03:04:05", "department": {"name": "研发"},
                "zhineng": {"name": "算法"}}

    def test_collect_pages_and_strips_html(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            offset = int(qs(url)["offset"])
            if offset == 0:
                return {"total": 3, "jobs": [self._job("m1"), self._job("m2")]}
            return {"total": 3, "jobs": [self._job("m3")]}

        rows = cc.collect_moka(["算法"], pages=5, size=2, orgs={"moonshot": "月之暗面"}, fetch=fake)
        self.assertEqual([r["source_id"] for r in rows], ["moonshot:m1", "moonshot:m2", "moonshot:m3"])
        first = rows[0]
        self.assertEqual(first["source"], "moka")
        self.assertEqual(first["company"], "月之暗面")
        self.assertEqual(first["description"], "职责\n要求\n加分")
        self.assertEqual(first["location"], "北京市")
        self.assertEqual(first["experience"], "3-5年")
        self.assertEqual(first["category"], "研发 算法")
        self.assertEqual(first["published_at"], "2026-01-02T03:04:05")
        self.assertEqual(len(calls), 2)
        self.assertEqual(qs(calls[0])["keyword"], "算法")
        self.assertEqual(qs(calls[0])["mode"], "social")

    def test_bad_org_is_skipped(self):
        def fake(url, **kw):
            if "/bad?" in url:
                return {"oops": True}
            return {"total": 1, "jobs": [self._job()]}

        with redirect_stderr(io.StringIO()):
            rows = cc.collect_moka(["x"], pages=1, size=5, orgs={"bad": "坏", "ok": "好"}, fetch=fake)
        self.assertEqual([r["source_id"] for r in rows], ["ok:m1"])


class NowcoderTests(unittest.TestCase):
    def test_parse_cards(self):
        rows = cc.parse_nowcoder(NOWCODER_HTML)
        self.assertEqual([r["source_id"] for r in rows], ["327792", "454029"])
        first = rows[0]
        self.assertEqual(first["title"], "产品经理")
        self.assertEqual(first["company"], "美团")
        self.assertEqual(first["location"], "北京")
        self.assertEqual(first["experience"], "1-3年")
        self.assertEqual(first["category"], "B端产品 需求分析")
        self.assertEqual(first["url"], "https://www.nowcoder.com/jobs/detail/327792")
        self.assertEqual(rows[1]["company"], "")
        self.assertEqual(rows[1]["location"], "上海")

    def test_collect_fetches_once_and_dedupes(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            return NOWCODER_HTML + NOWCODER_HTML

        rows = cc.collect_nowcoder(fetch=fake)
        self.assertEqual([r["source_id"] for r in rows], ["327792", "454029"])
        self.assertEqual(calls, [cc.NOWCODER_JOBS])

    def test_collect_retries_transient_empty_page(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            return "" if len(calls) == 1 else NOWCODER_HTML

        with mock.patch.object(cc.time, "sleep"):
            rows = cc.collect_nowcoder(fetch=fake)
        self.assertEqual(len(calls), 2)
        self.assertEqual([r["source_id"] for r in rows], ["327792", "454029"])


class V2exTests(unittest.TestCase):
    def test_collect_topics(self):
        def fake(url, **kw):
            return [{"id": 123, "title": "[上海] 数据分析师", "content": "<p>招人<br>简历</p>",
                     "created": 1700000000, "url": "https://www.v2ex.com/t/123"}]

        rows = cc.collect_v2ex(fetch=fake)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["source"], "v2ex")
        self.assertEqual(r["source_id"], "123")
        self.assertEqual(r["title"], "[上海] 数据分析师")
        self.assertEqual(r["description"], "招人\n简历")
        self.assertEqual(r["published_at"], "2023-11-14T22:13:20+00:00")
        self.assertEqual(r["url"], "https://www.v2ex.com/t/123")


class CliTests(unittest.TestCase):
    def test_parse_map(self):
        self.assertEqual(cc.parse_map("", {"a": "A"}), {"a": "A"})
        self.assertEqual(cc.parse_map("x:公司X,y", {"a": "A"}), {"x": "公司X", "y": "y"})

    def test_main_writes_normalized_and_dedupes(self):
        fixture = [{"source": "v2ex", "source_id": "1", "company": "", "title": "数据分析",
                    "location": "", "description": "", "requirement": "", "category": "",
                    "published_at": "", "url": "", "experience": "", "collected_at": "t"}]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cc, "run_source", return_value=fixture) as run:
                with redirect_stdout(io.StringIO()):
                    cc.main(["--sources", "v2ex", "--out", tmp])
                self.assertEqual(run.call_count, 1)
                normalized = Path(tmp) / "normalized" / "v2ex.jsonl"
                self.assertEqual(len(normalized.read_text(encoding="utf-8").splitlines()), 1)
                manifest = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["runs"][0]["source"], "v2ex")
                self.assertEqual(manifest["runs"][0]["added"], 1)
                self.assertEqual(manifest["runs"][0]["status"], "ok")

                with redirect_stdout(io.StringIO()):
                    cc.main(["--sources", "v2ex", "--out", tmp])
                self.assertEqual(len(normalized.read_text(encoding="utf-8").splitlines()), 1)
                manifest = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["runs"][1]["added"], 0)

            with mock.patch.object(cc, "run_source", side_effect=RuntimeError("boom")):
                with redirect_stdout(io.StringIO()):
                    cc.main(["--sources", "v2ex", "--out", tmp])
                manifest = json.loads((Path(tmp) / "manifest.json").read_text(encoding="utf-8"))
                self.assertTrue(manifest["runs"][-1]["status"].startswith("error:"))


if __name__ == "__main__":
    unittest.main()
