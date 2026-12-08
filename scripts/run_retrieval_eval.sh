#!/bin/sh
# 在 dify-api 容器里运行检索评测，结果写到 04_评测/检索评测_<标签>.csv
# 用法：bash scripts/run_retrieval_eval.sh <标签> [题号,题号...]
# 临时改 Top K：TOP_K=5 bash scripts/run_retrieval_eval.sh <标签>
set -e
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${1:-latest}"
C=dify-api-1
docker cp "$ROOT/scripts/retrieval_eval.py" $C:/tmp/retrieval_eval.py
docker cp "$ROOT/01_制度/入职材料补交管理办法_v2.0.md" $C:/tmp/policy.md
docker cp "$ROOT/04_评测/制度问答测试题.csv" $C:/tmp/questions.csv
docker exec -w /app/api -e PYTHONPATH=/app/api -e TOP_K="${TOP_K:-}" $C .venv/bin/python /tmp/retrieval_eval.py \
  /tmp/policy.md /tmp/questions.csv /tmp/retrieval_result.csv "${2:-}" 2>&1 | grep -v "HTTP Request\|Warning\|warn("
docker cp $C:/tmp/retrieval_result.csv "$ROOT/04_评测/检索评测_${TAG}.csv"
docker exec -u root $C rm -f /tmp/retrieval_eval.py /tmp/policy.md /tmp/questions.csv /tmp/retrieval_result.csv
echo "结果已保存：04_评测/检索评测_${TAG}.csv"
