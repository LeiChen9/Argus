/* Resume 页：列表 → 详情（/resume/<career_id>），以及详情里那份亲手改的表单。
   路由写法照 job.js。

   **这页不挂 AI 的评语。** 评语是 Argus 在 Chat 里说的话，已经说过了；这里只放
   用户自己那份文件。只读件（Chat 卡片、Career 软链）和索引在 resume.js。

   卡片平时是**只读**的，右上角一个 Edit 图标；点开才变成输入框，改完点提交。
   请求只在提交那一刻发——「改完了提交」是条清楚的边界，不会像自动保存那样
   存进去一半、回头又当成另一次编辑。

   字段自带它改的是哪个 JSON Pointer（data-path），所以整页只挂一个 input
   委托，不用给每个输入框绑一遍。ops 攒到提交时才发，连改三个字段算一次改动。 */

import { el } from "./dom.js";
import { go, back as navBack, onLeave, routeId } from "./nav.js";
import { loadIndex, work, verdictTag } from "./resume.js";
import { api, errNote } from "./api.js";

const clone = (v) => (globalThis.structuredClone ? structuredClone(v) : JSON.parse(JSON.stringify(v)));
const list = document.getElementById("resume-list");

const row = (entry) => {
  const box = el("button", "rrow");
  box.type = "button";
  const head = el("div", "rrow__head");
  head.append(
    el("span", "rrow__name", entry.career_name ?? entry.career_id ?? ""),
    el("span", "rrow__at", entry.updated_at ?? ""),
  );
  box.append(head);
  // 诊断结论和改动次数都标在这里——结果要能回访，不用回对话里翻。
  const bits = [];
  if (entry.verdict || entry.one_line) bits.push([entry.verdict, entry.one_line].filter(Boolean).join(" · "));
  if (entry.edits_count) bits.push(`改过 ${entry.edits_count} 次`);
  if (bits.length) box.append(el("p", "rrow__sub", bits.join(" · ")));
  box.addEventListener("click", () => {
    openResume(entry.career_id, true);
  });
  return box;
};

const note = (node) => list.replaceChildren(typeof node === "string" ? el("p", "placeholder__note", node) : node);

export const loadResume = () =>
  loadIndex().then((rows) => {
    if (!rows) return note("还没有简历。在对话里说明想投的方向，就会开始梳理你的经历");
    list.replaceChildren(...rows.map(row));
  }).catch((e) => note(errNote(e, "取简历")));

/* ── 详情：用户亲手改 ────────────────────────────────────────────────────────
   卡片平时是**只读**的，右上角一个 Edit 图标；点开才变成输入框，改完点提交。
   请求只在提交那一刻发——「改完了提交」是条清楚的边界，不会像自动保存那样
   存进去一半、回头又当成另一次编辑。

   字段自带它改的是哪个 JSON Pointer（data-path），所以整页只挂一个 input
   委托，不用给每个输入框绑一遍。ops 攒到提交时才发，连改三个字段算一次改动。 */

let currentId = "";
let state = null;      // 最近一次从服务器拿到的简历。**只有提交成功才更新**——
let editing = null;    //   取消时靠它把没提交的改动还原回去
const ops = new Map(); // path -> op，同一字段反复改只留最后一次
let view = null;       // state + 待提交 ops 的本地投影，页面只画它
let chain = Promise.resolve();   // 串行：apply_patch 按下标算，两批并发会打错位置
let seq = 0;           // add 的 path 恒为 `-`，得另给一个不撞的 key

const status = el("p", "redit__status");
const say = (text, bad = false) => {
  status.textContent = text;
  status.classList.toggle("is-bad", bad);
};

// 图标是写死的 markup，innerHTML 只用来装它（与 cards.js 一个做法）；
// 简历里的文字一律走 textContent。
const ICON_EDIT =
  '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
  '<path d="M4 19.9h3.7L19 8.6a2.06 2.06 0 0 0-2.9-2.9L4.9 16.2l-.9 3.7Z" ' +
  'stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"/>' +
  '<path d="m14.9 7.1 3 3" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>';

const ICON_TRASH =
  '<svg viewBox="0 0 24 24" fill="none" aria-hidden="true">' +
  '<path d="M4.5 7h15M9.5 7V5.6A1.6 1.6 0 0 1 11.1 4h1.8a1.6 1.6 0 0 1 1.6 1.6V7' +
  'M6.8 7l.7 11.3A2 2 0 0 0 9.5 20.1h5a2 2 0 0 0 2-1.8L17.2 7" ' +
  'stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';

const icon = (svg, label, onClick, cls = "redit__ib") => {
  const b = el("button", cls);
  b.type = "button";
  b.title = label;
  b.setAttribute("aria-label", label);
  b.innerHTML = svg;
  b.addEventListener("click", onClick);
  return b;
};

// 上下移。靠边就 disabled 而不是不渲染——按钮凭空消失会让整排往左抽一下。
const mover = (path, i, n) => {
  const mk = (arrow, to, label) => {
    const b = icon(arrow, label, () => push({ op: "move", path: `${path}/${i}`, to }), "redit__ib is-move");
    b.disabled = to < 0 || to >= n;
    return b;
  };
  return [mk("↑", i - 1, "往上挪一个"), mk("↓", i + 1, "往下挪一个")];
};

// 产物以「可复制的文本」离开，绕开格式问题（见 docs/ux_flow.md）。
const copyText = async (text) => {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true; }
  } catch {}
  try {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand("copy"); ta.remove();
    return ok;
  } catch { return false; }
};

const copyBtn = (label, getText) => {
  const b = el("button", "intent__chip redit__copy", label);
  b.type = "button";
  b.addEventListener("click", async () => {
    const ok = await copyText(getText());
    const old = b.textContent;
    b.textContent = ok ? "已复制" : "复制失败";
    setTimeout(() => { b.textContent = old; }, 1200);
  });
  return b;
};

const workText = (w) => {
  const lines = [[w.company, w.role].filter(Boolean).join(" · ")];
  const span = [w.start_date, w.end_date].filter(Boolean).join("–");
  if (span) lines.push(span);
  for (const p of w.projects ?? []) lines.push(`- ${[p.name, p.description].filter(Boolean).join("：")}`);
  return lines.join("\n");
};

const resumeText = (doc) => {
  const lines = [doc.career_name || "简历", ""];
  for (const w of doc.work_history ?? []) lines.push(workText(w), "");
  const skills = doc.skills ?? [];
  if (skills.length) lines.push(`技能：${skills.join("、")}`);
  for (const e of doc.education ?? []) {
    const bits = [e.university, e.degree, e.major].filter(Boolean).join(" ");
    const span = [e.start_date, e.end_date].filter(Boolean).join("–");
    lines.push(`教育：${[bits, span].filter(Boolean).join(" ")}`);
  }
  return lines.join("\n").trim();
};

// 逐字复刻后端 utils.py 的 apply_patch：op 按序作用在同一份深拷贝上，
// add 无视末段永远 append，set/remove 按下标。语义不一致的话页面会显示一个
// 服务端根本不会存的结果。
const applyLocal = (doc, op) => {
  const tokens = op.path.split("/").filter(Boolean);
  let node = doc;
  for (const t of tokens.slice(0, -1)) node = Array.isArray(node) ? node[Number(t)] : node[t];
  const last = tokens[tokens.length - 1];
  const at = Array.isArray(node) ? Number(last) : last;
  if (op.op === "add") node.push(op.value);
  else if (op.op === "set") node[at] = op.value;
  else if (op.op === "move") { const [n] = node.splice(at, 1); node.splice(op.to, 0, n); }
  else node.splice(at, 1);
};

const push = (op) => {
  ops.set(`#${seq++}`, op);
  applyLocal(view, op);
  paint();
};

const post = async (id, batch) => {
  try {
    const res = await api(`/api/resumes/${encodeURIComponent(id)}/edits`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ops: batch, reason: `手改 ${batch.length} 处` }),
    });
    if (!res.ok) {
      const doc = await res.json().catch(() => ({}));
      say(`没存上：${doc.detail || res.status}`, true);
      return null;
    }
    say("");
    return await res.json();
  } catch (e) {
    say(`没存上：${e.message || e}`, true);
    return null;
  }
};

const flush = () => {
  const batch = [...ops.values()];
  // 目标 id 在入队那一刻就钉住：攒到提交时人可能已经点进另一份简历了。
  const id = currentId;
  ops.clear();
  if (!batch.length) return Promise.resolve(null);
  chain = chain.catch(() => null).then(async () => {
    const doc = await post(id, batch).catch(() => null);
    if (doc && id === currentId) state = doc;
    // ops 在 POST 之前就清了。存上就接着新真相画，没存上就退回旧真相——
    // 页面从此看到的和服务器上的永远是同一份。
    view = clone(state);
    return doc;
  });
  return chain;
};

const paint = () => {
  if (view) render(view);
};

const submit = async () => {
  await flush();
  editing = null;
  paint();
};

// 取消 = 这一块没提交过的改动全不要了。state 还是上次从服务器拿的那份，
// 重画一遍就回去了。
const cancel = () => {
  ops.clear();
  view = clone(state);
  editing = null;
  paint();
};

// 同时只改一块。换块之前把手上这批先交了——静默丢掉用户刚敲的字最难受。
const beginEdit = async (key) => {
  if (editing === key) return;
  if (editing) await flush();
  editing = key;
  paint();
};

const field = (path, value, cls, long = false) => {
  const node = document.createElement(long ? "textarea" : "input");
  if (!long) node.type = "text";
  node.className = cls;
  if (long) node.rows = 3;   // 描述是好几句话，input 装不下会截断成一行
  node.value = value ?? "";
  node.dataset.path = path;
  return node;
};

// 先 auto 再读 scrollHeight：不置 auto 只能越打越高，收不回来。
const fit = (node) => {
  node.style.height = "auto";
  node.style.height = `${node.scrollHeight}px`;
};

const onInput = (e) => {
  const path = e.target?.dataset?.path;
  if (!path) return;
  const op = { op: "set", path, value: e.target.value };
  ops.set(path, op);
  applyLocal(view, op);
  if (e.target.classList.contains("redit__skill__in")) e.target.size = Math.max(4, vw(e.target.value) + 1);
  // 不重绘：每敲一个字 paint 一次会把焦点和光标位置冲掉。
  if (e.target.tagName === "TEXTAREA") fit(e.target);
};

const add = (label, op) => {
  const b = el("button", "redit__add", label);
  b.type = "button";
  b.addEventListener("click", () => push(op));
  return b;
};

// 「删掉整段经历」要二次确认。这一个 tap 抹掉的是几年经历，不是一行字。
const drop = (label, op) => {
  const b = el("button", "redit__drop");
  b.type = "button";
  b.innerHTML = ICON_TRASH + `<span></span>`;
  b.querySelector("span").textContent = label;
  b.addEventListener("click", () => {
    if (b.dataset.arm) {
      push(op);
      return;
    }
    b.dataset.arm = "1";
    b.querySelector("span").textContent = `真的删？再点一次`;
    setTimeout(() => {
      if (b.dataset.arm) {
        delete b.dataset.arm;
        b.querySelector("span").textContent = label;
      }
    }, 3000);
  });
  return b;
};

// 卡片右上角：平时一个 Edit 图标，正在改就换成 取消 / 提交。
const bar = (key) => {
  const box = el("div", "redit__bar");
  if (editing !== key) {
    box.append(icon(ICON_EDIT, "改这段", () => beginEdit(key)));
    return box;
  }
  const no = el("button", "redit__txt", "取消");
  no.type = "button";
  no.addEventListener("click", cancel);
  const yes = el("button", "redit__ok", "提交");
  yes.type = "button";
  yes.addEventListener("click", submit);
  box.append(no, yes);
  return box;
};

const project = (p, wi, pi, pn) => {
  const box = el("div", "redit__proj");
  const tools = el("div", "redit__ibrow");
  tools.append(
    ...mover(`/work_history/${wi}/projects`, pi, pn),
    icon(ICON_TRASH, "删掉这个项目",
      () => push({ op: "remove", path: `/work_history/${wi}/projects/${pi}` }),
      "redit__ib is-trash"),
  );
  box.append(
    field(`/work_history/${wi}/projects/${pi}/name`, p.name, "redit__name"),
    field(`/work_history/${wi}/projects/${pi}/description`, p.description, "redit__area", true),
    tools,
  );
  return box;
};

const experience = (w, wi) => {
  const key = `work${wi}`;
  const box = el("section", "redit__work");
  box.dataset.work = String(wi);
  box.append(bar(key));
  if (editing !== key) {
    box.append(work(w));   // 只读那套，Chat 卡片同款
    box.append(copyBtn("复制这段", () => workText(w)));
    return box;
  }
  box.append(
    field(`/work_history/${wi}/company`, w.company, "redit__co"),
    field(`/work_history/${wi}/role`, w.role, "redit__role"),
    field(`/work_history/${wi}/start_date`, w.start_date, "redit__date"),
    field(`/work_history/${wi}/end_date`, w.end_date, "redit__date"),
  );
  const projs = w.projects ?? [];
  projs.forEach((p, pi) => box.append(project(p, wi, pi, projs.length)));
  box.append(add("＋ 项目", {
    op: "add",
    path: `/work_history/${wi}/projects/-`,
    value: { name: "", description: "" },
  }));
  box.append(drop("删掉整段经历", { op: "remove", path: `/work_history/${wi}` }));
  return box;
};

// input 的 size 是按「0」的宽度算的，中日韩字符约等于两个 0。不换算的话
// 「数据建模」会被塞进 4 字符宽的框里，文字在里面横向滚动。
const vw = (s) => [...s].reduce((n, c) => n + (c.charCodeAt(0) > 0x2e80 ? 2 : 1), 0);

const skills = (list) => {
  const key = "skills";
  const box = el("section", "redit__sect");
  box.dataset.sect = "skills";
  const head = el("div", "redit__bar");
  head.append(el("h3", "redit__h", "技能"), bar(key));
  box.append(head);

  const chips = el("div", "redit__chips");
  list.forEach((s, i) => {
    const chip = el("span", `redit__skill${editing === key ? "" : " is-plain"}`);
    if (editing === key) {
      const text = field(`/skills/${i}`, s, "redit__skill__in");
      text.size = Math.max(4, vw(s) + 1);
      chip.append(text, ...mover("/skills", i, list.length), icon(ICON_TRASH, `删掉 ${s}`,
        () => push({ op: "remove", path: `/skills/${i}` }), "redit__ib is-trash is-mini"));
    } else {
      chip.append(el("i", null, s));
    }
    chips.append(chip);
  });

  if (editing === key) {
    const entry = el("input", "redit__addskill");
    entry.type = "text";
    entry.placeholder = "加一项，回车";
    entry.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      const text = entry.value.trim();
      if (!text) return;
      e.preventDefault();
      entry.value = "";
      push({ op: "add", path: "/skills/-", value: text });
    });
    chips.append(entry);
  }
  box.append(chips);
  return box;
};

const education = (list) => {
  const key = "edu";
  const box = el("section", "redit__sect");
  box.dataset.sect = "education";
  const head = el("div", "redit__bar");
  head.append(el("h3", "redit__h", "教育"), bar(key));
  box.append(head);

  list.forEach((e, i) => {
    if (editing !== key) {
      const bits = [e.university, e.degree, e.major].filter(Boolean);
      const span = [e.start_date, e.end_date].filter(Boolean).join("–");
      box.append(el("p", "redit__eduline", [...bits, span].filter(Boolean).join(" · ")));
      return;
    }
    const row = el("div", "redit__edu");
    row.append(
      field(`/education/${i}/university`, e.university, "redit__co"),
      field(`/education/${i}/degree`, e.degree, "redit__date"),
      field(`/education/${i}/major`, e.major, "redit__date"),
      icon(ICON_TRASH, "删掉这段教育",
        () => push({ op: "remove", path: `/education/${i}` }), "redit__ib is-trash"),
    );
    box.append(row);
  });

  if (editing === key) {
    box.append(add("＋ 教育", {
      op: "add",
      path: "/education/-",
      value: { university: "", degree: "", major: "", start_date: "", end_date: "" },
    }));
  }
  return box;
};

const diagnosis = (review) => {
  const r = review || {};
  const gaps = r.needs_mining || [];
  if (!r.verdict && !r.one_line && !gaps.length) return null;
  const box = el("section", "redit__sect rdiag");
  const bar = el("div", "redit__bar");
  bar.append(el("h3", "redit__h", "诊断"));
  if (r.at) bar.append(el("span", "rcard__at", r.at));
  box.append(bar);
  const v = el("div", "rcard__verdict");
  v.append(verdictTag(r.verdict), el("p", "rcard__line", r.one_line || ""));
  box.append(v);
  if (gaps.length) {
    box.append(el("p", "rcard__progress", `还可以补充 ${gaps.length} 处`));
    const ul = el("ul", "rcard__gaps");
    gaps.forEach((g) => ul.append(el("li", "", [g.capability, g.ask].filter(Boolean).join(" —— "))));
    box.append(ul);
  }
  return box;
};

const render = (doc) => {
  currentId = doc.career_id || currentId;
  document.getElementById("resume-htitle").textContent = doc.career_name ?? "简历";
  const kids = (doc.work_history ?? []).map(experience);
  kids.push(add("＋ 一段经历", {
    op: "add",
    path: "/work_history/-",
    value: { company: "", role: "", start_date: "", end_date: "", projects: [] },
  }));
  kids.push(skills(doc.skills ?? []), education(doc.education ?? []), status);
  const host = document.getElementById("resume-body");
  const diag = diagnosis(doc.review);
  host.replaceChildren(copyBtn("复制全文", () => resumeText(doc)), ...(diag ? [diag] : []), ...kids);
  // 节点 detached 时量 scrollHeight 得 0，只能插进去之后再 fit。
  for (const node of host.querySelectorAll(".redit__area")) fit(node);
  host.oninput = onInput;
  say("");
};

let shown = "";
// 从 ?focus=<JSON Pointer> 定位到简历里的某一段并闪一下。
const focusFromUrl = () => {
  const path = new URLSearchParams(location.search).get("focus") || "";
  if (!path) return;
  const tokens = path.split("/").filter(Boolean);
  let node = null;
  if (tokens[0] === "work_history") node = document.querySelector(`.redit__work[data-work="${tokens[1]}"]`);
  else if (tokens[0] === "skills") node = document.querySelector('[data-sect="skills"]');
  else if (tokens[0] === "education") node = document.querySelector('[data-sect="education"]');
  if (!node) return;
  requestAnimationFrame(() => {
    node.scrollIntoView({ block: "center" });
    node.classList.add("is-focus");
    setTimeout(() => node.classList.remove("is-focus"), 2200);
  });
};

const show = async (id) => {
  if (!id || shown === id) return;
  // 上一份还没提交的改动要先走完再换人，否则会落到刚打开的那份简历头上。
  if (editing) await flush();
  const doc = await api(`/api/resumes/${encodeURIComponent(id)}`)
    .then((r) => (r.ok ? r.json() : null))
    .catch(() => null);
  // 简历可能刚被删掉，或用户已经离开详情页：留在原地，别开一个空页
  if (!doc || routeId() !== id) return;
  shown = id;
  editing = null;
  state = doc;
  view = clone(doc);
  render(view);
  go("resumedit");
  focusFromUrl();
};

// 站内点击列表行：压一条历史再渲染，返回键/iPhone 侧滑才对得上。
export const openResume = (id, push = false, focus = "") => {
  if (!id) return;
  if (push) {
    const url = `/resume/${encodeURIComponent(id)}` + (focus ? `?focus=${encodeURIComponent(focus)}` : "");
    history.pushState({ view: "resumedit" }, "", url);
  }
  show(id);
};

// 离开简历详情（点 logo、后退、换页）时把没提交的改动发出去并清状态。
onLeave("resumedit", () => {
  if (editing) flush();
  editing = null;
  ops.clear();
  shown = "";
});

const close = () => navBack();

export const initResumeDetail = () => {
  // 关标签页 / 切到后台：还在编辑态、没点提交的那批赶紧发出去，否则敲的字白敲。
  // 点了「取消」的话 ops 是空的，这道保险自然什么都不做。
  addEventListener("pagehide", () => { if (editing) flush(); });
  document.getElementById("resume-back").addEventListener("click", () => {
    // 从站内列表进来的：交给浏览器历史，iPhone 侧滑返回才对得上。
    if (history.state?.view === "resumedit") history.back();
    else close();
  });
};