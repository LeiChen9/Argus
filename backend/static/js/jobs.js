/* Jobs 页：共享岗位池按求职意向过滤后的卡片；没意向时先给意向选择器。 */

import { jobCard } from "./cards.js";
import { api, apiJson, errNote, readJson } from "./api.js";
import { openApp } from "./appdetail.js";
import { onLeave } from "./nav.js";

const meta = document.getElementById("jobs-meta");
const grid = document.getElementById("jobs-grid");
const seg = document.getElementById("jobs-seg");
const mine = document.getElementById("jobs-mine");
const editBtn = document.getElementById("jobs-edit");
editBtn?.addEventListener("click", () => { pendingIntent = true; loadJobs(); });
const refreshBtn = document.getElementById("jobs-refresh");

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

// ── 岗位池更新进度：复用 Career 生成的进度条样式 ──
const buildBox = (() => {
  const box = mk("section", "career-build");
  box.hidden = true;
  box.style.margin = "0 auto 16px";
  const fill = mk("i", "career-build__fill");
  const track = mk("div", "career-build__track");
  track.append(fill);
  const title = mk("h2", "career-build__title", "正在更新岗位");
  const sub = mk("p", "career-build__sub", "后台采集中，可以切走，回来还能看进度。");
  const status = mk("p", "career-build__status", "");
  box.append(title, sub, track, status);
  grid.before(box);
  return { box, fill, title, status };
})();

let refreshTimer = null;
let refreshDelay = 3000;
const clearRefreshTimer = () => { clearTimeout(refreshTimer); refreshTimer = null; };
const stopRefresh = () => { clearRefreshTimer(); refreshDelay = 3000; };
const hideRefresh = () => { buildBox.box.hidden = true; };
const showRefresh = (s) => {
  if (mode !== "pool") return;
  const pct = Number.isFinite(s.progress) ? s.progress : 20;
  buildBox.box.hidden = false;
  buildBox.title.textContent = s.status === "error" ? "更新失败"
    : s.status === "done" ? "更新完成" : "正在更新岗位";
  buildBox.fill.style.width = `${Math.max(5, Math.min(100, pct))}%`;
  const elapsed = s.started_at ? ` · 已用 ${Math.max(0, Math.floor(Date.now() / 1000 - s.started_at))}s` : "";
  buildBox.status.textContent = `${s.phase || "更新中…"}${s.detail ? ` · ${s.detail}` : ""}${elapsed}`;
};
const pollRefresh = async (initial = false) => {
  clearRefreshTimer();
  const s = await api("/api/jobs/refresh").then(readJson).catch(() => null);
  if (!s || s.status === "idle" || (initial && (s.status === "done" || s.status === "error"))) {
    hideRefresh();
    return;
  }
  if (s.status === "done") {
    showRefresh(s);
    await loadPool();
    setTimeout(hideRefresh, 4000);
    return;
  }
  showRefresh(s);
  if ((s.status === "queued" || s.status === "running") && !document.hidden) {
    refreshTimer = setTimeout(() => pollRefresh(false), refreshDelay);
    refreshDelay = Math.min(30000, refreshDelay * 2);
  }
};
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopRefresh();
  else if (!buildBox.box.hidden) pollRefresh(false);
});
onLeave("jobs", stopRefresh);
refreshBtn?.addEventListener("click", async () => {
  refreshBtn.disabled = true;
  const r = await apiJson("/api/jobs/refresh", { method: "POST" }).catch((e) => ({ error: e }));
  refreshBtn.disabled = false;
  if (r.error) {
    meta.textContent = `更新请求失败：${r.error.detail || r.error.message || r.error}`;
    return;
  }
  if (r.status === "done") {
    meta.textContent = r.phase || "已用共享岗位池更新";
    await loadPool();
    return;
  }
  if (r.status === "queued" || r.status === "running") {
    meta.textContent = "";
    showRefresh(r);
    refreshDelay = 3000;
    pollRefresh(false);
    return;
  }
  if (!r.accepted && r.retry_after) {
    const mins = Math.ceil(r.retry_after / 60);
    meta.textContent = mins >= 60
      ? `同一方向刚更新过，约 ${Math.ceil(mins / 60)} 小时后可以再补采。`
      : `同一方向刚更新过，约 ${mins} 分钟后可以再补采。`;
    return;
  }
  meta.textContent = r.detail || r.phase || "已记录更新请求，后台更新后会换上新的岗位。";
});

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
    mk("h2", "jobs-guide__title", "选择求职方向"),
    mk("p", "jobs-guide__sub", "选一个方向和城市，按这个查看岗位。"),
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

  const note = mk("p", "jobs-guide__note", "岗位来自一份共享样本，不一定实时在招；方向可以多选。");
  const save = mk("button", "jobs-guide__row jobs-guide__row--action");
  save.type = "button";
  const body = mk("div", "jobs-guide__body");
  body.append(mk("b", null, "保存并查看岗位"), mk("p", null, "选好方向和城市后保存。"));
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
    mk("h2", "jobs-guide__title", "没有匹配的岗位"),
    mk("p", "jobs-guide__sub", `当前方向：${persona.target.join("、")}${persona.target_base ? " · " + persona.target_base : ""}。共有 ${total ?? "?"} 个岗位，暂时没有对上的，换个城市或方向试试。`),
  );
  const edit = mk("button", "jobs-guide__row jobs-guide__row--action");
  edit.type = "button";
  const body = mk("div", "jobs-guide__body");
  body.append(mk("b", null, "修改方向"), mk("p", null, "重新选方向和城市。"));
  edit.append(body, mk("span", "jobs-guide__chev", "›"));
  edit.addEventListener("click", () => grid.replaceChildren(intentForm(persona, loadJobs)));
  box.append(head, edit);
  return box;
};

// ── 顶部模式切换：岗位 / 投过的岗位 ──
let mode = "pool";
const MODES = [["pool", "岗位"], ["mine", "投过的岗位"]];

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
  if (pendingIntent) {
    pendingIntent = false;
    try {
      const persona = await api("/api/persona").then(readJson).catch(() => ({}));
      meta.textContent = "";
      grid.replaceChildren(intentForm(persona, loadJobs));
    } catch (e) {
      meta.textContent = "";
      grid.replaceChildren(errNote(e, "取方向"));
    }
    return;
  }
  try {
    const { updated_at, total, jobs } = await readJson(await api("/api/jobs"));
    const list = Array.isArray(jobs) ? jobs : [];
    if (list.length) {
      meta.textContent = `命中 ${list.length} 个 · 岗位共 ${total ?? "?"} 个（${updated_at} 快照，不是实时全量）`;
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

// ── 投过的岗位：卡片，点开进详情看完整 JD 与 AI 开场白 ──
const STATUS = { greeting: "看过", interview: "约面", offer: "Offer", rejected: "未过" };

const appCard = (a) => {
  const card = mk("a", "appcard");
  card.href = `/app/${encodeURIComponent(a.id)}`;
  card.addEventListener("click", (e) => { e.preventDefault(); openApp(a.id, true); });
  const head = mk("div", "appcard__head");
  head.append(
    mk("span", "appcard__title", a.title || "岗位记录"),
    mk("span", "appcard__status", STATUS[a.status] || a.status || ""),
  );
  card.append(head);
  if (a.company) card.append(mk("p", "appcard__company", a.company));
  const bits = [a.resume ? `简历 · ${a.resume}` : "", a.round ? `第 ${a.round} 面` : "", a.updated_at].filter(Boolean);
  if (bits.length) card.append(mk("p", "appcard__meta", bits.join(" · ")));
  if (a.jd) card.append(mk("p", "appcard__jd", a.jd.replace(/\s+/g, " ").trim()));
  if (a.greeting) {
    const box = mk("div", "appcard__greet");
    box.append(mk("span", "appcard__label", "AI 开场白"), mk("p", "appcard__greeting", a.greeting));
    card.append(box);
  }
  return card;
};

const loadMine = async () => {
  meta.textContent = "";
  try {
    const { applications } = await apiJson("/api/applications");
    const rows = Array.isArray(applications) ? applications : [];
    if (!rows.length) {
      mine.replaceChildren(mk("p", "placeholder__note", "还没有投过的岗位。在对话里贴一份 JD 会自动记在这里。"));
      return;
    }
    mine.replaceChildren(...rows.map(appCard));
  } catch (e) {
    mine.replaceChildren(errNote(e, "取投递"));
  }
};

let pendingIntent = false;

export const loadJobs = async () => {
  renderSeg();
  if (editBtn) editBtn.hidden = mode !== "pool";
  if (refreshBtn) refreshBtn.hidden = mode !== "pool";
  grid.hidden = mode !== "pool";
  mine.hidden = mode !== "mine";
  if (mode === "mine") { hideRefresh(); return loadMine(); }
  if (!refreshTimer) pollRefresh(true);
  return loadPool();
};
