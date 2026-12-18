"""Worker 侧写路径：persona 上传 / 求职意向、简历手改。

领域逻辑全在 persona.py / resume.py（async + save_file_async，R2 与离线
双模式）；这里只做 HTTP 边界：multipart 解析、错误码映射（400 校验 /
404 没有 / 502 LLM 挂）。读路径在 api_read.py。

"""

from workers import Response

import common
import jd_ingest
import persona
import resume
from persona import init_persona_from_text, read_upload, save_targets, MAX_BYTES, diagnose

VALID_OPS = {"set", "add", "remove", "move"}


class Bad(Exception):
    """HTTP 边界错误。entrypoint 接住转 JSON 响应。"""

    def __init__(self, detail: str, status: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status = status


async def persona_init(request) -> Response:
    """POST /api/persona/init：传简历 md/txt（multipart）或前端抽好的文本（JSON）。

    PDF 由前端 pdf.js 抽文本后走 JSON，避开 pyodide 解析 PDF 的 CPU 开销。
    """
    try:
        ctype = (request.headers.get("content-type") or "").lower()
        if "application/json" in ctype:
            body = await request.json()
            if not isinstance(body, dict):
                raise Bad("请求体不是合法 JSON")
            text = (str(body.get("text") or "")).strip()
            if not text:
                raise Bad("没读到文本")
            if len(text.encode("utf-8")) > MAX_BYTES:
                raise Bad(f"文本过大（>{MAX_BYTES // 1024}KB）")
        else:
            form = await request.form_data()
            f = form.get("file")
            if f is None:
                raise Bad("没有 file 字段")
            text = read_upload(f.name, await f.bytes())
    except Bad:
        raise
    except ValueError as e:
        raise Bad(str(e))
    except Exception:
        raise Bad("简历上传失败")
    try:
        saved = await init_persona_from_text(text)
        # 诊断是"第一分钟"的加成，不是上传的前置条件：失败就不带，前端退回计数提示。
        try:
            diag = await diagnose()
        except Exception:
            diag = None
        return Response.json({**saved, **({"diagnosis": diag} if diag else {})})
    except Exception as e:
        # LLM 全链挂掉或 JSON 修不回来：与从前 FastAPI 版的 502 口径一致。
        return Response.json({"detail": f"LLM 解析失败：{e}"}, status=502)
    finally:
        await common.flush_usage()


async def persona_targets(request) -> Response:
    """PATCH /api/persona/targets：只改求职意向三个字段。"""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except Exception:
        raise Bad("请求体不是合法 JSON")
    return Response.json(await save_targets(
        body.get("target") or [],
        body.get("target_base") or "",
        body.get("target_salary") or "",
    ))


async def resume_edits(career_id: str, request) -> Response:
    """POST /api/resumes/{id}/edits：用户在 Resume 页的手改，ops 照单落盘。"""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except Exception:
        raise Bad("请求体不是合法 JSON")
    ops = body.get("ops") or []
    if not isinstance(ops, list) or any(not isinstance(op, dict) or op.get("op") not in VALID_OPS or not op.get("path") for op in ops):
        raise Bad("ops 只能是 set/add/remove/move 且必须带 path")
    try:
        if career_id == persona.MASTER_ID:
            doc = await persona.apply_master_edits(ops, body.get("reason") or "手动编辑")
        else:
            await resume.apply_edits(career_id, ops, body.get("reason") or "手动编辑")
            doc = resume.document(career_id)
    except FileNotFoundError as e:
        return Response.json({"detail": str(e)}, status=404)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        return Response.json({"detail": str(e)}, status=400)
    if not doc:
        return Response.json({"detail": f"{career_id} 还没有简历"}, status=404)
    return Response.json(doc)


async def jd_screens(request) -> Response:
    """POST /api/jd/ingest：多张 JD 截图的 OCR 文本 → 清洗合并 → 记一笔投递。"""
    try:
        body = await request.json()
        if not isinstance(body, dict):
            raise ValueError
    except Exception:
        raise Bad("请求体不是合法 JSON")
    texts = body.get("texts")
    if not isinstance(texts, list) or not texts or any(not isinstance(t, str) for t in texts):
        raise Bad("texts 必须是文本数组")
    try:
        return Response.json(await jd_ingest.ingest(texts))
    except ValueError as e:
        return Response.json({"detail": str(e)}, status=400)
    except Exception as e:
        print(f"[jd_ingest] error: {type(e).__name__}: {e}")
        return Response.json({"detail": f"整理 JD 失败：{e}"}, status=502)
    finally:
        await common.flush_usage()
