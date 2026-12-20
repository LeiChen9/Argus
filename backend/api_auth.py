"""用户认证：注册 / 登录 / 登出 / 找回密码，用户表落 R2 的 _auth/users.json。

注册支持邮箱或用户名，登录两者都收。邮箱按小写归一。
密码用 sha256 加盐存（users[身份] = {salt, digest}），不存明文。
会话身份靠随机 token cookie（argus_user_v2=<token>）：登录时签发并写 R2，
登出时删除；解析时校验用户仍在用户表里（删表后旧会话立即失效）。
找回密码：往邮箱发 6 位验证码，存在 R2 _auth/codes/<身份>.json，
10 分钟过期、最多试 5 次。没有邮箱的账号只能人工重置。
"""

import hashlib, json, re, secrets, time

from workers import Response

import mail

USERS_KEY = "_auth/users.json"
SESSIONS_PREFIX = "_auth/sessions/"
CODES_PREFIX = "_auth/codes/"
ORDERS_PREFIX = "_auth/orders/"
COOKIE = "argus_user_v2"
CODE_TTL_MS = 600_000
CODE_TRIES = 5
CODE_COOLDOWN_MS = 60_000
MIN_PASSWORD = 6

# R2 key 是路径，斜杠会把命名空间劈开；留白/怪字符会让 key 难用。
_ID_RE = re.compile(r"^[A-Za-z0-9_.+@-]{1,64}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_env = None


def bind_r2(env) -> None:
    """entrypoint 加载时注入 users.json 的 R2 环境。"""
    global _env
    _env = env


class Bad(Exception):
    def __init__(self, detail: str, status: int = 400):
        self.detail = detail
        self.status = status


def norm_id(raw) -> str:
    """邮箱统一小写；用户名保持原样。"""
    s = str(raw or "").strip()
    return s.lower() if "@" in s else s


def _check_id(name: str) -> None:
    if not _ID_RE.match(name):
        raise Bad("用户名只能用字母数字和 - _ . + @，长度 1-64")
    if "@" in name and not _EMAIL_RE.match(name):
        raise Bad("邮箱格式不对")


async def load_users() -> dict:
    """读整张用户表。没建过就是空表（首次部署、注册第一个用户时）。"""
    if _env is None:
        return {}
    obj = await _env.DATA.get(USERS_KEY)
    if obj is None:
        return {}
    try:
        users = json.loads(await obj.text())
    except Exception as e:
        raise RuntimeError("用户表读取失败，拒绝覆盖写入") from e
    if not isinstance(users, dict):
        raise RuntimeError("用户表格式不对，拒绝覆盖写入")
    return users


async def save_users(users: dict) -> None:
    await _env.DATA.put(USERS_KEY, json.dumps(users, ensure_ascii=False, indent=2) + "\n")


def _digest(salt: str, password: str) -> str:
    return hashlib.sha256(f"{salt}:{password}".encode()).hexdigest()


def _code_hash(name: str, code: str) -> str:
    return hashlib.sha256(f"code:{name}:{code}".encode()).hexdigest()


async def _issue(name: str) -> str:
    token = secrets.token_urlsafe(32)
    await _env.DATA.put(f"{SESSIONS_PREFIX}{token}.json",
                        json.dumps({"user": name, "exp": time.time() + 31536000}))
    return token


async def resolve(token: str) -> str:
    try:
        obj = await _env.DATA.get(f"{SESSIONS_PREFIX}{token}.json")
        row = json.loads(await obj.text()) if obj else {}
    except Exception:
        return ""
    if not isinstance(row, dict):
        return ""
    try:
        exp = float(row.get("exp") or 0)
    except (TypeError, ValueError):
        return ""
    user = row.get("user", "")
    if exp <= time.time():
        return ""
    try:
        return user if user in await load_users() else ""
    except Exception:
        return ""


async def register(body: dict) -> Response:
    name = norm_id(body.get("username") or body.get("email"))
    password = body.get("password") or ""
    _check_id(name)
    if len(password) < MIN_PASSWORD:
        raise Bad(f"密码至少 {MIN_PASSWORD} 位")
    users = await load_users()
    if name in users:
        raise Bad("这个邮箱已被注册" if "@" in name else "这个用户名已被注册", status=409)
    salt = secrets.token_hex(8)
    users[name] = {"salt": salt, "digest": _digest(salt, password), "member_until": 0, "credit": 0}
    await save_users(users)
    return Response.json({"ok": True, "user": name}, headers=_cookie_header(await _issue(name)))


async def login(body: dict) -> Response:
    name = norm_id(body.get("username") or body.get("email"))
    password = body.get("password") or ""
    users = await load_users()
    rec = users.get(name)
    # 用户名不存在与密码错误同一口径：别替别人确认了哪个用户名注册过。
    if not isinstance(rec, dict) or rec.get("digest") != _digest(rec.get("salt", ""), password):
        raise Bad("用户名或密码不对", status=401)
    return Response.json({"ok": True, "user": name}, headers=_cookie_header(await _issue(name)))


async def logout(token: str) -> Response:
    try:
        await _env.DATA.delete(f"{SESSIONS_PREFIX}{token}.json")
    except Exception:
        pass
    return Response.json({"ok": True}, headers=_cookie_header(""))


async def recover(body: dict) -> Response:
    """发重置验证码。无论邮箱是否存在都回同一句，不泄露注册信息。"""
    name = norm_id(body.get("username") or body.get("email"))
    users = await load_users()
    if "@" in name and name in users:
        now = int(time.time() * 1000)
        key = f"{CODES_PREFIX}{name}.json"
        prev = await _env.DATA.get(key)
        try:
            sent_at = int(json.loads(await prev.text()).get("sent_at") or 0) if prev else 0
        except Exception:
            sent_at = 0
        if now - sent_at < CODE_COOLDOWN_MS:
            return Response.json({"ok": True})
        code = f"{secrets.randbelow(1_000_000):06d}"
        rec = {"hash": _code_hash(name, code),
               "exp": now + CODE_TTL_MS, "tries": 0, "sent_at": now}
        await _env.DATA.put(key, json.dumps(rec))
        sent = await mail.send_code(_env, name, code)
        if not sent:
            return Response.json({"ok": False, "error": "验证码发送失败，请稍后重试"}, status=502)
    return Response.json({"ok": True})


async def reset(body: dict) -> Response:
    name = norm_id(body.get("username") or body.get("email"))
    password = body.get("password") or ""
    code = str(body.get("code") or "").strip()
    if len(password) < MIN_PASSWORD:
        raise Bad(f"密码至少 {MIN_PASSWORD} 位")
    users = await load_users()
    await _consume_code(name, code)
    if name not in users:
        raise Bad("验证码不对或已过期")
    old = users.get(name) or {}
    salt = secrets.token_hex(8)
    users[name] = {"salt": salt, "digest": _digest(salt, password),
                   "member_until": old.get("member_until", 0), "credit": old.get("credit", 0)}
    await save_users(users)
    return Response.json({"ok": True})


async def _consume_code(name: str, code: str) -> None:
    key = f"{CODES_PREFIX}{name}.json"
    obj = await _env.DATA.get(key)
    if obj is None:
        raise Bad("验证码不对或已过期")
    try:
        rec = json.loads(await obj.text())
    except Exception:
        await _env.DATA.delete(key)
        raise Bad("验证码不对或已过期")
    if int(rec.get("exp") or 0) < int(time.time() * 1000):
        await _env.DATA.delete(key)
        raise Bad("验证码已过期")
    if not code or rec.get("hash") != _code_hash(name, code):
        rec["tries"] = int(rec.get("tries") or 0) + 1
        if rec["tries"] >= CODE_TRIES:
            await _env.DATA.delete(key)
        else:
            await _env.DATA.put(key, json.dumps(rec))
        raise Bad("验证码不对")
    await _env.DATA.delete(key)


async def afdian_order(order: dict) -> Response:
    """爱发电订单入账：按 out_trade_no 幂等，备注填账号邮箱。"""
    oid = str(order.get("out_trade_no") or "")
    plans = json.loads(getattr(_env, "AFDIAN_PLANS", "") or "{}")
    days = int((plans.get(str(order.get("plan_id") or "")) or {}).get("days") or 0)
    if oid and days and int(order.get("status") or 0) == 2 and not await _env.DATA.get(f"{ORDERS_PREFIX}{oid}.json"):
        users = await load_users()
        rec = users.get(norm_id(order.get("remark") or order.get("custom_order_id") or ""))
        if isinstance(rec, dict):
            rec["member_until"] = max(float(rec.get("member_until") or 0), time.time()) + days * 86400
            await save_users(users)
            await _env.DATA.put(f"{ORDERS_PREFIX}{oid}.json", json.dumps({"days": days, "ts": time.time()}))
        else:
            await _env.DATA.put(f"{ORDERS_PREFIX}pending/{oid}.json", json.dumps(order))
    return Response.json({"ec": 200, "em": ""})


def _cookie_header(value: str) -> dict:
    """Set-Cookie。SameSite=Lax、Secure、HttpOnly；Max-Age 一年，登出传空值即过期。"""
    max_age = 31536000 if value else 0
    cookie = f"{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; Secure; SameSite=Lax"
    return {"set-cookie": cookie}
