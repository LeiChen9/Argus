# scripts/probes

一次性发现/验证探针，不属于岗位池主管线。

- `probe_smartrecruiters.py`：验证 SmartRecruiters 公开 API 的字段与复用。
- `probe_generic_cdp.py`：用 CDP 打开自建招聘站，旁听 XHR，找职位 JSON 接口。

主管线脚本在 `scripts/` 根目录：`collect_boss.py`、`collect_market.py`、
`fetch_boss_details.py`、`merge_details.py`、`classify_market.py`、
`sample_market.py`、`enrich_market.py`，共用 `market_common.py`。
