#!/usr/bin/env bash
set -euo pipefail

API_URL="${API_URL:-http://localhost:8000}"

echo "==> Submitting sample ad remix job..."
RESP=$(curl -s -X POST "${API_URL}/jobs" \
  -H "Content-Type: application/json" \
  -d @scripts/sample_request.json)

echo "Response: ${RESP}"
JOB_ID=$(python3 -c "import sys, json; print(json.loads('${RESP}')['job_id'])")

echo "==> Polling job_id=${JOB_ID} ..."
for i in {1..30}; do
  STATUS_JSON=$(curl -s "${API_URL}/jobs/${JOB_ID}")
  STATE=$(python3 -c "import sys, json; d=json.loads(sys.stdin.read()); print(d['status'])" <<< "${STATUS_JSON}")
  echo "  [${i}] status=${STATE}"
  if [[ "${STATE}" == "COMPLETED" || "${STATE}" == "FAILED" ]]; then
    echo ""
    echo "==> Final Job Output:"
    python3 -m json.tool <<< "${STATUS_JSON}"
    break
  fi
  sleep 2
done
