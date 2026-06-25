#!/bin/bash
# auth-check.sh — 掃所有帳號 auth 狀態;壞的(MISSING / ERR)互動式補 auth。
#
# 用法:
#   ./auth-check.sh            # 只檢查、列狀態
#   ./auth-check.sh --fix      # 檢查 + 對非 OK 帳號逐一跑 browser OAuth
#
# 帳號清單從 accounts.json / accounts.example.json 讀(與 ops / scan-inbox 同一 source）。
set -euo pipefail
cd "$(dirname "$0")"
PY=.venv/bin/python

ACCOUNTS=()
while IFS= read -r _a; do ACCOUNTS+=("$_a"); done \
  < <("$PY" -c "import ops; print('\n'.join(ops.ACCOUNTS))")

FIX="${1:-}"
BAD=()

echo "── auth 狀態(${#ACCOUNTS[@]} 帳號)──"
for a in "${ACCOUNTS[@]}"; do
  line=$("$PY" ops.py --account "$a" status 2>/dev/null) || line="auth: ERR(exec)"
  printf "%-28s %s\n" "$a" "$line"
  case "$line" in
    "auth: OK"*) ;;
    *) BAD+=("$a") ;;
  esac
done

if [ ${#BAD[@]} -eq 0 ]; then
  echo "── 全部 OK ──"
  exit 0
fi

echo ""
echo "── 需要 re-auth:${BAD[*]} ──"
if [ "$FIX" != "--fix" ]; then
  echo "跑 ./auth-check.sh --fix 逐一補 auth(會開 browser)"
  exit 1
fi

for a in "${BAD[@]}"; do
  echo ""
  echo "→ re-auth $a(browser 即將開啟;未驗證警告點 進階 → 前往)"
  "$PY" ops.py --account "$a" auth
done

echo ""
echo "── 補完重驗 ──"
exec "$0"
