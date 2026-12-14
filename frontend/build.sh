#!/usr/bin/env bash
set -euo pipefail

# Compila Tailwind CSS v4 e reúne todos os assets estáticos em frontend/public/
# para deploy na Edge CDN da Vercel ou Cloudflare Workers.

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
SAIDA="$RAIZ/frontend/public"
TAILWIND_VERSAO="${TAILWIND_VERSAO:-v4.3.5}"
TAILWIND_BIN="${TAILWIND_BIN:-}"

if [ -z "$TAILWIND_BIN" ]; then
  if command -v tailwindcss >/dev/null 2>&1; then
    TAILWIND_BIN="tailwindcss"
  elif [ -x "$HOME/.cache/sinergia2/tailwindcss" ]; then
    TAILWIND_BIN="$HOME/.cache/sinergia2/tailwindcss"
  else
    mkdir -p "$HOME/.cache/sinergia2"
    TAILWIND_BIN="$HOME/.cache/sinergia2/tailwindcss"
    curl -fsSL "https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSAO}/tailwindcss-linux-x64" -o "$TAILWIND_BIN"
    chmod +x "$TAILWIND_BIN"
  fi
fi

rm -rf "$SAIDA/static" "$SAIDA/formulario-estresse"
mkdir -p "$SAIDA/static/css" "$SAIDA/formulario-estresse/static"

cp -R "$RAIZ/servicos/a0/static/js" "$SAIDA/static/"
cp -R "$RAIZ/servicos/a0/static/fontes" "$SAIDA/static/"
cp -R "$RAIZ/servicos/a0/static/img" "$SAIDA/static/"
cp -R "$RAIZ/agentes_sim/agente_sim/modelos/A3/sinergia-testes-estresse/app/static/." "$SAIDA/formulario-estresse/static/"

"$TAILWIND_BIN" \
  -i "$RAIZ/servicos/a0/static/css/entrada.css" \
  -o "$SAIDA/static/css/app.css" \
  --minify

echo "Estáticos gerados em $SAIDA"
