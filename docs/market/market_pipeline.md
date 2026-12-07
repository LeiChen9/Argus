# market/

离线岗位池产物。**只落盘、不入库**——根目录 `.gitignore` 已忽略 `market/`。

## 来源策略

- **中文广度**：BOSS 搜索（登录态 Chrome 9222）为主，按关键词 × 城市采多家公司。
- **直连 API**：美团、字节、NielsenIQ/SmartRecruiters、Amazon。
- **猎聘（CDP 旁听）**：登录态 Chrome，`collect_liepin.py`，补中国外企（药企/快消/咨询/银行）DS，含 `requireWorkYears`。
- **官网 / ATS**：Workday 等多次 429，暂不接；BOSS 推荐流排除（账号画像驱动、不可复现）。

## 目录

```
market/
  raw/<source>/<name>_p<page>.json      # 原始响应
  normalized/<source>.jsonl             # 归一化岗位
  details/boss.jsonl                    # BOSS 详情 JD
  details/smartrecruiters.jsonl         # NIQ 详情 JD
  classified/rules/*.jsonl              # 规则分类
  classified/all.jsonl, summary.json
  classified_input/sample.jsonl         # 样本 + JD，待重分类
  sampled/all.jsonl, all_with_jd.jsonl  # 首轮样本 / 合并 JD 后
  sampled_final/all_enriched.jsonl      # 最终样本（类型/规模/归并）
  sampled_final/review.jsonl            # needs_review 人工复核判定
  sampled_final/topup.jsonl             # 补采清单（API + 猎聘）
  sampled_final/all_clean.jsonl         # 清洗后全量（含 exp_band）
  sampled_final/all_social.jsonl        # 社招主池
  sampled_final/all_campus.jsonl        # 校招池
  manifest.json                         # 每次采集的源/关键词/条数/状态
```

## 主管线

```bash
# 1. BOSS 搜索（中文主源；需登录态 Chrome 在 9222）
env -u ALL_PROXY -u all_proxy NO_PROXY=127.0.0.1,localhost \
  python3 scripts/market/collect_boss.py --keywords "数据分析,推荐算法" --cities "上海,北京" --pages 1 --sleep 5

# 2. 直连 API（美团/字节/NIQ/Amazon）
python3 scripts/market/collect_market.py --sources meituan,bytedance,smartrecruiters,amazon --pages 2 --page-size 20

# 3. 规则分类 + 首轮采样
python3 scripts/market/classify_market.py
python3 scripts/market/sample_market.py

# 4. 抓 BOSS 详情 JD（分批）
env -u ALL_PROXY -u all_proxy NO_PROXY=127.0.0.1,localhost \
  python3 scripts/market/fetch_boss_details.py --skip-existing --limit 80

# 5. 用 JD 重分类 → 最终采样（详情/补采在 clean_jd 统一合并）
python3 scripts/market/classify_market.py --normalized market/classified_input --out market/classified_sample
python3 scripts/market/sample_market.py --input market/classified_sample/all.jsonl --out market/sampled_final

# 6. 公司归并/类型/规模
python3 scripts/market/enrich_market.py

# 7. 猎聘补中国外企 DS（需登录态 Chrome 在 9222）
env -u ALL_PROXY -u all_proxy NO_PROXY=127.0.0.1,localhost \
  python3 scripts/market/collect_liepin.py --keywords "数据科学家" --detail --limit 15
#  按公司定向：--companies "阿斯利康,默沙东,辉瑞,雀巢,丝芙兰,百事"

# 8. 复核 + 清洗 + 补采合并 + 分池
python3 scripts/market/apply_review.py   # review.jsonl -> all_reviewed
python3 scripts/market/clean_jd.py       # 去噪声 + exp_band + city 回填 + 合并 topup -> all_clean/social/campus

# 9. 推共享池给线上 Jobs（R2 _shared/market_jobs.jsonl）
bash scripts/r2_push_market.sh
```

## 脚本

| 脚本 | 作用 |
|---|---|
| `collect_boss.py` | BOSS 搜索（CDP，被动旁听） |
| `collect_market.py` | 美团/字节/NIQ/Amazon（HTTP） |
| `collect_liepin.py` | 猎聘搜索+详情（CDP；补外企 DS；含年限） |
| `fetch_boss_details.py` | BOSS 详情 JD（CDP） |
| `market_cdp.py` | CDP 公共件：开页/抓响应/取渲染文本/滚动/关页 |
| `classify_market.py` | 13 细分 / 4 family 规则分类 |
| `sample_market.py` | 方向配额 + 城市分层 + 公司上限 + 非目标过滤 |
| `enrich_market.py` | 公司归并 / 类型 / 规模 |
| `apply_review.py` | 应用 `review.jsonl` 人工复核判定 |
| `clean_jd.py` | 去页脚/招聘者噪声、`exp_band` 分档、合并 topup、分 social/campus |
| `market_common.py` | JSONL / manifest / raw / HTTP 共用 |

一次性发现探针在 `scripts/probes/`，不属于主管线。

## 注意

- BOSS 需要登录态 Chrome 在 9222；登录过期就重新登录。
- 只读公开接口，不注入、不绕验证码；控制频率。
- 样本是快照，不是实时在招；刷新要重跑。
- `clean_jd.py` 会给 `city` 空的记录按 `location` 前缀补国内城市（带字母的记「海外」）；改完重推 R2。
- `data/` 是事实源，本目录不写 `data/`。
