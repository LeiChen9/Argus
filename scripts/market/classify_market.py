#!/usr/bin/env python3
"""岗位方向归类（规则版）。

读 `market/normalized/*.jsonl`，按 9 个方向做关键词打分，输出：
  market/classified/rules/<source>.jsonl
  market/classified/all.jsonl
  market/classified/summary.json

只做规则，不调 LLM。低置信/多方向冲突/零命中的条目标 `needs_review`，
留给后续 LLM 复核。不改 backend、不写 data。

用法：
  python3 scripts/market/classify_market.py
"""

from __future__ import annotations

import argparse
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import market_common as mc

DIRECTIONS = {
    "推荐/搜索/广告": ["推荐算法", "推荐系统", "召回", "排序", "ctr", "广告算法", "广告策略",
                        "竞价", "信息流", "搜索算法", "搜索推荐", "ranking", "recommend",
                        "advertising", "ad ranking"],
    "CV/多模态": ["计算机视觉", "视觉算法", "图像算法", "目标检测", "图像分割", "ocr", "多模态",
                  "视频生成", "aigc", "图像", "computer vision", "vision", "multimodal",
                  "detection", "segmentation", "image"],
    "语音/音频": ["语音识别", "语音合成", "声学", "音频算法", "asr", "tts", "speech", "audio",
                  "声纹", "降噪"],
    "NLP/LLM": ["nlp", "自然语言", "预训练", "微调", "语言模型", "transformer", "tokenizer",
                "文本生成", "对话系统", "大模型算法", "llm算法", "大模型训练", "llm训练",
                "基座模型", "foundation model"],
    "运筹/决策": ["运筹", "优化算法", "调度", "路径规划", "强化学习", "决策优化",
                  "operations research", "optimization", "scheduling", "reinforcement"],
    "自驾/机器人": ["自动驾驶", "感知算法", "规划控制", "slam", "机器人", "无人车",
                    "autonomous", "robotics", "perception", "motion planning"],
    "数据分析": ["数据分析", "数据挖掘", "指标体系", "归因", "bi", "sql", "数据仓库",
                 "数据开发", "ab测试", "a/b", "漏斗", "留存", "数据洞察", "data analyst",
                 "data consultant", "data engineer", "data analytics", "data management",
                 "data architect", "data specialist", "analytics", "business intelligence"],
    "数据科学/实验建模": ["数据科学", "data scientist", "data science", "统计建模", "实验设计",
                         "实验分析", "因果推断", "causal inference", "预测模型", "forecasting",
                         "假设检验", "回归", "时间序列", "统计", "modeling", "建模"],
    "机器学习工程/MLOps": ["机器学习工程", "机器学习平台", "ml engineer", "machine learning engineer",
                          "mlops", "特征工程", "模型部署", "模型上线", "模型生命周期",
                          "分布式训练", "模型压缩", "serving", "inference", "pipeline", "ml platform"],
    "数据运营/增长分析": ["数据运营", "增长分析", "用户增长", "增长策略", "运营分析", "数据质量",
                         "指标运营", "数据治理", "看板", "dashboard", "growth", "data operations",
                         "数据监控", "业务监控"],
    "商业分析/经营分析": ["商业分析", "经营分析", "战略分析", "业务分析", "策略分析", "商业策略",
                          "经营策略", "business analyst", "strategy", "commercial analysis"],
    "AI 应用/大模型工程": ["ai应用", "ai 应用", "大模型应用", "llm应用", "rag", "agent", "智能体",
                           "ai产品", "ai工程", "prompt工程", "模型评测", "应用算法", "大模型工程",
                           "llm工程", "ai解决方案", "ai application", "llm application", "genai",
                           "生成式"],
    "AI Infra/推理工程": ["ai infra", "ai基础设施", "推理工程", "推理优化", "推理加速", "训练框架",
                          "gpu", "cuda", "算子", "编译器", "triton", "vllm", "tensorrt", "模型服务",
                          "高性能计算", "hpc"],
}

FAMILY = {
    "推荐/搜索/广告": "算法工程",
    "CV/多模态": "算法工程",
    "语音/音频": "算法工程",
    "NLP/LLM": "算法工程",
    "运筹/决策": "算法工程",
    "自驾/机器人": "算法工程",
    "数据科学/实验建模": "数据科学",
    "机器学习工程/MLOps": "数据科学",
    "数据分析": "分析",
    "数据运营/增长分析": "分析",
    "商业分析/经营分析": "分析",
    "AI 应用/大模型工程": "AI 工程",
    "AI Infra/推理工程": "AI 工程",
}

TECH = ("算法", "工程师", "研发", "开发", "数据", "模型", "架构", "科学", "分析", "研究",
        "专家", "技术", "平台")
NON_TECH = ("产品经理", "运营", "销售", "市场", "设计", "客服", "招聘", "hr", "财务", "法务",
            "行政", "品牌", "营销", "商务")
TARGET_ROLE = ("数据分析", "数据科学", "数据挖掘", "算法", "工程师", "研发", "开发", "科学家",
               "研究员", "分析师", "架构师", "data analyst", "data scientist", "data engineer",
               "machine learning", "ml engineer", "research scientist", "software engineer")
NON_TARGET_TITLE = ("data center", "facility", "technician", "tax", "finance", "accounting",
                    "sales", "marketing", "recruiter", "customer service", "support", "legal",
                    "administrative", "operations manager", "数据中心", "机房", "税务", "会计",
                    "销售", "市场", "客服", "行政", "法务", "招聘")


BOUNDARY = {"bi", "cv", "rag", "ctr", "asr", "tts", "nlp", "llm", "sql", "ocr", "ai"}


def count_hits(text: str, keywords: list[str]) -> dict[str, int]:
    low = text.lower()
    out = {}
    for kw in keywords:
        key = kw.lower()
        if key in BOUNDARY:
            # 短英文词必须按词边界匹配：bi 不能命中 ability，rag 不能命中 storage。
            n = len(re.findall(rf"(?<![a-z0-9]){re.escape(key)}(?![a-z0-9])", low))
        else:
            n = low.count(key)
        if n:
            out[kw] = n
    return out


def classify(row: dict, min_score: int, min_dir_score: int, margin: int) -> dict:
    title_only = (row.get("title") or "").lower()
    title_part = f"{title_only} {(row.get('category') or '').lower()}"
    body_part = f"{row.get('description') or ''} {row.get('requirement') or ''}".lower()
    scores, hits = {}, {}
    for direction, keywords in DIRECTIONS.items():
        title_hits = count_hits(title_part, keywords)
        body_hits = count_hits(body_part, keywords)
        score = 3 * sum(title_hits.values()) + sum(min(n, 3) for n in body_hits.values())
        if score:
            scores[direction] = score
            hits[direction] = sorted(set(title_hits) | set(body_hits))[:6]

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    directions = [d for d, s in ranked if s >= min_dir_score]
    top = ranked[0][1] if ranked else 0
    second = ranked[1][1] if len(ranked) > 1 else 0

    title_has_tech = any(t in title_only for t in TECH)
    title_non_tech = any(t in title_only for t in NON_TECH)
    target_role = any(t in title_only for t in TARGET_ROLE)
    non_target_title = any(t in title_only for t in NON_TARGET_TITLE)
    role_conflict = title_non_tech and title_has_tech
    excluded_reason = ""
    if non_target_title and not target_role:
        excluded_reason = "non_target_role"
    elif not directions:
        excluded_reason = "no_direction_hit"
    elif title_non_tech and not title_has_tech:
        excluded_reason = "non_target_role"

    reasons = []
    if top == 0:
        reasons.append("no_hit")
    if top < min_score:
        reasons.append("low_score")
    if second and (top - second) <= margin and top < 12:
        reasons.append("ambiguous")
    if len(directions) >= 3 and top < 10:
        reasons.append("multi_direction")
    if not (row.get("description") or row.get("requirement")):
        reasons.append("no_body")
    if role_conflict:
        reasons.append("role_conflict")

    return {
        **row,
        "directions": directions,
        "primary_direction": directions[0] if directions else None,
        "family": FAMILY.get(directions[0]) if directions else None,
        "relevant": not excluded_reason,
        "excluded_reason": excluded_reason,
        "scores": dict(ranked),
        "keyword_hits": hits,
        "needs_review": bool(reasons),
        "review_reason": ",".join(reasons),
        "classifier": "rules",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--normalized", default="market/normalized")
    ap.add_argument("--out", default="market/classified")
    ap.add_argument("--min-score", type=int, default=3)
    ap.add_argument("--min-direction-score", type=int, default=2)
    ap.add_argument("--margin", type=int, default=1)
    args = ap.parse_args()

    src_dir = Path(args.normalized)
    out_dir = Path(args.out)
    rules_dir = out_dir / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "params": {"min_score": args.min_score, "min_direction_score": args.min_direction_score,
                   "margin": args.margin},
        "total": 0,
        "by_source": {},
        "by_direction": {},
        "needs_review": 0,
    }
    all_dirs = Counter()
    all_rows = []

    for path in sorted(src_dir.glob("*.jsonl")):
        source = path.stem
        rows = mc.read_jsonl(path)
        classified = [classify(r, args.min_score, args.min_direction_score, args.margin) for r in rows]

        mc.write_jsonl(rules_dir / f"{source}.jsonl", classified)
        all_rows.extend(classified)

        by_dir = Counter(d for r in classified for d in r["directions"])
        all_dirs.update(by_dir)
        summary["by_source"][source] = {
            "total": len(classified),
            "relevant": sum(1 for r in classified if r["relevant"]),
            "excluded": sum(1 for r in classified if not r["relevant"]),
            "needs_review": sum(1 for r in classified if r["needs_review"]),
            "directions": dict(by_dir),
        }
        summary["total"] += len(classified)
        summary["needs_review"] += sum(1 for r in classified if r["needs_review"])
        print(f"[{source}] total={len(classified)} relevant={summary['by_source'][source]['relevant']} "
              f"excluded={summary['by_source'][source]['excluded']} "
              f"needs_review={summary['by_source'][source]['needs_review']}")

    mc.write_jsonl(out_dir / "all.jsonl", all_rows)

    summary["by_direction"] = dict(all_dirs.most_common())
    summary["by_family"] = dict(Counter(
        FAMILY.get(r["primary_direction"]) for r in all_rows if r.get("primary_direction")).most_common())
    mc.write_json(out_dir / "summary.json", summary)
    print(f"\ntotal={summary['total']} needs_review={summary['needs_review']} -> {out_dir}")
    print("directions:", summary["by_direction"])
    print("families:", summary["by_family"])


if __name__ == "__main__":
    main()
