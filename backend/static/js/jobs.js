/* Jobs 页：共享岗位池按求职意向过滤后的卡片；没意向时先给意向选择器。 */

import { jobCard } from "./cards.js";
import { draft } from "./chat.js";
import { api, apiJson, errNote, readJson } from "./api.js";

const meta = document.getElementById("jobs-meta");
const grid = document.getElementById("jobs-grid");
const seg = document.getElementById("jobs-seg");
const mine = document.getElementById("jobs-mine");

// 与 market 池的分类法对齐：方向名必须逐字相同，过滤才命中。
const DIRECTIONS = {
  "算法工程": ["推荐/搜索/广告", "CV/多模态", "语音/音频", "NLP/LLM", "运筹/决策", "自驾/机器人"],
  "数据科学": ["数据科学/实验建模", "机器学习工程/MLOps"],
  "分析": ["数据分析", "数据运营/增长分析", "商业分析/经营分析"],
  "AI 工程": ["AI 应用/大模型工程", "AI Infra/推理工程"],
};
const CITIES = ["不限", "上海", "杭州", "北京", "深圳", "成都", "南京", "无锡", "东莞"];

const mk = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
};

const chip = (text, on, onToggle) => {
  const b = mk("button", "intent__chip", text);
  b.type = "button";
  b.classList.toggle("is-on", on);
  b.setAttribute("aria-pressed", String(on));
  b.addEventListener("click", () => {
    const next = !b.classList.contains("is-on");
    b.classList.toggle("is-on", next);
    b.setAttribute("aria-pressed", String(next));
    onToggle(next);
  });
  return b;
};

const intentForm = (persona, onSaved) => {
  const selected = new Set(persona.target || []);
  let city = persona.target_base || "";
  const box = mk("section", "jobs-guide");
  const head = mk("header", "jobs-guide__head");
  head.append(
    mk("h2", "jobs-guide__title", "设置求职意向"),
    mk("p", "jobs-guide__sub", "选方向和城市，我们按意向从共享岗位池里筛。"),
  );

  const group = mk("div", "jobs-guide__group");
  for (const [family, dirs] of Object.entries(DIRECTIONS)) {
    const block = mk("div", "intent");
    block.append(mk("b", "intent__family", family));
    const wrap = mk("div", "intent__chips");
    dirs.forEach((d) => wrap.append(chip(d, selected.has(d), (on) => on ? selected.add(d) : selected.delete(d))));
    block.append(wrap);
    group.append(block);
  }

  const cityBlock = mk("div", "intent");
  cityBlock.append(mk("b", "intent__family", "城市"));
  const sel = mk("select", "intent__select");
  CITIES.forEach((c) => {
    const opt = mk("option", null, c);
    opt.value = c === "不限" ? "" : c;
    sel.append(opt);
  });
  sel.value = city;
  sel.addEventListener("change", () => { city = sel.value; });
  cityBlock.append(sel);
  group.append(cityBlock);

  const note = mk("p", "jobs-guide__note", "共享岗位池是快照，不一定实时在招；方向可多选。");
  const save = mk("button", "jobs-guide__row jobs-guide__row--action");
  save.type = "button";
  const body = mk("div", "jobs-guide__body");
  body.append(mk("b", null, "保存并查看岗位"), mk("p", null, "选好方向和城市后点这里。"));
  save.append(body, mk("span", "jobs-guide__chev", "›"));
  save.addEventListener("click", async () => {
    if (!selected.size) { note.textContent = "至少选一个方向。"; return; }
    save.disabled = true;
    try {
      await apiJson("/api/persona/targets", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target: [...selected], target_base: city, target_salary: persona.target_salary || "" }),
      });
      onSaved();
    } catch (e) {
      note.textContent = `保存失败：${e.detail || e.message || e}`;
      save.disabled = false;
    }
  });
  group.append(save);

  box.append(head, group, note);
  return box;
};

const emptyState = (persona, total) => {
  const box = mk("section", "jobs-guide");
  const head = mk("header", "jobs-guide__head");
  head.append(
    mk("h2", "jobs-guide__title", "暂无匹配岗位"),
    mk("p", "jobs-guide__sub", `当前意向：${persona.target.join("、")}${persona.target_base ? " · " + persona.target_base : ""}。池里共有 ${total ?? "?"} 个岗位，只是这次没有对上的，换个城市或方向试试。`),
  );
  const edit = mk("button", "jobs-guide__row jobs-guide__row--action");
  edit.type = "button";
  const body = mk("div", "jobs-guide__body");
  body.append(mk("b", null, "修改求职意向"), mk("p", null, "重新选方向和城市。"));
  edit.append(body, mk("span", "jobs-guide__chev", "›"));
  edit.addEventListener("click", () => grid.replaceChildren(intentForm(persona, loadJobs)));
  box.append(head, edit);
  return box;
};

// ── 顶部模式切换：岗位池 / 我的投递 ──
let mode = "pool";
const MODES = [["pool", "岗位池"], ["mine", "看过的 JD"]];

const renderSeg = () => {
  seg.replaceChildren(...MODES.map(([m, label]) => {
    const b = mk("button", "intent__chip", label);
    b.type = "button";
    b.classList.toggle("is-on", mode === m);
    b.setAttribute("aria-pressed", String(mode === m));
    b.addEventListener("click", () => {
      if (mode === m) return;
      mode = m;
      loadJobs();
    });
    return b;
  }));
};

const loadPool = async () => {
  try {
    const { updated_at, total, jobs } = await readJson(await api("/api/jobs"));
    const list = Array.isArray(jobs) ? jobs : [];
    if (list.length) {
      meta.textContent = `命中 ${list.length} 个 · 池 ${total ?? "?"} 个（${updated_at} 快照，非市场总量）`;
      grid.replaceChildren(...list.map(jobCard));
      return;
    }
    const persona = await api("/api/persona").then(readJson).catch(() => ({}));
    const hasTarget = Array.isArray(persona.target) && persona.target.length;
    meta.textContent = "";
    grid.replaceChildren(hasTarget ? emptyState(persona, total) : intentForm(persona, loadJobs));
  } catch (e) {
    meta.textContent = "";
    grid.replaceChildren(errNote(e, "取岗位"));
  }
};

// ── 我的投递：只读列表，点一条回 Chat 接着聊 ──
// 这里是脚手架，不做催办：不挂红点、不做进度条，状态靠聊天里「约面了」自动更新。
const STATUS = { greeting: "看过", interview: "约面", offer: "Offer", rejected: "未过" };

const continueInChat = (a) => {
  const label = [a.company, a.title].filter(Boolean).join(" ");
  draft(label ? `帮我准备「${label}」的面试（投递记录 ${a.id}）`
               : `帮我看看最近的投递，准备面试（记录 ${a.id}）`);
};

const appRow = (a) => {
  const b = mk("button", "rrow");
  b.type = "button";
  const head = mk("div", "rrow__head");
  head.append(mk("span", "rrow__name",
    [a.company, a.title].filter(Boolean).join(" · ") || `投递于 ${a.created_at || ""}`));
  head.append(mk("span", "rrow__at", STATUS[a.status] || a.status || ""));
  b.append(head);
  const bits = [a.resume ? `简历：${a.resume}` : "", a.round ? `第 ${a.round} 面` : "", a.updated_at]
    .filter(Boolean);
  if (bits.length) b.append(mk("p", "rrow__sub", bits.join(" · ")));
  b.addEventListener("click", () => continueInChat(a));
  return b;
};

const loadMine = async () => {
  meta.textContent = "";
  try {
    const { applications } = await apiJson("/api/applications");
    const rows = Array.isArray(applications) ? applications : [];
    if (!rows.length) {
      mine.replaceChildren(mk("p", "placeholder__note", "还没有记录。在 Chat 里贴一份 JD 会自动记在这（看过 ≠ 已投递）。"));
      return;
    }
    mine.replaceChildren(...rows.map(appRow));
  } catch (e) {
    mine.replaceChildren(errNote(e, "取投递"));
  }
};

export const loadJobs = async () => {
  renderSeg();
  grid.hidden = mode !== "pool";
  mine.hidden = mode !== "mine";
  if (mode === "mine") return loadMine();
  return loadPool();
};
