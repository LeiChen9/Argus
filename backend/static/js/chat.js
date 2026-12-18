import { jobCards } from "./cards.js";
import { resumeCard, suggestionCard } from "./resume.js";
import { go, navigate } from "./nav.js";
import { api, readJson } from "./api.js";

// 当前会话 id 存 localStorage。列表不从这里来——列表是 R2 上真实存在的
// 会话（发过第一条消息才有），这里只记「正在看哪个」。空会话不落 R2。
const saveSid = (v) => { try { localStorage.setItem("argus_sid", v); } catch {} };
const uuid = () => crypto.randomUUID ? crypto.randomUUID() : ([1e7] + -1e3 + -4e3 + -8e3 + -1e11).replace(/[018]/g, (c) => (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16));
const storedSid = () => {
  try {
    let v = localStorage.getItem("argus_sid");
    if (!v) { v = uuid(); saveSid(v); }
    return v;
  } catch {
    return uuid();
  }
};
let sid = storedSid();
const msgs = document.getElementById("msgs");
const form = document.getElementById("composer");
const input = document.getElementById("input");
const file = document.getElementById("file");
const attach = document.getElementById("attach");
const chip = document.getElementById("chip");
const send = document.getElementById("send");
const chatEmpty = document.getElementById("chat-empty");
const startersEl = document.getElementById("chat-starters");

// ── 会话侧栏 ──
const app = document.querySelector(".app");
const sideList = document.getElementById("side-list");

// ── 一轮的进行状态 ──
// busy：有一轮在跑（决定了发送键是箭头还是方块）。
// awaiting：用户那句话已经发出、**还没等到回答**——只有这个窗口里那条气泡
//          才可以点开改。「AI 已经回答过」就不给改：那种情况要去改会话历史，
//          代价和收益不成比例，用户要改就重新开一轮。
let busy = false;
let awaiting = false;
// 用户是否主动按了停止。用来在收尾时区分「这一轮被取消了」和「它自己答完了」——
// 被取消的那一句仍然该可改（AI 还没回答），答完的就不给了。
let stoppedByUser = false;
let controller = null;
let lastUserNode = null;
// 捞回复的代际号：每轮发送 +1。被新一轮打败的 recoverReply 循环在此处自杀，
// 否则它 2 分钟窗口内会把「原文相同的重发」刚落盘的同一回合捞回来渲染第二份
// （线上 2026-10-21 实录：一模一样的回复出两遍，R2 只有一对）。
let recoverGen = 0;
let roundGen = 0;
let historyGen = 0;
// 母版是否已有内容：重传会整份替换母版，已建的方向简历不受影响。有内容就先确认。
let hasMaster = false;

// 空对话时显示问候与起步提示；有任意消息就只显示消息列表。
const syncEmpty = () => {
  if (!chatEmpty) return;
  const has = msgs.children.length > 0;
  chatEmpty.hidden = has;
  msgs.hidden = !has;
};
if (chatEmpty) {
  new MutationObserver(syncEmpty).observe(msgs, { childList: true });
  syncEmpty();
}

const setBusy = (on) => {
  busy = on;
  send.classList.toggle("icon-btn--busy", on);
  send.setAttribute("aria-label", on ? "停止生成" : "发送");
  if (on) controller = new AbortController();
};

const stop = () => {
  controller?.abort();
  recoverGen++;
  stoppedByUser = true;
  // awaiting 保持 true：停下来就等于「AI 还没回答」，那句话仍然该能改。
  setBusy(false);
  markEditable();
  // 「已停止」的记号落在最后一个 Argus 气泡上。模型还在想的时候只有打字气泡，
  // 那就直接收掉——说「已停止」不如什么都不说，反正用户那句话还摆着、能改。
  const lastThem = msgs.querySelector(".msg--them:last-of-type");
  if (lastThem?.querySelector(".typing")) lastThem.remove();
  else if (lastThem) lastThem.classList.add("msg--stopped");
};

// 返回 node：showTyping() 靠它拿回挂载后的节点，之后才能 pending.remove()
const show = (node) => {
  msgs.appendChild(node);
  msgs.scrollTop = msgs.scrollHeight;
  syncEmpty();
  return node;
};

// 流式过程中那个正在长大的气泡：停止时要给它留个「已停止」的记号。
let pendingBubble = null;

const row = (who, text, bubble, raw = false) => {
  const el = document.createElement("div");
  el.className = `msg msg--${who}`;
  bubble ??= document.createElement("p");
  if (!raw) bubble.classList.add("bubble");
  if (text !== null) bubble.textContent = text;
  el.appendChild(bubble);
  return el;
};

// Argus 的回复是后端渲染好的 markdown HTML。div 而非 p：回复里有 h3/ul/hr
// 等块级元素，放进 p 会被浏览器拆散、DOM 结构坏掉。
// 只给这个函数用 innerHTML —— 用户自己的消息和错误文案仍走 row() 的 textContent。
const showReply = (html) => {
  const bubble = document.createElement("div");
  bubble.className = "bubble md";
  bubble.innerHTML = html;
  show(row("them", null, bubble));
};

// 刷新后把整段对话重建出来。会话在 R2（按 sid），刷新只是丢了界面。
// 只重建气泡：简历卡等派生 UI 不回滚，重进 Resume 页自会拉到当前版。
const restoreHistory = async () => {
  const gen = ++historyGen;
  try {
    const res = await api("/api/chat/messages", { headers: { "X-Session-Id": sid } });
    if (!res.ok) return;
    const { messages } = await res.json();
    if (gen !== historyGen || !Array.isArray(messages)) return;
    for (const m of messages) {
      if (m.role === "user") show(row("me", m.content));
      else showReply(m.html);
    }
  } catch {}
};

// 等待 LLM 时 Argus 先"打字"：一个 them 气泡，里面三点跳。
const showTyping = () => {
  const bubble = document.createElement("p");
  bubble.className = "bubble typing";
  bubble.append(...[0, 1, 2].map(() => document.createElement("i")));
  return show(row("them", null, bubble));
};

// 简历卡是**一个槽位**，每轮返回的简历覆盖上一版，不是每轮追加一张新卡。
// 简历是同一份东西的迭代，并排摆一堆只会让人分不清哪版是现在的。
let resumeNode = null;

const showResume = (data) => {
  const card = resumeCard(data);
  if (resumeNode) resumeNode.replaceWith(card);
  else show(card);
  resumeNode = card;
  msgs.scrollTop = msgs.scrollHeight;
};

const clearResume = () => {
  resumeNode?.remove();
  resumeNode = null;
};

// 阶段给的"下一步"：只出现在"该去别的 tab"时。点击像点 tab 一样跳过去。
const showActions = (actions) => {
  const bar = document.createElement("div");
  bar.className = "chat-actions";
  for (const a of actions) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "intent__chip";
    b.textContent = a.label;
    b.addEventListener("click", () => navigate(a.view));
    bar.append(b);
  }
  msgs.appendChild(bar);
  msgs.scrollTop = msgs.scrollHeight;
};

// 上传后的即时诊断卡：一屏"它懂我"。数据来自 init 响应的 diagnosis（见 persona.diagnose）。
// 样式复用 .jobs-guide，零新增 CSS；文本一律 textContent。
const diagnosisCard = (d) => {
  const mk = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const sec = mk("section", "jobs-guide");
  const head = mk("header", "jobs-guide__head");
  head.append(mk("h2", "jobs-guide__title", "简历诊断"), mk("p", "jobs-guide__sub", d.read || ""));
  sec.append(head);
  const rows = [
    ...(d.strengths || []).map((s) => ["最强信号", s]),
    ...(d.gaps || []).map((s) => ["主要空白", s]),
  ];
  if (rows.length) {
    const group = mk("div", "jobs-guide__group");
    for (const [label, text] of rows) {
      const body = mk("div", "jobs-guide__body");
      body.append(mk("b", null, label), mk("p", null, text));
      const r = mk("div", "jobs-guide__row");
      r.append(body);
      group.append(r);
    }
    sec.append(group);
  }
  if (d.first) sec.append(mk("p", "jobs-guide__note", `建议先看：${d.first}`));
  return sec;
};

// ── 会话侧栏 ──
// 侧栏列的是 R2 上真实存在的会话；空会话（没发过消息）不在这里。当前看哪个由
// localStorage 的 sid 决定，点一条就切过去把历史重建成气泡。
const TRASH_SVG = '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">'
  + '<path d="M4.5 7h15M9.5 7V5.6A1.6 1.6 0 0 1 11.1 4h1.8a1.6 1.6 0 0 1 1.6 1.6V7M6.8 7l.7 11.3A2 2 0 0 0 9.5 20.1h5a2 2 0 0 0 2-1.8L17.2 7" '
  + 'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

const openSide = () => app.classList.add("side-open");
const closeSide = () => app.classList.remove("side-open");
const closeSideOnPhone = () => { if (!matchMedia("(min-width: 768px)").matches) closeSide(); };
const toggleSide = () => app.classList.toggle("side-open");

const timeAgo = (ts) => {
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  if (s < 86400 * 30) return `${Math.floor(s / 86400)} 天前`;
  return new Date(ts * 1000).toLocaleDateString();
};

const renderSessions = (list) => {
  sideList.replaceChildren();
  if (!list.length) {
    const p = document.createElement("p");
    p.className = "side__empty";
    p.textContent = "还没有对话";
    sideList.appendChild(p);
    return;
  }
  for (const s of list) {
    if (pendingDeletes.has(s.sid)) continue;
    const item = document.createElement("div");
    item.className = "side__item" + (s.sid === sid ? " is-current" : "");
    item.dataset.sid = s.sid;
    const label = document.createElement("button");
    label.type = "button";
    label.className = "side__label";
    label.textContent = s.title;
    label.title = s.title;
    label.addEventListener("click", () => switchSession(s.sid));
    const time = document.createElement("span");
    time.className = "side__time";
    time.textContent = timeAgo(s.updated_at);
    const del = document.createElement("button");
    del.type = "button";
    del.className = "side__del";
    del.setAttribute("aria-label", "删除会话");
    del.innerHTML = TRASH_SVG;
    del.addEventListener("click", (e) => { e.stopPropagation(); deleteSession(s.sid); });
    item.append(label, time, del);
    sideList.appendChild(item);
  }
};

const loadSessions = async () => {
  try {
    const res = await api("/api/chat/sessions");
    if (!res.ok) return;
    const { sessions } = await res.json();
    if (Array.isArray(sessions)) renderSessions(sessions);
  } catch {}
};

// 切会话：换 sid、清界面、按新 sid 重建历史。简历卡是派生 UI，一起收掉。
const abortTurn = () => {
  controller?.abort();
  controller = null;
  recoverGen++;
  roundGen++;
  historyGen++;
  setBusy(false);
  pendingBubble?.remove();
  pendingBubble = null;
  awaiting = false;
  stoppedByUser = false;
};

const switchSession = async (next) => {
  if (next !== sid) {
    abortTurn();
    sid = next;
    saveSid(sid);
    msgs.replaceChildren();
    lastUserNode = null;
    resumeNode = null;
    closeSideOnPhone();
    await restoreHistory();
    loadSessions();
  } else {
    closeSideOnPhone();
  }
};

// 新建会话：只把本地 sid 换成新的，界面上回到空白。R2 要等第一条消息才落。
// 不动列表（列表是 R2 的真实记录，没变化），只把高亮收掉——省一次慢请求。
const resetToBlank = () => {
  abortTurn();
  sid = uuid();
  saveSid(sid);
  msgs.replaceChildren();
  lastUserNode = null;
  resumeNode = null;
  for (const el of sideList.querySelectorAll(".side__item.is-current")) el.classList.remove("is-current");
  closeSideOnPhone();
};

const newSession = resetToBlank;

// ── 删除：乐观移除 + 可撤销 ──
// 点垃圾桶立刻从列表移除（不等后端），真正的 R2 删除延后 UNDO_MS，期间可撤销。
// 这样既有即时反馈、又不误删——后端这个 Worker 每请求都要付 pyodide 冷启动 +
// 全量 _refresh，等它返回再更新界面会像是卡死。
const UNDO_MS = 5000;
const pendingDeletes = new Map();  // sid → { timer, wasCurrent }

const commitDelete = async (target) => {
  try {
    await api("/api/chat/delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sid: target }),
    });
    loadSessions();
  } catch {
    showToast("删除失败，请重试", null);
    loadSessions();  // 后端没删成，把列表拉回来对齐
  }
};

const deleteSession = (target) => {
  const row = sideList.querySelector(`.side__item[data-sid="${CSS.escape(target)}"]`);
  row?.remove();
  const wasCurrent = target === sid;
  if (wasCurrent) resetToBlank();
  const timer = setTimeout(() => { pendingDeletes.delete(target); commitDelete(target); }, UNDO_MS);
  pendingDeletes.set(target, { timer, wasCurrent });
  showToast("已删除", () => undoDelete(target));
};

const undoDelete = async (target) => {
  const info = pendingDeletes.get(target);
  if (!info) return;
  clearTimeout(info.timer);
  pendingDeletes.delete(target);
  hideToast();
  // 删的若是当前会话，删除时已切到空白——撤销要连 sid 和历史一起还回来。
  if (info.wasCurrent) {
    sid = target;
    saveSid(sid);
    msgs.replaceChildren();
    lastUserNode = null;
    resumeNode = null;
    await restoreHistory();
  }
  loadSessions();  // 把行放回列表（重拉最省事，标题/排序都对）
};

// 底部浮层提示。没有它用户点完删除不知道该不该等——现在秒消失 + 一句反馈。
let toastEl = null;
let toastTimer = 0;
const showToast = (text, onUndo) => {
  if (!toastEl) {
    toastEl = document.createElement("div");
    toastEl.className = "toast";
    document.body.appendChild(toastEl);
  }
  toastEl.replaceChildren();
  const span = document.createElement("span");
  span.textContent = text;
  toastEl.appendChild(span);
  if (onUndo) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast__undo";
    btn.textContent = "撤销";
    btn.addEventListener("click", onUndo);
    toastEl.appendChild(btn);
  }
  toastEl.classList.add("toast--show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(hideToast, UNDO_MS + 400);
};
const hideToast = () => toastEl?.classList.remove("toast--show");

// ── 改自己刚发出去、还没等到回答的那句 ──
// 只给最后一条用户气泡加可点样式：更早的都已经有回答了，改了也没地方生效。
const clearEditable = () => {
  const bubble = lastUserNode?.querySelector(".bubble");
  if (!bubble) return;
  bubble.classList.remove("bubble--editable");
  bubble.removeAttribute("title");
  bubble.onclick = null;
};

const markEditable = () => {
  if (!lastUserNode) return;
  const bubble = lastUserNode.querySelector(".bubble");
  if (!bubble) return;
  const editable = awaiting && !busy;
  bubble.classList.toggle("bubble--editable", editable);
  if (editable) {
    bubble.title = "点一下改这句";
    bubble.onclick = () => startEdit(bubble);
  } else {
    bubble.removeAttribute("title");
    bubble.onclick = null;
  }
};

const startEdit = (bubble) => {
  if (busy) return;
  const original = bubble.textContent;
  const box = document.createElement("textarea");
  box.className = "bubble--editbox";
  box.value = original;
  bubble.replaceWith(box);
  box.focus();
  box.setSelectionRange(box.value.length, box.value.length);

  const finish = async (commit) => {
    box.onblur = null;
    const text = box.value.trim();
    // 取消/空内容：当作没改过，把原样放回去
    if (!commit || !text || text === original) {
      const back = document.createElement("p");
      back.className = "bubble";
      back.textContent = original;
      box.replaceWith(back);
      markEditable();
      return;
    }
    const shown = document.createElement("p");
    shown.className = "bubble";
    shown.textContent = text;
    box.replaceWith(shown);
    // 重发前先撤掉服务端那一轮：连接虽然被掐了，Worker 往往照跑完存了盘，
    // 不撤的话会话里会留下「原句 + 完整回答 + 改后这句 + 新回答」四条自相矛盾的记录。
    try {
      await api("/api/chat/undo", { method: "POST", headers: { "X-Session-Id": sid } });
    } catch {}
    lastUserNode = shown.parentElement;
    awaiting = true;
    markEditable();
    await sendMessage(text);
  };

  box.onblur = () => finish(false);
  box.onkeydown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); finish(true); }
    if (e.key === "Escape") { e.preventDefault(); finish(false); }
  };
};

// 回首页交给顶部那个固定 logo（它压在所有页面上），聊天头部不再自带返回箭头。

// 侧栏开关。新建会话 = topbar 右上那颗加号；垃圾桶在每条会话行里，删除不确认。
document.getElementById("chat-new").addEventListener("click", newSession);
document.getElementById("chat-menu").addEventListener("click", toggleSide);
document.getElementById("side-close").addEventListener("click", closeSide);
document.getElementById("scrim").addEventListener("click", closeSide);

input.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.shiftKey) return;
  event.preventDefault();
  form.requestSubmit();
});

// 先 auto 再读 scrollHeight：不置 auto 只能越打越高，收不回来。
const fit = () => {
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight}px`;
};
input.addEventListener("input", fit);

// 请求被掐掉（切走 App、运营商断流）时，后端那一轮往往已经算完存盘了，丢的只是
// 送达。先把刚算完的那轮取回来，用户看到的还是答案而不是一句 Load failed。
// 要 user 原文对得上才认，否则捞到的是上一轮，宁可不显示。
// 重试窗口按最坏情况给足：实测跑满一轮要 90 秒以上，窗口短了等于没捞。
const recoverReply = async (sent, gen) => {
  for (let i = 0; i < 60; i++) {
    if (gen !== recoverGen) return false;   // 已有新一轮发送在跑，别再捞了
    try {
      const res = await api("/api/chat/history", { headers: { "X-Session-Id": sid } });
      const t = (await res.json()).turn;
      if (gen !== recoverGen) return false; // 落盘对上了也可能已是新一轮的回合
      if (t && t.user === sent && t.reply) { showReply(t.reply); return true; }
    } catch {}
    await new Promise((r) => setTimeout(r, 2000));
  }
  return false;
};

// 流式读 SSE。fetch 没有 EventSource 的便利（它只支持 GET），这里手工切帧。
// 帧之间用空行分隔；以 : 开头的是心跳注释行，直接跳过。
// 遇到 content: 事件即刻渲染到页面，遇到 reply: 事件即渲染为最终版并清掉内容块。
const readStream = async (res, pending) => {
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  let bubble = null;
  let raw = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let cut;
    while ((cut = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, cut);
      buf = buf.slice(cut + 2);
      const ev = frame.match(/^event: (.+)$/m)?.[1];
      if (!ev) continue;
      const data = JSON.parse(frame.match(/^data: (.*)$/m)?.[1] ?? "{}");
      if (ev === "error") {
        if (bubble) { bubble.closest(".msg")?.remove(); bubble = null; pendingBubble = null; raw = ""; }
        const e = new Error(data.detail);
        e.fromServer = true;
        throw e;
      }
      if (ev === "reset") {
        if (bubble) { bubble.closest(".msg")?.remove(); bubble = null; }
        pendingBubble = null;
        raw = "";
      } else if (ev === "content") {
        if (!bubble) {
          pending?.remove();
          bubble = document.createElement("p");
          bubble.className = "bubble";
          pendingBubble = show(row("them", null, bubble));
        }
        raw += data.content;
        bubble.textContent = raw;
        msgs.scrollTop = msgs.scrollHeight;
      } else if (ev === "reply") {
        pendingBubble = null;
        if (bubble) {
          const md = document.createElement("div");
          md.className = "bubble md";
          md.innerHTML = data.reply;
          bubble.replaceWith(md);
        } else { pending?.remove(); showReply(data.reply); }
        return data;
      }
    }
  }
  return null;
};

// 发一轮。抽成函数是因为「改完重发」要复用同一条路径——两条路径各自维护
// busy/awaiting 的话，迟早会漏掉一处状态。
const sendMessage = async (message, attachment = "") => {
  if (busy) return;
  const gen = ++roundGen;
  const recover = ++recoverGen;   // 打败之前任何一轮残留的 recoverReply
  stoppedByUser = false;
  clearEditable();
  const node = row("me", message);
  lastUserNode = show(node);
  awaiting = true;
  setBusy(true);
  markEditable();

  const pending = showTyping();
  try {
    const res = await api("/api/chat/stream", {
      method: "POST",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", "X-Session-Id": sid },
      body: JSON.stringify(attachment ? { message, attachment } : { message }),
    });
    if (!res.ok) throw new Error((await readJson(res)).detail || res.status);
    const data = await readStream(res, pending);
    if (!data) throw new Error("连接中断");
    if (data.jobs?.length) show(row("them", null, jobCards(data.jobs), true));
    if (data.suggestions?.length) {
      // 同一段经历/项目的多个字段合并成一张卡，避免并列一堆重复上下文的框。
      const groups = new Map();
      for (const s of data.suggestions) {
        const key = s.group || `${s.career_id}:${s.path}`;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(s);
      }
      for (const group of groups.values()) show(suggestionCard(group));
    }
    if (data.resume) showResume(data.resume);
    if (data.actions?.length) showActions(data.actions);
    loadSessions();  // 会话可能刚落 R2（首轮），刷新标题与时间
  } catch (err) {
    // 用户主动停止不算错误：一个 AbortError 直接静默，气泡上已经标了「已停止」。
    if (err.name === "AbortError") return;
    // 后端明确报错（如所有模型不可用）时它根本没存盘，轮询 2 分钟纯属白等，直接显示。
    // 只有连接被掐（无 error 事件）才去捞，捞不回来才报原始错误，别把真错误盖掉。
    const recovered = err.fromServer ? false : await recoverReply(message, recover);
    if (gen !== roundGen) return;
    if (err.fromServer || !recovered) show(row("them", `我说不了话：${err.message}`));
  } finally {
    pending.remove();
    if (gen !== roundGen) return;
    if (busy) setBusy(false);
    // 主动停掉的：awaiting 留着，用户那句话还能改；自己答完的：收回可编辑。
    if (!stoppedByUser) awaiting = false;
    markEditable();
  }
};

// 多张 JD 截图 → 客户端 OCR → 后端清洗合并/落库。返回 ingest 结果（含整理后的 jd）。
// 只负责识别与合并；怎么呈现由调用方决定（有文字就并进同一轮，没文字就给确认）。
const ocrIngest = async (files) => {
  const status = show(row("them", "准备识别…"));
  const bubble = status.querySelector(".bubble");
  try {
    const { imagesToText } = await import("./ocrimage.js");
    const texts = await imagesToText(files, (i, n) => {
      bubble.textContent = `识别截图 ${Math.min(i + 1, n)}/${n}…`;
    });
    bubble.textContent = "正在合并这几张…";
    const res = await api("/api/jd/ingest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ texts }),
    });
    const data = await readJson(res);
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  } finally {
    status.remove();
  }
};

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) { stop(); return; }   // 方块状态下这颗按钮是「停止」，不是「发送」

  const picked = [...file.files];
  const message = input.value.trim();
  // 图片 = JD 截图，一次可以多张
  const images = picked.filter((f) => f.type.startsWith("image/"));
  if (images.length) {
    file.value = "";
    chip.hidden = true;
    input.value = "";
    fit();
    try {
      const data = await ocrIngest(images);
      if (message) {
        // 图片 + 文字 = 一次提交：整理后的 JD 作为附件随这句话交给 agent，
        // 直接据此分析，不再单发一条没有 JD 的消息、也不再重复反问。
        await sendMessage(message, data.jd);
      } else {
        const note = data.coverage ? `（${data.coverage}）` : "";
        show(row("them", `收到 ${data.images} 张，拼成约 ${data.chars} 字的 JD，已记到 Jobs · 我的投递。${note}`));
      }
    } catch (err) {
      show(row("them", `JD 整理失败：${err.message || err}`));
    }
    return;
  }
  // 其余文件 = 简历：走简历上传解析，无视输入框文字
  const pickedFile = picked[0];
  if (pickedFile) {
    show(row("me", `上传简历：${pickedFile.name}`));
    file.value = "";
    chip.hidden = true;
    if (hasMaster && !confirm("已有母版简历，重新上传会整份替换（已建立的方向简历不受影响）。继续？")) {
      show(row("them", "已取消上传，母版简历保持不变。"));
      return;
    }
    const pending = showTyping();
    try {
      const isPdf = pickedFile.type === "application/pdf" || /\.pdf$/i.test(pickedFile.name);
      let res = null;
      if (isPdf) {
        const { extractPdfText } = await import("./pdftext.js");
        let text = "";
        try {
          text = await extractPdfText(pickedFile);
        } catch {
          text = "";
        }
        if (!text || text.length < 20) {
          show(row("them", "这份 PDF 没读出文字（可能是扫描件、损坏或加密）。换成文字版 PDF，或传 md/txt。"));
        } else {
          res = await api("/api/persona/init", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, filename: pickedFile.name }),
          });
        }
      } else {
        const body = new FormData();
        body.append("file", pickedFile);
        res = await api("/api/persona/init", { method: "POST", body });
      }
      if (res) {
        const data = await readJson(res);
        if (!res.ok) {
          show(row("them", `解析失败：${data.detail || res.status}`));
        } else if (data.diagnosis) {
          msgs.appendChild(diagnosisCard(data.diagnosis));
          msgs.scrollTop = msgs.scrollHeight;
        } else {
          const n_work = data.work_history?.length ?? 0;
          const n_skill = data.skills?.length ?? 0;
          const n_edu = data.education?.length ?? 0;
          show(row("them", `解析完成：${n_work} 段经历，${n_skill} 项技能，${n_edu} 段教育`));
        }
        if (res.ok) { hasMaster = true; renderStarters(true); }
      }
    } catch (err) {
      show(row("them", `解析失败：${err.message}`));
    } finally {
      pending.remove();
    }
    // 附件之外，输入框里的话也要照常发出去——之前这里直接 return，把文字吞了。
    if (message) {
      input.value = "";
      fit();
      await sendMessage(message);
    }
    return;
  }
  if (!message) return;
  input.value = "";
  fit();
  await sendMessage(message);
});

attach.addEventListener("click", () => file.click());

file.addEventListener("change", () => {
  const picked = [...file.files];
  chip.textContent = !picked.length ? "" : picked.length > 1 ? `待处理：${picked.length} 个文件` : `待处理：${picked[0].name}`;
  chip.hidden = !picked.length;
});

// 进站初始化：拉会话列表，再把当前 sid 的历史重建成气泡。由 app.js 在登录态
// 确认后调用——放在模块加载时做会在登录前撞 401，且登录后没人重试。
// 侧栏默认开合由 nav.js 按视图管（桌面进 chat 默认展开、手机默认收起）。
const STARTERS = [
  ["简历诊断", "帮我诊断一下我的简历"],
  ["分析一份 JD", "我有一份 JD 想投"],
  ["面试准备", "帮我准备面试"],
  ["补充经历", "帮我梳理还没写进简历的经历"],
];

const renderStarters = (hasResume) => {
  if (!startersEl) return;
  startersEl.replaceChildren();
  const items = hasResume
    ? STARTERS.map(([label, text]) => [label, () => sendMessage(text)])
    : [["上传简历", () => file.click()]];
  for (const [label, onClick] of items) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "chat-start";
    b.textContent = label;
    b.addEventListener("click", () => { if (!busy) onClick(); });
    startersEl.append(b);
  }
};

let started = false;
export const initChat = () => {
  if (started) return;
  started = true;
  loadSessions();
  restoreHistory();
  // 空状态里的起步提示按有没有简历给：没有就先「上传简历」，有就列常用任务。
  api("/api/persona")
    .then((res) => res.json())
    .then((data) => { hasMaster = (data.work_history?.length ?? 0) > 0; renderStarters(hasMaster); })
    .catch(() => { hasMaster = true; renderStarters(true); });
};

// 从别的页面（Jobs 的「我的投递」）带一句预填文本回 Chat。不自动发送——
// 用户按发送才真正发起，浏览记录不产生请求。
export const draft = (text) => {
  initChat();
  go("chat");
  input.value = text;
  fit();
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
};