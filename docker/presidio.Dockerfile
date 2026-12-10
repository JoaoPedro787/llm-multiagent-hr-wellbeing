# Imagem sinergia2-presidio: detector de dados sensíveis (Microsoft Presidio + spaCy em português).
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=America/Sao_Paulo
WORKDIR /app
COPY servicos/protecao/requirements.txt /tmp/requirements.txt
RUN uv pip install --system --no-cache -r /tmp/requirements.txt && useradd --uid 1000 sinergia
COPY servicos/protecao protecao
USER sinergia
HEALTHCHECK --interval=15s --timeout=4s --start-period=40s --retries=5 \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8300/saude', timeout=3)"
CMD ["uvicorn", "protecao.app:app", "--host", "0.0.0.0", "--port", "8300", "--no-access-log"]
