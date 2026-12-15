# Imagem unificada do Backend (Frente 2) para Render / Railway / Fly.io.
# Perfis:
#   - simulado: A0 + agentes simulados + Formulário A3 (MLP NumPy)
#   - enxuto (padrão): A0 + A1 + A2 (embeddings via API ou hashing, sem PyTorch) + A3 + Formulário A3 (MLP)
#   - completo: inclui OCR local (RapidOCR/PyMuPDF), embeddings locais (PyTorch CPU) e Presidio + spaCy PT-BR

# Estágio 1: compila o Tailwind v4 standalone (fallback caso alguém acesse o Backend direto).
FROM python:3.12-slim AS tailwind
ARG TAILWIND_VERSAO=v4.3.5
ADD https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSAO}/tailwindcss-linux-x64 /usr/local/bin/tailwindcss
RUN chmod +x /usr/local/bin/tailwindcss
WORKDIR /src
COPY servicos/a0 servicos/a0
COPY agentes_sim/agente_sim/templates agentes_sim/agente_sim/templates
RUN tailwindcss -i servicos/a0/static/css/entrada.css -o /saida/app.css --minify

# Estágio 2: aplicação Python.
FROM python:3.12-slim
ARG BACKEND_PERFIL=enxuto

RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-client curl \
 && if [ "$BACKEND_PERFIL" = "completo" ]; then apt-get install -y --no-install-recommends libgl1 libglib2.0-0; fi \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo \
    PORT=8000 \
    BACKEND_MODO_UNIFICADO=1 \
    AGENTES_PERFIL=${BACKEND_PERFIL} \
    PASTA_ARQUIVOS=/tmp/sinergia/arquivos \
    PASTA_BACKUPS=/tmp/sinergia/backups

WORKDIR /app
COPY pyproject.toml uv.lock .python-version README.md ./
RUN if [ "$BACKEND_PERFIL" = "simulado" ]; then \
      uv sync --frozen --no-dev --extra app --no-install-project && \
      uv pip install --no-cache a2wsgi flask; \
    else \
      uv sync --frozen --no-dev --extra app --extra nuvem --extra ocr --no-install-project; \
    fi

RUN if [ "$BACKEND_PERFIL" = "completo" ]; then \
      uv sync --frozen --no-dev --extra app --extra nuvem --extra ocr --no-install-project && \
      uv pip install --no-cache --index-url https://download.pytorch.org/whl/cpu 'torch==2.10.0+cpu' && \
      uv pip install --no-cache 'sentence-transformers>=3.0' && \
      uv pip install --no-cache 'presidio-analyzer==2.2.366' 'presidio-anonymizer==2.2.366' 'spacy==3.8.21' \
        'https://github.com/explosion/spacy-models/releases/download/pt_core_news_md-3.8.0/pt_core_news_md-3.8.0-py3-none-any.whl'; \
    fi

COPY pacotes pacotes
COPY servicos servicos
COPY db db
COPY agentes_sim agentes_sim
COPY --from=tailwind /saida/app.css servicos/a0/static/css/app.css

RUN if [ "$BACKEND_PERFIL" = "simulado" ]; then \
      uv sync --frozen --no-dev --extra app; \
    elif [ "$BACKEND_PERFIL" = "completo" ]; then \
      uv sync --frozen --no-dev --extra app --extra nuvem --extra ocr; \
    else \
      uv sync --frozen --no-dev --extra app --extra nuvem --extra ocr; \
    fi

COPY docker/backend-entrypoint.sh /usr/local/bin/backend-entrypoint.sh
RUN chmod +x /usr/local/bin/backend-entrypoint.sh \
 && mkdir -p /tmp/sinergia/arquivos /tmp/sinergia/backups

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS "http://127.0.0.1:${PORT:-8000}/saude" || exit 1

ENTRYPOINT ["/usr/local/bin/backend-entrypoint.sh"]
