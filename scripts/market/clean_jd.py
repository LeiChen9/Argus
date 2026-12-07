#!/usr/bin/env python3
"""Strip BOSS page/chrome noise from JD fields; merge smartrecruiters bodies -> all_clean.jsonl."""
import json
import re
from pathlib import Path
from sample_market import CITY_TIER
BASE = Path(__file__).resolve().parents[2] / "market" / "sampled_final"
MARKERS = ("BOSS 安全提示", "BOSS直聘严禁", "竞争力分析", "看过该职位的人还看了", "精选职位",
           "登录BOSS直聘", "京ICP备", "页面更新时间", "企业服务热线", "发送验证码", "扫描成功",
           "BOSS直聘APP", "我是BOSS", "更多在线牛人", "公司介绍", "工商信息", "更多职位")
TAIL = re.compile(r"\n[\u4e00-\u9fa5A-Za-z·]{2,8}\s*\n(?:[^\n]*?(?:活跃|在线)\s*\n)?\s*[^\n]{0,40}\n·\n[^\n]{1,15}\s*$")
def clean(t):
    t = t or ""
    ends = [t.find(m) for m in MARKERS if m in t]
    t = t[:min(ends)] if ends else t
    return TAIL.sub("", t).strip()
FIELD_BAND = {"在校/应届": "校招", "经验不限": "0-3", "1年以内": "0-3", "1-3年": "0-3",
              "3-5年": "3-5", "5-10年": "5-10", "10年以上": "10+"}
def exp_band(r):
    b = FIELD_BAND.get(str(r.get("experience") or ""))
    if b: return b, "field"
    t = f"{r.get('title','')} {r.get('requirement','')} {r.get('description','')}".lower()
    if re.search(r"应届|在校生|校招|毕业时间|20\d\d届|秋招|春招", t): return "校招", "text"
    if re.search(r"经验不限|不限经验|无需经验", t): return "0-3", "text"
    m = re.search(r"(\d+)\s*[-~至到]\s*(\d+)\s*年", t) or re.search(r"(\d+)\s*年(?:以上|及以上|\+)|至少\s*(\d+)\s*年", t)
    if m:
        n = int(m.group(1) or m.group(2))
        return ("0-3" if n < 3 else "3-5" if n < 5 else "5-10" if n < 10 else "10+"), "text"
    if re.search(r"总监|director|principal|staff|十年|10\s*年", t): return "10+", "text"
    if re.search(r"资深|senior|专家|高级|lead|架构师", t): return "5-10", "text"
    if re.search(r"初级|junior|助理|实习|entry|工程师\s*i{1,2}\b", t): return "0-3", "text"
    if re.search(r"工程师\s*iii\b|engineer\s*iii\b|\bsr\.?\b", t): return "5-10", "text"
    return "3-5", "default"
def fill_city(r):
    """city 空的补回来：国内按 location 前缀，带字母的算海外。"""
    if r.get("city"):
        return False
    loc = r.get("location") or ""
    r["city"] = next((c for c in CITY_TIER if loc.startswith(c)), None) or (
        "海外" if re.search(r"[A-Za-z]", loc) else None)
    return bool(r["city"])

extra = {}
for dp in (BASE.parent / "details").glob("*.jsonl"):
    extra.update({r["source_id"]: r for r in map(json.loads, open(dp))})
src = [json.loads(l) for l in open(BASE / "all_reviewed.jsonl") if l.strip()]
tp = BASE / "topup.jsonl"
if tp.exists():
    src += [json.loads(l) for l in open(tp) if l.strip()]
rows = []
filled = 0
for r in src:
    x = extra.get(r["source_id"], {})
    r["description"] = clean(r.get("description")) or clean(x.get("description"))
    r["requirement"] = clean(r.get("requirement")) or clean(x.get("requirement"))
    r["exp_band"], r["exp_band_source"] = exp_band(r)
    r["pool"] = "campus" if r["exp_band"] == "校招" else "social"
    filled += fill_city(r)
    rows.append(r)
for pool, subset in [("clean", rows)] + [(p, [r for r in rows if r["pool"] == p]) for p in ("social", "campus")]:
    with open(BASE / f"all_{pool}.jsonl", "w") as f:
        for r in subset:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"wrote all_clean={len(rows)} social={sum(1 for r in rows if r['pool']=='social')} campus={sum(1 for r in rows if r['pool']=='campus')} city_filled={filled}")
