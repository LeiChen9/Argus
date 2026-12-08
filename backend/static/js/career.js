/* Career 页：Career 卡片（S1 产物）。定位与归属判据常驻，能力与岗位收进两个
   默认折叠，折叠用 dom.js 的 fold()（原生 details）。已写过简历的 Career 在标题下
   多挂一条 resumeLink 软链——软链是因为简历正文在 chat 里看，那里才是聊它的场合。

   没有 Career 时给软引导：先有意向再生方向地图。生成本身放后台跑，前端轮询
   状态——用户切走 / 手机挂起也不会把任务掐掉。 */

import { el, fold } from "./dom.js";
import { go } from "./nav.js";
import { jobCards } from "./cards.js";
import { fetchResumes, resumeLink } from "./resume.js";
import { loadJobs } from "./jobs.js";
import { api, errNote, readJson } from "./api.js";

const list = document.getElementById("career-list");

const LEVEL = { core: "核心", important: "重要", bonus: "加分" };

const capability = (c) => {
  const node = el("div", "career__cap");
  node.append(
    el("i", `career__lvl is-${c.level}`, LEVEL[c.level] ?? c.level),
    el("span", "career__capn", c.capability),
    el("p", "career__ev", c.jd_evidence),
  );
  return node;
};

// 定位与判据常驻：它俩是判断「这些岗位是不是同一个 Career」的唯一依据，藏进折叠里等于没写。
const career = (f, resume) => {
  const box = el("div", "career");
  const caps = (f.capabilities ?? []).map(capability);
  box.append(
    el("h2", "career__name", `${f.name} · ${f.jobs.length} 个岗位`),
    el("p", "career__pos", f.positioning),
    el("p", "career__crit", f.membership_criteria),
  );
  if (resume) box.append(resumeLink(resume));
  box.append(fold(`能力要求 ${caps.length} 条`, ...caps), fold(`岗位 ${f.jobs.length} 个`, jobCards(f.jobs)));
  return box;
};

const render = (doc, resumes) => {
  const bar = el("div", "career-regen__wrap");
  bar.append(el("p", "career-regen__note", "意向或市场变了可以重跑，会覆盖当前地图。"));
  const btn = el("button", "career-regen", "重新生成");
  btn.type = "button";
  btn.addEventListener("click", () => startBuild());
  bar.append(btn);
  list.replaceChildren(bar, ...doc.careers.map((f) => career(f, resumes.get(f.career_id))));
};

// ── 软引导：没有 Career 时不摆「去跑脚本」，先看意向到没到 ──
const guide = (persona) => {
  const box = el("section", "jobs-guide");
  const head = el("header", "jobs-guide__head");
  const targets = Array.isArray(persona.target) ? persona.target : [];
  const where = [targets.join("、"), persona.target_base].filter(Boolean).join(" · ");

  if (!targets.length) {
    head.append(
      el("h2", "jobs-guide__title", "先定个方向"),
      el("p", "jobs-guide__sub", "Career 是从你的求职意向里长出来的。先选方向和城市，我再替你整理岗位地图。"),
    );
    const row = el("button", "jobs-guide__row jobs-guide__row--action");
    row.type = "button";
    const body = el("div", "jobs-guide__body");
    body.append(el("b", null, "去设置求职意向"), el("p", null, "选方向和城市，很快。"));
    row.append(body, el("span", "jobs-guide__chev", "›"));
    row.addEventListener("click", () => { go("jobs"); loadJobs(); });
    box.append(head, row);
    return box;
  }

  head.append(
    el("h2", "jobs-guide__title", "整理你的方向地图"),
    el("p", "jobs-guide__sub", `当前意向：${where}。我会从岗位池里归出你的 Career，并提取能力要求。`),
  );
  const row = el("button", "jobs-guide__row jobs-guide__row--action");
  row.type = "button";
  const body = el("div", "jobs-guide__body");
  body.append(el("b", null, "生成 Career 地图"), el("p", null, "归类岗位 + 提取能力，大约要等 2–4 分钟。"));
  row.append(body, el("span", "jobs-guide__chev", "›"));
  row.addEventListener("click", () => startBuild());
  box.append(head, row);
  return box;
};

// ── 生成进度：后台跑，前端轮询状态 ──
const buildProgress = () => {
  const box = el("section", "career-build");
  const track = el("div", "career-build__track");
  const fill = el("i", "career-build__fill");
  track.append(fill);
  const status = el("p", "career-build__status", "正在准备…（预计 2–4 分钟）");
  box.append(
    el("h2", "career-build__title", "正在整理你的方向地图"),
    el("p", "career-build__sub", "后台生成中，可以切走，回来还能接着看进度。"),
    track,
    status,
  );
  return { box, fill, status };
};

const retry = (message) => {
  const box = el("section", "career-build");
  box.append(
    el("h2", "career-build__title", "没整理出来"),
    el("p", "career-build__sub", message || "生成失败，稍后可以再试。"),
  );
  const b = el("button", "jobs-guide__row jobs-guide__row--action");
  b.type = "button";
  const body = el("div", "jobs-guide__body");
  body.append(el("b", null, "重试"), el("p", null, "再跑一次。"));
  b.append(body, el("span", "jobs-guide__chev", "›"));
  b.addEventListener("click", () => startBuild());
  box.append(b);
  list.replaceChildren(box);
};

const startBuild = async () => {
  const { box, fill, status } = buildProgress();
  list.replaceChildren(box);

  let phase = "正在准备…（预计 2–4 分钟）";
  const t0 = Date.now();
  const tick = setInterval(() => {
    const s = Math.floor((Date.now() - t0) / 1000);
    status.textContent = `${phase} · 已用 ${s}s`;
  }, 1000);

  const update = (d) => {
    if (d.phase === "cluster") {
      fill.style.width = "10%";
      phase = "正在按方向归类岗位…";
    } else if (d.phase === "capabilities") {
      const n = d.total || 1;
      const k = d.done || 0;
      fill.style.width = `${40 + 60 * (k / n)}%`;
      phase = k < n ? `正在提取能力要求 ${k + 1}/${n}…` : "收尾中…";
    } else if (d.phase === "done") {
      fill.style.width = "100%";
      phase = "完成";
    }
  };

  try {
    const res = await api("/api/careers/generate", { method: "POST" });
    const first = await readJson(res);
    if (!res.ok) throw Object.assign(new Error(first.detail || `HTTP ${res.status}`), { detail: first.detail });
    if (first.phase) update(first);

    // 轮询后台状态。3s 一次，最多 10 分钟。
    for (let i = 0; i < 200; i++) {
      const s = await api("/api/careers/status").then(readJson).catch(() => ({}));
      if (s.phase) update(s);
      if (s.status === "done") {
        clearInterval(tick);
        await loadCareer();
        return;
      }
      if (s.status === "error") throw new Error(s.detail || "生成失败");
      await new Promise((r) => setTimeout(r, 3000));
    }
    throw new Error("等待超时，稍后刷新看看");
  } catch (e) {
    clearInterval(tick);
    retry(e.detail || e.message || String(e));
  }
};

export const loadCareer = async () => {
  try {
    const [doc, resumes] = await Promise.all([
      api("/api/careers").then((res) => (res.ok ? res.json() : Promise.reject(Object.assign(new Error(`HTTP ${res.status}`), { status: res.status })))),
      fetchResumes(),
    ]);
    if (doc && doc.careers && doc.careers.length) return render(doc, resumes);

    // 可能有一个后台任务正在跑（用户刚切走又回来）：直接接上进度。
    const st = await api("/api/careers/status").then(readJson).catch(() => ({}));
    if (st.status === "running" || st.status === "queued") return startBuild();

    const persona = await api("/api/persona").then(readJson).catch(() => ({}));
    list.replaceChildren(guide(persona));
  } catch (e) {
    list.replaceChildren(errNote(e, "取 Career"));
  }
};
