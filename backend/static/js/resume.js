/* 简历的**共享件**：Chat 里的全文卡、Career 页的软链、以及索引数据。
   Resume 页自己那份在 resumepage.js——组件被谁消费就跟谁，拆开跟 cards.js / job.js
   一个路子（那两个是岗位卡与岗位详情）。

   全文卡不进 markdown 管道：简历是结构化数据，交给 render_markdown 等于让它被
   当成模型的话再解释一遍——这里只排版，不改写。

   **Resume 页不挂 AI 的评语**：评语是 Argus 在 Chat 里说的话，已经说过了。verdict /
   one_line 仍然随索引返回，Career 页的软链要显示它们。 */

import { el, fold } from "./dom.js";
import { go } from "./nav.js";
import { api } from "./api.js";

const VERDICT_CLASS = { 进面试: "is-in", 边缘: "is-edge", 不进: "is-out" };

export const verdictTag = (verdict) =>
  el("i", `rcard__v ${VERDICT_CLASS[verdict] ?? ""}`, verdict || "还没有诊断");

/** 一段工作经历的只读渲染。Chat 卡片和 Resume 页的只读态共用同一份排版。 */
export const work = (w) => {
  const box = el("div", "rcard__work");
  box.append(
    el("h4", "rcard__role", [w.role, w.company].filter(Boolean).join(" · ")),
    el("p", "rcard__span", [w.start_date, w.end_date].filter(Boolean).join(" – ")),
  );
  const list = el("ul", "rcard__projs");
  (w.projects ?? []).forEach((p) => {
    // 项目名是扫读时唯一会被抓住的东西，单独提出来加重；描述压成次级。
    const li = el("li", "rcard__proj");
    li.append(el("strong", "", p.name), ` ${p.description}`);
    list.append(li);
  });
  if (list.children.length) box.append(list);
  return box;
};

/** Chat 里的全文卡。resume 是 /api/resumes/{id} 的返回。 */
export const resumeCard = (resume) => {
  const box = el("div", "rcard");
  const head = el("div", "rcard__head");
  head.append(
    el("span", "rcard__cname", `${resume.career_name ?? ""} · 简历`.trim()),
    el("span", "rcard__at", resume.updated_at ?? ""),
  );
  box.append(head);

  const review = resume.review ?? {};
  if (review.verdict || review.one_line) {
    const v = el("div", "rcard__verdict");
    v.append(verdictTag(review.verdict), el("p", "rcard__line", review.one_line ?? ""));
    box.append(v);
  }

  // 挖掘进度：已采纳的 AI 建议（edits 里 reason 以「AI 建议」开头）+ 还剩几处缺口。
  const gaps = review.needs_mining ?? [];
  const mined = (resume.edits ?? []).filter((e) => (e.reason || "").startsWith("AI 建议")).length;
  if (mined || gaps.length) {
    box.append(el("p", "rcard__progress", `补充进度：已补充 ${mined} 段 · 还有 ${gaps.length} 处`));
  }

  (resume.work_history ?? []).forEach((w) => box.append(work(w)));

  const skills = resume.skills ?? [];
  if (skills.length) {
    box.append(fold(`技能 ${skills.length} 项`, el("p", "rcard__tags", skills.join(" · "))));
  }

  // 缺口不是这份简历的缺陷，是下一轮该问什么——所以单独拎出来，不混在工作经历里。
  if (gaps.length) {
    const list = el("ul", "rcard__gaps");
    gaps.forEach((g) => list.append(el("li", "", [g.capability, g.ask].filter(Boolean).join(" —— "))));
    box.append(fold(`还可以补充 ${gaps.length} 处`, list));
  }

  // 改过几次是有用信息：这一版是第几版、上次为什么改的。
  const edits = resume.edits ?? [];
  if (edits.length) {
    const last = edits[edits.length - 1];
    box.append(el("p", "rcard__edit", `改过 ${edits.length} 次 · ${last.reason ?? ""}`));
  }
  return box;
};

/** Career 页卡片里的软链：只报状态与结论，点进去是 chat。
    后端的简历模式是进程内状态，从 Career 页跳过去时 agent 本来就知道在聊哪份，
    所以链接不用带 career_id。 */
export const resumeLink = (entry) => {
  const box = el("button", "rcard__link");
  box.type = "button";
  const top = el("div", "rcard__linktop");
  top.append(
    el("span", "rcard__linkttl", "已有一份简历"),
    el("span", "rcard__at", entry.updated_at ?? ""),
  );
  box.append(top, verdictTag(entry.verdict));
  if (entry.one_line) box.append(el("p", "rcard__line", entry.one_line));
  if ((entry.needs_mining ?? []).length) {
    box.append(el("p", "rcard__gapn", `还可以补充 ${entry.needs_mining.length} 处`));
  }
  box.addEventListener("click", () => go("chat"));
  return box;
};

/** 简历索引，Chat 卡片之外的两处都要：Resume 页列表、Career 页软链。
    后端在 GET 上补齐每个 Career 的底稿，所以拉一次就够，别各处各拉一遍。 */
// 取不到就把原因带出去：连着 null 吞掉的话，页面上只剩一句「后端可能没
// 重启」，而实际是会话掉了 / 500——两种病两种药。
export const loadIndex = () =>
  api("/api/resumes")
    .then((res) => (res.ok ? res.json() : Promise.reject(Object.assign(new Error(`HTTP ${res.status}`), { status: res.status }))))
    .then((doc) => doc?.resumes ?? null)
    .catch((e) => { throw e; });

/** Career 页用：索引转成 career_id → 条目的表。取不到就当没有，不报错。 */
export const fetchResumes = () =>
  loadIndex().then((rows) => new Map((rows ?? []).map((r) => [r.career_id, r])));

/** Chat 里的「AI 建议」卡：同一段经历/项目的多个字段合并成一张卡，
    上下文只出现一次，改动字段用左侧色条标出，一键全部写入。
    items 由后端 propose_resume_edit 生成，同 group 的归到一起：
    {career_id, path, group, label, context, before, after}。 */
export const suggestionCard = (items) => {
  const list = (Array.isArray(items) ? items : [items]).filter(Boolean);
  const first = list[0] || {};
  const box = el("div", "suggest");
  const head = el("div", "suggest__head");
  const title = list.length > 1 ? `${list.length} 处改动` : (first.label || "简历改动");
  head.append(el("span", "suggest__badge", "AI 建议"), el("span", "suggest__label", title));
  box.append(head);

  const ctx = first.context || {};
  const bits = [ctx.company, ctx.role, ctx.dates, ctx.school, ctx.degree, ctx.major].filter(Boolean);
  if (bits.length) box.append(el("p", "suggest__ctx", bits.join("  ›  ")));
  else if (ctx.section) box.append(el("p", "suggest__ctx", ctx.section));

  const fields = list.map((s) => {
    const wrap = el("div", "suggest__field");
    const lab = el("span", "suggest__fieldlabel", s.label || "内容");
    if (s.context?.project) lab.append(el("span", "suggest__proj", ` · ${s.context.project}`));
    const ta = document.createElement("textarea");
    ta.className = "suggest__input";
    ta.value = s.after || "";
    wrap.append(lab, ta);
    box.append(wrap);
    return { s, ta };
  });

  const befores = list.filter((s) => s.before);
  if (befores.length) {
    const det = document.createElement("details");
    det.className = "suggest__before";
    const sum = document.createElement("summary");
    sum.textContent = "看原文";
    det.append(sum);
    befores.forEach((s) => {
      const row = el("div", "suggest__beforerow");
      row.append(el("b", null, s.label || ""), el("p", "suggest__beforetext", s.before));
      det.append(row);
    });
    box.append(det);
  }

  const actions = el("div", "suggest__actions");
  const apply = el("button", "suggest__apply", list.length > 1 ? "全部用到简历" : "用到简历");
  apply.type = "button";
  const locate = el("button", "suggest__ghost", "在简历里定位");
  locate.type = "button";
  const dismiss = el("button", "suggest__ghost", "不用了");
  dismiss.type = "button";
  const note = el("p", "suggest__note", "");
  actions.append(apply, locate, dismiss);
  box.append(actions, note);

  const openAt = () =>
    import("./resumepage.js").then(({ openResume }) => openResume(first.career_id, true, first.path));

  const done = (text) => {
    fields.forEach(({ ta }) => { ta.disabled = true; });
    actions.remove();
    note.textContent = "";
    const row = el("div", "suggest__done");
    row.append(el("span", null, text));
    const go = el("button", "suggest__ghost", "去看简历");
    go.type = "button";
    go.addEventListener("click", openAt);
    row.append(go);
    box.append(row);
  };

  apply.addEventListener("click", async () => {
    const ops = [];
    for (const { s, ta } of fields) {
      const value = ta.value.trim();
      if (!value) { note.textContent = "有内容为空"; return; }
      ops.push({ op: "set", path: s.path, value });
    }
    apply.disabled = true;
    try {
      const res = await api(`/api/resumes/${encodeURIComponent(first.career_id)}/edits`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ops, reason: `AI 建议（用户确认，${ops.length} 处）` }),
      });
      if (!res.ok) {
        const d = await res.json().catch(() => ({}));
        throw new Error(d.detail || `HTTP ${res.status}`);
      }
      done(`已写入 ${ops.length} 处`);
    } catch (e) {
      apply.disabled = false;
      note.textContent = `没写上：${e.message || e}`;
    }
  });
  locate.addEventListener("click", openAt);
  dismiss.addEventListener("click", () => box.remove());
  return box;
};
