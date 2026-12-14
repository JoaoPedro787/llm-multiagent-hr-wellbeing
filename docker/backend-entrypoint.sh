#!/bin/sh
set -eu

PORTA_EFETIVA="${PORT:-${PORTA:-8000}}"
export PORT="$PORTA_EFETIVA"

if [ -z "${A0_URL_INTERNA:-}" ]; then
  export A0_URL_INTERNA="http://127.0.0.1:${PORTA_EFETIVA}"
fi

if [ "${RODAR_DB_INIT_NO_BOOT:-0}" = "1" ]; then
  python -m db_init
fi

exec uvicorn a0.principal:app \
  --host 0.0.0.0 \
  --port "$PORTA_EFETIVA" \
  --proxy-headers \
  --forwarded-allow-ips='*'
