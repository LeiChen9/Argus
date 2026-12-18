"""岗位池脚本共用：JSONL 读写、manifest、raw 落盘、HTTP 拉取。

只放跨脚本重复的东西；来源特有的解析留在各自 collector 里。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36")
DEFAULT_PROXY = os.environ.get("ARGUS_PROXY", "http://127.0.0.1:8118")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def slug(text: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff-]", "_", text or "all")[:40] or "all"


def read_jsonl(path) -> list[dict]:
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n")
            if line.strip()]


def write_jsonl(path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8")


def write_json(path, payload: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_ids(path, key: str = "source_id") -> set[str]:
    return {str(row.get(key)) for row in read_jsonl(path) if row.get(key) is not None}


def append_jobs(path, rows: list[dict], seen: set[str] | None = None) -> int:
    path = Path(path)
    seen = seen if seen is not None else load_ids(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with path.open("a", encoding="utf-8") as fh:
        for row in rows:
            sid = str(row.get("source_id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            added += 1
    return added


def save_raw(out, source: str, name: str, page: int, data: dict) -> str:
    out = Path(out)
    folder = out / "raw" / source
    folder.mkdir(parents=True, exist_ok=True)
    page_path = folder / f"{slug(name)}_p{page}.json"
    write_json(page_path, data)
    return str(page_path.relative_to(out))


def load_manifest(path) -> dict:
    path = Path(path)
    if not path.exists():
        return {"runs": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"runs": []}
    except Exception:
        return {"runs": []}


def add_run(path, run: dict) -> dict:
    path = Path(path)
    manifest = load_manifest(path)
    manifest.setdefault("runs", []).append(run)
    manifest["updated_at"] = now()
    write_json(path, manifest)
    return manifest


def fetch_json(url: str, *, method: str = "GET", headers: dict | None = None,
               body: str | None = None, proxy: str | None = None, attempts: int = 2) -> dict:
    env = dict(os.environ)
    env.pop("ALL_PROXY", None)
    env.pop("all_proxy", None)
    cmd = ["curl", "-sS", "--max-time", "35", "-X", method, "-A", UA]
    if proxy:
        cmd += ["-x", proxy]
    for key, value in (headers or {}).items():
        cmd += ["-H", f"{key}: {value}"]
    if body is not None:
        cmd += ["--data-raw", body]
    cmd.append(url)

    last = None
    for attempt in range(attempts):
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=50)
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError:
                last = f"non-json: {proc.stdout[:120]}"
        else:
            last = (proc.stderr or f"curl exit {proc.returncode}").strip()[:200]
        if attempt + 1 < attempts:
            time.sleep(1.0)
    raise RuntimeError(last or "fetch failed")


def fetch_text(url: str, *, headers: dict | None = None, proxy: str | None = None,
               attempts: int = 2) -> str:
    """拉取 HTML/文本（跟随跳转、自动解压），给需要解析页面的源用。"""
    env = dict(os.environ)
    env.pop("ALL_PROXY", None)
    env.pop("all_proxy", None)
    cmd = ["curl", "-sS", "-L", "--compressed", "--max-time", "35", "-A", UA]
    if proxy:
        cmd += ["-x", proxy]
    for key, value in (headers or {}).items():
        cmd += ["-H", f"{key}: {value}"]
    cmd.append(url)

    last = None
    for attempt in range(attempts):
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=50)
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        last = (proc.stderr or f"curl exit {proc.returncode}").strip()[:200]
        if attempt + 1 < attempts:
            time.sleep(1.0)
    raise RuntimeError(last or "fetch failed")
