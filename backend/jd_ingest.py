"""JD 截图摄入：多段 OCR 文本 → 一次 LLM 清洗合并 → 落一条投递记录。

定位是工具：用户发几张截图，我们把 OCR 结果交给模型做**去重、接缝合并**，
产出一份干净 JD 存进 applications，供后续挑简历 / 面试准备复用。

清洗是判断活，钉 GEMINI（同 critique）；失败照常降级到链上其余模型。
"""

from __future__ import annotations

import re

import applications
from common import GEMINI_MODEL, call_llm_async

MAX_IMAGES = 10
MAX_TEXT = 20000  # 一次最多喂进模型的字符数，防止异常大输入顶爆上下文

MERGE_PROMPT = """你在整理一份从多张手机截图 OCR 出来的岗位 JD。输入是按截图顺序排列的若干段文本，段与段之间可能大量重复（相邻两屏有重叠）。

只做三件事：
1. 去掉截图之间重复的内容（整行或整段的重复只留一次）。
2. 把被截断的句子接成通顺的整段。
3. 保持原有顺序。

硬约束：
- 不改写、不精简、不润色、不翻译、不总结；保留原文措辞和技术术语（ONNX、TensorRT、INT4/INT8、LoRA/QLoRA 等原样）。
- 发现明显的断裂（句子断在半截、章节标题下没有内容、两段接不上）时写在 COVERAGE 里提示，但**不要凭空补全**——宁可标注缺失，也不要编出原文没有的要求。

输出格式（严格照做，不要用 JSON、不要 markdown 代码块、不要解释）：
第一行：COVERAGE: <没有明显问题就留空，否则一句话>
第二行：@@JD@@
之后：整理后的完整 JD 原文（可多行）
"""

_MARKER = "@@JD@@"


def _parse_merge(raw: str) -> tuple[str, str]:
    """从纯文本输出里拆出 (JD, coverage)。找不到标记就把整段当 JD。"""
    body = (raw or "").strip()
    if body.startswith("```"):
        body = body.removeprefix("```").strip().removeprefix("text").strip()
        body = body.rsplit("```", 1)[0].strip()
    if _MARKER in body:
        head, jd = body.split(_MARKER, 1)
        cov = head.strip()
        if cov.upper().startswith("COVERAGE:"):
            cov = cov.split(":", 1)[1].strip()
        return jd.strip(), cov
    return body, ""


def _despace(text: str) -> str:
    """去掉 OCR 在汉字之间插的多余空格；保留换行与汉字/英文之间的空格。
    只处理行内空白（空格/制表/全角空格），不碰 \\n——否则段落和章节标题会被并成一行。"""
    return re.sub(r"(?<=[\u4e00-\u9fff])[ \t\u3000]+(?=[\u4e00-\u9fff])", "", text or "").strip()


def _material(texts: list[str]) -> str:
    blocks = [f"【第{i}张】\n{t}" for i, t in enumerate(texts, 1)]
    return "\n\n".join(blocks)[:MAX_TEXT]


async def ingest(texts: list[str]) -> dict:
    """多段 OCR 文本 → 合并成一份 JD → 记一笔投递。"""
    texts = [_despace(t) for t in (texts or []) if (t or "").strip()][:MAX_IMAGES]
    if not texts:
        raise ValueError("没有可用的 OCR 文本")

    msg = await call_llm_async(
        [{"role": "user", "content": MERGE_PROMPT},
         {"role": "user", "content": _material(texts)}],
        temperature=0, max_tokens=8192, pinned=GEMINI_MODEL,
    )
    jd, coverage = _parse_merge(msg["content"])
    if not jd:
        raise RuntimeError("清洗后 JD 为空")

    await applications.record(jd)
    return {"status": "ok", "jd": jd, "coverage": coverage,
            "chars": len(jd), "images": len(texts)}
