/* 投过的岗位详情：真路径 /app/<id>，像岗位详情一样一页看完 JD 与 AI 开场白。 */

import { el } from "./dom.js";
import { go, back as navBack, onLeave, routeId } from "./nav.js";
import { api, readJson } from "./api.js";

const STATUS = { greeting: "看过", interview: "约面", offer: "Offer", rejected: "未过" };

const copyText = async (text) => {
  try {
    if (navigator.clipboard?.writeText) { await navigator.clipboard.writeText(text); return true; }
  } catch {}
  return false;
};

const render = (a) => {
  document.getElementById("app-htitle").textContent = a.title || "投过的岗位";
  const kids = [];
  const head = el("div", "appdetail__head");
  head.append(
    el("h1", "jdetail__title", a.title || "岗位记录"),
    el("span", "appcard__status", STATUS[a.status] || a.status || ""),
  );
  kids.push(head);
  if (a.company) kids.push(el("p", "appdetail__company", a.company));

  const rows = [
    ["简历", a.resume],
    ["轮次", a.round ? `第 ${a.round} 面` : ""],
    ["时间", a.updated_at || a.created_at || ""],
  ].filter(([, v]) => v);
  if (rows.length) {
    const box = el("div", "jdetail__rows");
    rows.forEach(([k, v]) => {
      const r = el("div", "jdetail__row");
      r.append(el("span", "jdetail__label", k), el("span", "jdetail__val", v));
      box.append(r);
    });
    kids.push(box);
  }

  kids.push(el("h2", "appdetail__h", "职位描述"));
  kids.push(el("pre", "jdetail__jd", a.jd || "（暂无 JD）"));

  if (a.greeting) {
    const gh = el("div", "appdetail__greet");
    const hr = el("div", "appcard__greethead");
    const copy = el("button", "appcard__copy", "复制开场白");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      const ok = await copyText(a.greeting);
      copy.textContent = ok ? "已复制" : "复制失败";
      setTimeout(() => { copy.textContent = "复制开场白"; }, 1200);
    });
    hr.append(el("span", "appcard__label", "AI 开场白"), copy);
    gh.append(hr, el("p", "appcard__greeting", a.greeting));
    kids.push(gh);
  }
  document.getElementById("app-body").replaceChildren(...kids);
};

let shown = "";
const show = async (id) => {
  if (!id || shown === id) return;
  try {
    const res = await api(`/api/applications/${encodeURIComponent(id)}`);
    if (!res.ok) return;
    const data = await readJson(res);
    if (routeId() !== id || !data.application) return;
    shown = id;
    render(data.application);
    go("appdetail");
  } catch {}
};

export const openApp = (id, push = false) => {
  if (!id) return;
  if (push) history.pushState({ view: "appdetail" }, "", `/app/${encodeURIComponent(id)}`);
  show(id);
};

onLeave("appdetail", () => { shown = ""; });

export const initAppDetail = () => {
  document.getElementById("app-back").addEventListener("click", () => {
    if (history.state?.view === "appdetail") history.back();
    else navBack();
  });
};
