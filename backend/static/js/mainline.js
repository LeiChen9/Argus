/* 首页「求职主线」：把后端派生的 stage 摆到首页，给一个主动作。
   只读渲染 + 交接，不判断——阶段从 /api/me 的 stage 来（见 docs/ux_flow.md）。
   guest（401）给登录引导；登录后按阶段给唯一 CTA。样式复用 .jobs-guide，零新增 CSS。 */

import { api, readJson } from "./api.js";
import { el } from "./dom.js";

const box = document.getElementById("mainline");

const GUEST = { title: "登录后开始", hint: "注册或登录，传一份简历，我来带你走。", cta: { label: "去登录", view: "me" } };

const render = (stage, onCta) => {
  const sec = el("section", "jobs-guide");
  const head = el("header", "jobs-guide__head");
  head.append(el("h2", "jobs-guide__title", stage.title), el("p", "jobs-guide__sub", stage.hint));
  const btn = el("button", "jobs-guide__row jobs-guide__row--action");
  btn.type = "button";
  const body = el("div", "jobs-guide__body");
  body.append(el("b", null, stage.cta.label));
  btn.append(body, el("span", "jobs-guide__chev", "›"));
  btn.addEventListener("click", () => onCta(stage.cta.view));
  const group = el("div", "jobs-guide__group");
  group.append(btn);
  sec.append(head, group);
  box.replaceChildren(sec);
  box.hidden = false;
};

export async function loadMainline(onCta) {
  if (!box) return;
  let stage;
  try {
    const res = await api("/api/me");
    stage = res.ok ? (await readJson(res)).stage : null;
  } catch (e) {
    stage = e.status === 401 ? GUEST : null;
  }
  if (stage) render(stage, onCta);
  else box.hidden = true;
}
