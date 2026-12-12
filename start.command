#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  chosen="${REFUND_PYTHON:-}"
  if [ -z "$chosen" ]; then
    for candidate in python3.12 python3.11 python3; do
      if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3,11))'; then
        chosen="$candidate"; break
      fi
    done
  fi
  if [ -z "$chosen" ]; then echo "Python 3.11 이상을 설치한 뒤 다시 실행해 주세요." >&2; exit 1; fi
  "$chosen" -m venv .venv
fi
if ! .venv/bin/python -c 'import fastapi, uvicorn, playwright, mcp, boto3, psycopg, claude_agent_sdk' 2>/dev/null; then
  .venv/bin/python -m pip install -r requirements.txt
fi
if [ -z "${REFUND_BROWSER:-}" ] && [ ! -x "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ]; then
  .venv/bin/python -m playwright install chromium
fi
port="${REFUND_PORT:-18765}"
export REFUND_INTERNAL_ORIGIN="http://127.0.0.1:$port"
echo "환불 검증실  $REFUND_INTERNAL_ORIGIN"
exec .venv/bin/python -m uvicorn refundqa.app:app --host 127.0.0.1 --port "$port" --no-access-log
