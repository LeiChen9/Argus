#!/usr/bin/env python3
"""CDP 抓取公共件：开页 / 读页面自身发出的响应 / 取渲染文本 / 滚动 / 关页。

只做被动旁听 + 读 DOM，不注入请求、不绕验证。供 collect_boss / fetch_boss_details / collect_liepin 复用。
前置：9222 端口有已登录的 Chrome。
"""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "vendor" / "boss-zhipin-scraper" / "scripts"))
from boss_cdp_raw import CDPSession, create_page_session  # noqa: E402,F401


def open_page(cdp: CDPSession, url: str, wait: float = 6.0, timeout: float = 20):
    tid, sid = create_page_session(cdp, background=True)
    cdp.events.clear()
    cdp.send("Network.enable", {}, sid)
    cdp.send("Page.navigate", {"url": url}, sid, timeout=timeout)
    time.sleep(wait)
    return tid, sid


def close(cdp: CDPSession, tid: str) -> None:
    try:
        cdp.send("Target.closeTarget", {"targetId": tid}, timeout=5)
    except Exception:
        pass


def responses(cdp: CDPSession, sid: str, needle: str, limit: int = 100,
              seen: set | None = None, mime: str | None = None) -> list[tuple[str, str, str]]:
    """收集页面自身发出的、URL 含 needle 的响应体 [(url, body, mime)]，可按 requestId 去重/按 mime 过滤。"""
    out: list[tuple[str, str, str]] = []
    for ev in cdp.events:
        if ev.get("method") != "Network.responseReceived":
            continue
        if ev.get("sessionId") not in (None, sid):
            continue
        p = ev.get("params", {})
        resp = p.get("response", {})
        url, mt = resp.get("url") or "", (resp.get("mimeType") or "").lower()
        if needle not in url or (mime and mime not in mt):
            continue
        rid = p.get("requestId")
        if seen is not None and rid in seen:
            continue
        try:
            r = cdp.send("Network.getResponseBody", {"requestId": rid}, sid, timeout=10)
            body = r.get("result", {}).get("body") or ""
            if r.get("result", {}).get("base64Encoded"):
                body = base64.b64decode(body).decode("utf-8", "replace")
        except Exception:
            continue
        if seen is not None:
            seen.add(rid)
        out.append((url, body, mt))
        if len(out) >= limit:
            break
    return out


def scroll(cdp: CDPSession, sid: str) -> None:
    try:
        cdp.send("Runtime.evaluate", {"expression": "window.scrollTo(0, document.body.scrollHeight)",
                                      "returnByValue": True}, sid, timeout=8)
    except Exception:
        pass


def page_text(cdp: CDPSession, url: str, wait: float = 7.0, timeout: float = 20) -> str:
    tid, sid = open_page(cdp, url, wait, timeout)
    try:
        r = cdp.send("Runtime.evaluate", {"expression": "(document.body?document.body.innerText:'')",
                                          "returnByValue": True}, sid, timeout=15)
        return r.get("result", {}).get("result", {}).get("value") or ""
    finally:
        close(cdp, tid)
