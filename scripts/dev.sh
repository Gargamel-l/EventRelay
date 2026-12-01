#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
export UV_CACHE_DIR="${UV_CACHE_DIR:-$PWD/.cache/uv}"

port="${PORT:-8000}"
if [[ ! -x .venv/bin/python ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --python '>=3.11' .venv
  else
    python3 -m venv .venv
  fi
fi

if [[ "${SKIP_INSTALL:-0}" != 1 ]]; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --python .venv/bin/python -e 'backend[dev]'
  else
    .venv/bin/python -m pip install -e 'backend[dev]'
  fi
  (
    cd frontend
    if [[ -f package-lock.json ]]; then npm ci; else npm install; fi
    npm run build
  )
fi
[[ -f frontend/dist/index.html ]] || { echo 'Dashboard build missing; run without SKIP_INSTALL=1.' >&2; exit 1; }
mkdir -p .eventrelay
export EVENTRELAY_DATABASE_URL='sqlite+aiosqlite:///./.eventrelay/local.db'
export EVENTRELAY_RABBITMQ_URL=''
export EVENTRELAY_EMBEDDED_WORKER=true
export EVENTRELAY_DEMO_MODE="${DEMO_MODE:-true}"
export EVENTRELAY_ALLOW_PRIVATE_URLS="${DEMO_MODE:-true}"
export EVENTRELAY_DEMO_RECEIVER_URL="http://127.0.0.1:${port}/demo/receiver"
export EVENTRELAY_FRONTEND_DIST="$PWD/frontend/dist"
export PYTHONPATH="$PWD/backend${PYTHONPATH:+:$PYTHONPATH}"
export EVENTRELAY_ADMIN_TOKEN="${EVENTRELAY_ADMIN_TOKEN:-$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')}"
printf '\nEventRelay: http://127.0.0.1:%s\nAdmin token: %s\n' "$port" "$EVENTRELAY_ADMIN_TOKEN"
printf 'Paste this token into the dashboard. Ctrl+C stops the server.\n'
printf 'Local mode: SQLite + embedded worker; Compose: PostgreSQL + RabbitMQ.\n\n'
exec .venv/bin/python -m uvicorn eventrelay.main:app --host 127.0.0.1 --port "$port"
