"""发信：用 Resend（env.RESEND_KEY）发送验证码；MAIL_FROM 为发信地址。

未配置时只记日志，不发信。
"""

import json

from workers import fetch as js_fetch


async def send_code(env, to: str, code: str) -> bool:
    subject = "Argus 验证码"
    text = f"你的验证码是 {code}，10 分钟内有效。不是你操作的请忽略。"
    sender = getattr(env, "MAIL_FROM", "") or ""
    key = getattr(env, "RESEND_KEY", "") or ""
    if not (key and sender):
        print(f"[mail] not configured; {to} code=***")
        return False
    resp = await js_fetch(
        "https://api.resend.com/emails", method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        body=json.dumps({"from": sender, "to": [to], "subject": subject, "text": text}))
    if resp.status == 200:
        return True
    print(f"[mail] resend {resp.status}: {(await resp.text())[:200]}")
    return False
