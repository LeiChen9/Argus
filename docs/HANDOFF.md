# Argus — Session Handoff

Last updated: 2026-12-07

## 0. 一句话

Argus 是面向算法 / 数据分析 / 商业分析 / AI 开发岗位的 AI 求职陪跑 SaaS（20 / 49 元买断、用到上岸，目标 ≤100 用户）。本轮主要完成了**离线岗位池**的采集、抽样、JD 补齐、分类、enrich 和文档收口。

## 0.1 2026-12-07 最新进展

- **Career 一键生成**：`POST /api/careers/generate`（SSE）按用户意向从共享池聚类 + 逐个 Career 抽能力，落该用户 `careers.json`；Career 页软引导 + 进度条（已用时/预估），不再让用户跑脚本。逻辑收敛在 `backend/careers_build.py`，离线脚本共用。
- **模型链**：`MODEL_CHAIN` 链首切到 OpenCode Go 网关的 `glm-5.3-flash` → `qwen3.8-flash`（OpenAI 兼容 + `x-opencode-session` 头），原链保留兜底。`parse_resume` / `critique` / 起标题的 pin 未动。
- **部署前置**：Worker secret 需 `OPENCODE_API_KEY`；离线 `.env` 已有 `opencode_apiKey`。

## 1. 产品方向（已定，见 `product.md`）

- 人群：算法 / 分析 / AI 开发方向的泛求职人群。
- 形态：无人看管 SaaS，注册 → 传简历 → 选方向 → 直接用。
- 商业模式：19.9 元 / 30 天月会员，不自动续费；简历诊断 9.9 元，30 天内开会员可抵扣。
- 核心卖点：追问挖经历、招聘方视角筛简历、简历归用户、Career 级建模。
- 当前定位：验证 + 案例 + 获客的小而美产品，不以规模化为目标。

## 2. 本轮完成

- 产品方向固化为 `product.md`；README / tech_doc / workflow / dev_log / data/README 同步。
- 离线岗位池管线打通：
  - BOSS 搜索（登录态 Chrome）→ 多公司岗位
  - 美团 / 字节 / NielsenIQ / Amazon 直连 API
  - BOSS 详情 JD 抓取（277 条）
  - 规则分类 → 分层采样 → 公司归并/类型/规模
- 最终样本：**254 条，212 家 canonical 公司**，13 细分 / 4 family。
- 文档：`market_sampling.md`、`market_sampling_plan.md`、`tech_doc.md` 已更新；`market_plan.md` / `market_pipeline.md` 归入 `docs/market/`。

## 3. 岗位池现状（最重要）

最终样本：`market/sampled_final/all_enriched.jsonl`

- 条数：254；canonical 公司：212
- JD 覆盖：description 248/254，requirement 238/254
- 城市档：一线 129 / 二线 78 / 三线 35 / 海外 5 / unknown 7
- 公司类型：创业/中小 106、民营 96、民营互联网 31、外企 14、国企/科研 7
- 规模：小 110 / 中 87 / 大 39 / unknown 18
- 方向条数：AI 44、数据分析 39、CV 32、NLP 28、推荐 26、商业 20、AI Infra 16、运筹 12、数据运营 9、自驾 8、语音 8、DS 7、MLE 5
- 非目标岗残留：0；`needs_review`：59

## 4. 来源策略（已写进文档）

- **中文广度主源：BOSS 搜索**（登录态 Chrome，关键词 × 城市，多公司）。推荐流排除（账号画像驱动、不可复现）。
- **直连 API**：美团、字节、NielsenIQ/SmartRecruiters、Amazon。
- **官网 / ATS**：定向补充（外企、特定格子），不逐家硬啃。
- 原则：用尽量少的适配器覆盖足够的 grid，不追求覆盖所有公司。

## 5. 脚本与运行

主管线脚本（`scripts/`）：

| 脚本 | 作用 |
|---|---|
| `market_common.py` | JSONL / manifest / raw / HTTP 共用 |
| `collect_boss.py` | BOSS 搜索（CDP，被动旁听） |
| `collect_market.py` | 美团/字节/NIQ/Amazon（HTTP） |
| `fetch_boss_details.py` | BOSS 详情 JD（CDP） |
| `classify_market.py` | 13 细分 / 4 family 规则分类 |
| `sample_market.py` | 方向配额 + 城市分层 + 公司上限 + 非目标过滤 |
| `enrich_market.py` | 公司归并 / 类型 / 规模 |

一次性探针在 `scripts/probes/`，不属于主管线。

完整命令见 `docs/market/market_pipeline.md`。顺序：

```bash
# 采集
python3 scripts/market/collect_boss.py --keywords "..." --cities "上海,北京" --pages 1 --sleep 5
python3 scripts/market/collect_market.py --sources meituan,bytedance,smartrecruiters,amazon

# 分类 + 首轮采样
python3 scripts/market/classify_market.py
python3 scripts/market/sample_market.py

# 详情 JD
python3 scripts/market/fetch_boss_details.py --skip-existing --limit 80

# 合并 JD → 重分类 → 最终采样（详情/补采在 clean_jd 统一合并）
python3 scripts/market/classify_market.py --normalized market/classified_input --out market/classified_sample
python3 scripts/market/sample_market.py --input market/classified_sample/all.jsonl --out market/sampled_final

# 公司类型/归并
python3 scripts/market/enrich_market.py
```

## 6. 运行前置（容易踩坑）

- BOSS 需要**已登录 Chrome 在 9222**，profile：`~/.boss-zhipin-scraper/chrome-profile`。
  启动：
  ```bash
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    --remote-debugging-port=9222 \
    --user-data-dir="$HOME/.boss-zhipin-scraper/chrome-profile" \
    --no-first-run --no-default-browser-check https://www.zhipin.com/
  ```
  登录过期就重新登录；不要在 profile 被占用时再跑 `setup_boss.sh`。
- 本环境 `ALL_PROXY=socks://127.0.0.1:8119` 会让 `requests` 连 localhost 失败。跑 CDP 脚本时：
  ```bash
  env -u ALL_PROXY -u all_proxy NO_PROXY=127.0.0.1,localhost python3 scripts/...
  ```
- 外企 API（NIQ/Amazon）走 HTTP 代理 `http://127.0.0.1:8118`。
- Python 需要 `requests`、`websocket-client`（vendor CDP 依赖）。

## 7. 文档

已更新：
- `product.md`
- `README.md` / `tech_doc.md` / `workflow.md` / `dev_log.md` / `data/README.md`
- `market_sampling.md` / `market_sampling_plan.md` / `market_source_probe.md`
- `market/market_plan.md` / `market/market_pipeline.md`（已移入 docs/market/）

## 8. 未完成 / 已知问题

1. **稀疏方向**：MLE 5、DS 7、语音/自驾 8，公司数偏少。
2. **LLM 复核**：59 条 `needs_review` 未处理。
3. **方向配额**来自样本计数，不是外部市场锚点；规模偏中小（小 110 / 中 87 / 大 39）。
4. **公司类型是启发式**，不是工商登记；Amazon/AWS、华为已归并，其余未全量 canonical。
5. **BOSS 依赖登录态**，有反爬/ToS 风险；正式产品需评估替代/付费数据。
6. **Worker/共享池**：Jobs 已用共享池；Career 生成已进 Worker（`/api/careers/generate`）。仍需线上冒烟。

## 9. 下一步建议（按优先级）

1. 补稀疏方向：MLE / DS / 语音 / 自驾，增加关键词和城市（武汉、南京、西安、苏州、广州）。
2. LLM 复核 59 条 `needs_review`，校正少量跨方向。
3. 引入外部锚点/权重，按市场分布重采，修规模偏中小。
4. 线上冒烟 Career 生成与模型链（`/api/careers/generate`、`OPENCODE_API_KEY`）。
5. 对外企/国企格子，按需补定向官网/ATS 适配器。

## 10. 不要做的事

- **不要手改 `data/` 下 JSON**；`data/` 是事实源，默认只读，写入只走指定脚本。
- **不要用 BOSS 推荐流**做用户无关池（账号画像驱动、不可复现）。
- **不要手改 `market/` 产物**；重跑脚本生成。
- **不要把 `market/` 提交进 git**（已在 `.gitignore`）。
- **不要把公司类型当权威结论**；它是启发式。

## 11. 快速验证

```bash
python3 -m py_compile scripts/*.py scripts/probes/*.py
python3 scripts/market/enrich_market.py      # 读 sampled_final/all.jsonl，写 all_enriched + summary
```

当前仓库有未提交的文档/脚本改动；`market/` 被 gitignore，脚本和根目录文档是新增/修改状态。新 session 先 `git status` 和 `git diff --stat` 看清楚再提交。
