# Argus — 岗位源可抓性探测

Last updated: 2026-12-05

> 历史探针记录（2026-12-05）。BOSS 搜索后续已验证可用；当前来源策略见
> `market/PLAN.md` / `tech_doc.md`。

## 0. 目的与范围

验证 6 个 pilot 格的代表性来源是否可抓、字段是否够用。只做轻量探测：
请求首页/招聘页/公开 API，未登录、未绕过验证码、不批量采集。

## 1. 环境说明

- 本机直连全部失败，以下结果统一走 HTTP 代理 `127.0.0.1:8118`。
- 标 `000` 表示**本网络不可达**，不等于站点封死。
- 探测时间：2026-12-05。

## 2. 结果总表

| 来源 | ATS / 形态 | 状态 | 字段线索 | 结论 |
|---|---|---|---|---|
| Amazon | 自建 JSON | 200 JSON | title、description、qualifications、location、country_code、posted_date、job_category | **直接可用** |
| NielsenIQ | SmartRecruiters | 200 JSON（426 条） | name、location、releasedDate、experienceLevel、function、`jobAd.sections` | **直接可用** |
| Microsoft | Eightfold | 页面 200；API 000 | 页面含 positionFields（job id / posted_ts） | 本网络被拦，需换网络/浏览器 |
| Kantar | 自建 `/job-search` | 200 HTML 108KB | 大量 job 词，未见 ATS 标记 | 可能可用，需字段验证 |
| ByteDance | 飞书 ATS（atsx-throne） | 页面 200，1MB | 猜的 API 返回「猎头平台」HTML | 需发现正确 API 或走浏览器 |
| Meituan | 自建 SPA | 200，34KB | API host `sully`，入口 JS 很小 | 需发现职位 API |
| Aispeech | Nuxt SPA | 200，410KB | `position` 多次出现但无 jobId | 需从 JS chunk 找 API |
| Dreame | Nuxt SPA | 200，346KB；JS 有 `baseURL:"/api"` | 同上 | **有希望**，需找 `/api` 路径 |
| Megvii | SPA shell | 200，3.8KB | 无 | 需发现 API |
| SenseTime | `hr.sensetime.com` | 200（12.9KB） | 未验证 | URL 已找到，需字段验证 |
| ArcSoft | 官网 200，`/join` 404 | — | — | 招聘 URL 待修 |
| 中国移动 | 官网招聘 | 403 | — | 反爬，需浏览器/会话 |
| 国家电网 | 官网招聘 | 412 | — | 反爬，需浏览器/会话 |
| Horizon | 官网 | 000 | — | 本网络不可达 |

## 3. 6 个 pilot 格结论

1. 一线 × 推荐 × 大 × 民营：字节 / 美团 → 自建 SPA，**需 ATS 发现**。
2. 一线 × CV × 中小 × 民营：商汤 / 旷视 → SPA，**需 ATS 发现**；商汤 URL 已修正。
3. 一线 × 数据分析 × 大 × 外企：**Amazon 直接可用**；Microsoft 本网络被拦。
4. 二线 × 推荐 × 大 × 国企/科研：移动 / 电网 → 403/412，**需浏览器+会话**。
5. 二线 × CV × 中小 × 民营：思必驰 / 追觅 → Nuxt SPA；追觅有 `/api` 线索，**有希望**。
6. 二线 × 数据分析 × 中小 × 外企：**NielsenIQ 直接可用**；Kantar 可能可用。

## 4. 关键发现：按 ATS 适配，不按公司

- **一个 SmartRecruiters 适配器**覆盖 NIQ 及所有用 SmartRecruiters 的公司。
- **一个 Workday 适配器**覆盖大量外企。
- **一个 Eightfold 适配器**覆盖 Microsoft 等（需解决网络）。
- **飞书 ATS / 美团自建 / Nuxt 自建**才需要逐类逆向。
- 现实是：**好抓的偏外企；真正代表中国市场的中文互联网和国企反而难抓。**

## 5. 字段可用性

- **Amazon**：title、description、basic/preferred qualifications、location/country、
  posted_date、job_category、job_family 等，够建池。
- **SmartRecruiters**：列表有 name/location/releasedDate/function；详情
  `jobAd.sections` 带完整 JD，够建池。
- 其余来源字段未验证，需先发现 API。

## 6. 下一步

1. **SmartRecruiters + Amazon 最小适配验证**：字段完整度、中国岗位占比、去重键。
2. 选一个中文 SPA 做 API 发现（追觅优先，其次美团）。
3. 国企/运营商与飞书 ATS 放第二批，需浏览器/CDP 或专门适配。

## 7. 已知限制

- 部分 `000` 是本机网络/代理问题，需换网络复测。
- Microsoft Eightfold API 在本网络不可达。
- 未验证所有 URL、字段和限速策略。
- 未做法律/ToS 评估；商业使用前需单独确认。
