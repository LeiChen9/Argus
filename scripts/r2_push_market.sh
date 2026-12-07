#!/bin/bash
# scripts/r2_push_market.sh —— 把离线共享岗位池推上 R2，供 Worker 的 /api/jobs 读取。
#
# 共享池是全局的，不进任何用户命名空间：R2 key 固定 _shared/market_jobs.jsonl。
# 源是采样产出的社招主池；改完 market/sampled_final 后重跑本脚本即可。
set -euo pipefail

REMOTE="r2:argus-data"
SRC="market/sampled_final/all_social.jsonl"
cd "$(dirname "$0")/.."

rclone copyto --progress "$SRC" "$REMOTE/_shared/market_jobs.jsonl"

echo "推送完成：_shared/market_jobs.jsonl"
