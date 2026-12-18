// me.js —— Me 页：登录 / 注册 / 账号信息 / token 用量。
//
// 数据隔离的可见面就这一页：登录前只看得到首页，数据页由 Worker 401 挡住；
// 登录后看到「我是谁」和「我烧了多少 token」。用量是 Worker 每轮对话结束时
// 累加进 <用户>/usage.json 的，前端只读不算。

import { api, apiJson, readJson } from "./api.js";

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
};

const root = () => document.getElementById("me-body");

const fmt = (n) => {
  n = Number(n) || 0;
  if (n >= 1e6) return `${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `${(n / 1e3).toFixed(1)}k`;
  return String(n);
};

// 当前登录框显示的是哪一种（"" = 普通登录/注册）。用来防重画，见下。
let loginMode = null;

function renderLogin(message) {
  const box = root();
  // **已经在显示同一个登录框就别重画**：重画等于 replaceChildren，用户刚打到
  // 一半的用户名会被清空、焦点也会丢。页面上任何一次 401 都会走到这里
  // （app.js 的闸门、chat 启动时的 persona 探测），打字过程中被清掉就是这么来的。
  if (loginMode === (message || "") && box.querySelector(".meform")) return;
  loginMode = message || "";
  box.replaceChildren();

  let mode = "login"; // login | register | recover | reset
  const form = el("form", "meform");
  const user = el("input", "meform__input");
  user.name = "username"; user.autocomplete = "username";
  user.required = true; user.maxLength = 64;
  const pass = el("input", "meform__input");
  pass.name = "password"; pass.type = "password"; pass.placeholder = "密码";
  pass.autocomplete = "current-password"; pass.required = true;
  const code = el("input", "meform__input");
  code.name = "code"; code.inputMode = "numeric"; code.placeholder = "邮箱验证码";
  code.autocomplete = "one-time-code";
  code.hidden = true; code.required = false;

  const note = el("p", "meform__note", message || "");
  const swap = el("button", "meform__alt", "没有账号？注册");
  swap.type = "button";
  const forgot = el("button", "meform__alt", "忘记密码");
  forgot.type = "button";
  form.append(user, pass, code);

  const submit = el("button", "meform__btn", "登录");
  submit.type = "submit";
  form.append(submit, note);

  const send = async (path, body) => {
    note.textContent = "…";
    const res = await api(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await readJson(res);
    if (!res.ok) throw Object.assign(new Error(data.detail || data.error || `HTTP ${res.status}`),
      { detail: data.detail || data.error });
    return data;
  };

  const render = () => {
    user.readOnly = mode === "reset";
    pass.hidden = mode === "recover";
    pass.required = mode !== "recover";
    code.hidden = mode !== "reset";
    code.required = mode === "reset";
    forgot.hidden = mode !== "login";
    swap.textContent = mode === "register" ? "已有账号？登录" : mode === "login" ? "没有账号？注册" : "返回登录";
    submit.textContent = { login: "登录", register: "注册并登录", recover: "发送验证码", reset: "设置新密码" }[mode];
    user.placeholder = "邮箱或用户名";
    pass.placeholder = mode === "reset" ? "新密码" : "密码";
    pass.autocomplete = mode === "reset" ? "new-password" : "current-password";
  };

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      if (mode === "login" || mode === "register") {
        await send(`/api/auth/${mode}`, { username: user.value.trim(), password: pass.value });
        note.textContent = "";
        const next = sessionStorage.getItem("argus_after_login");
        sessionStorage.removeItem("argus_after_login");
        location.assign(next === "chat" ? "/chat" : "/");
      } else if (mode === "recover") {
        await send("/api/auth/recover", { username: user.value.trim() });
        mode = "reset";
        render();
        note.textContent = "如果这个邮箱可用，验证码已发出";
      } else {
        await send("/api/auth/reset", { username: user.value.trim(), code: code.value.trim(), password: pass.value });
        mode = "login";
        pass.value = code.value = "";
        render();
        note.textContent = "密码已更新，请登录";
      }
    } catch (err) {
      note.textContent = err.detail || err.message || "请求失败";
    }
  });

  swap.addEventListener("click", () => {
    mode = mode === "register" ? "login" : mode === "login" ? "register" : "login";
    render();
    note.textContent = mode === "register" ? "注册后上传简历，选择方向即可开始" : "";
  });

  forgot.addEventListener("click", () => {
    mode = "recover";
    render();
    note.textContent = "";
  });

  box.append(form, swap, forgot);
  render();
  user.focus();
}

const statRow = (title, sub) => {
  const row = el("div", "me-row");
  const text = el("span", "me-row__text");
  text.append(el("b", null, title), el("i", null, sub));
  row.append(text);
  return row;
};

function renderProfile(data) {
  const box = root();
  loginMode = null;
  box.replaceChildren();

  const name = (data.me && data.me.user) || "";
  const profile = el("div", "me-profile");
  const avatar = el("div", "me-avatar", (name[0] || "·").toUpperCase());
  avatar.setAttribute("aria-hidden", "true");
  const pid = el("span", "me-profile__id");
  pid.append(
    el("b", null, name),
    el("i", null, "你的简历、方向和投过的岗位都在这里。"),
  );
  profile.append(avatar, pid);
  box.append(profile);

  const s = data.summary || {};
  const targets = (s.target || []).join("、");
  const huntGroup = el("div", "me-group");
  huntGroup.append(
    statRow(targets || "还没有方向", s.target_base || "去岗位页选一个方向"),
    statRow(s.resume_latest || "还没有简历",
      [s.resume_verdict, s.resume_updated].filter(Boolean).join(" · ") || "上传简历后自动生成"),
    statRow(`${s.applications || 0} 份`, "投过的岗位"),
  );
  box.append(el("p", "me-label", "我的求职"), huntGroup);

  const usageGroup = el("div", "me-group");
  const rows = Object.entries(data.usage || {}).sort((a, b) => (b[1].input + b[1].output) - (a[1].input + a[1].output));
  if (!rows.length) {
    usageGroup.append(statRow("还没有记录", "开始对话后会显示调用用量"));
  } else {
    const total = rows.reduce((t, [, u]) => ({
      calls: t.calls + (u.calls || 0),
      input: t.input + (u.input || 0),
      output: t.output + (u.output || 0),
    }), { calls: 0, input: 0, output: 0 });
    const stat = el("div", "me-stat");
    for (const [k, v] of [["调用", `${total.calls} 次`], ["输入", fmt(total.input)], ["输出", fmt(total.output)]]) {
      const col = el("div", "me-stat__col");
      col.append(el("b", "me-stat__val", v), el("span", "me-stat__key", k));
      stat.append(col);
    }
    usageGroup.append(stat);
    const det = el("details", "me-breakdown");
    det.append(el("summary", "me-breakdown__sum", "按模型"));
    for (const [model, u] of rows) {
      det.append(statRow(model, `输入 ${fmt(u.input)} · 输出 ${fmt(u.output)} · ${u.calls} 次`));
    }
    usageGroup.append(det);
    usageGroup.append(el("p", "me-note", "输入为估算，输出按字数折。够看个大概。"));
  }
  box.append(el("p", "me-label", "用量"), usageGroup);

  const acctGroup = el("div", "me-group");
  const out = el("button", "me-row");
  out.type = "button";
  const text = el("span", "me-row__text");
  text.append(el("b", null, "退出登录"), el("i", null, "结束本设备的登录状态"));
  out.append(text);
  out.addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
    } finally {
      sessionStorage.removeItem("argus_after_login");
      location.reload();
    }
  });
  acctGroup.append(out);
  box.append(el("p", "me-label", "账号"), acctGroup);
}

// 登录状态变了就通知外面（app.js 拿它守门：没登录只放行首页）。
let onAuth = () => {};
export const onAuthChange = (fn) => { onAuth = fn; };

export async function loadMe() {
  try {
    const data = await apiJson("/api/me");
    renderProfile(data);
    onAuth(true);
  } catch (e) {
    if (e.status === 401) {
      renderLogin(e.detail === "没登录" ? "" : (e.detail || e.message || ""));
      onAuth(false);
    } else {
      const retry = el("button", "meform__alt", "重试");
      retry.type = "button";
      retry.addEventListener("click", loadMe);
      root().replaceChildren(el("p", "meform__note", e.message || "加载失败，请刷新"), retry);
    }
  }
  return root();
}
