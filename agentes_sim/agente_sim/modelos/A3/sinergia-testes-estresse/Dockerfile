FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo \
    PORTA=8200

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 1000 sinergia

COPY app ./app

USER sinergia
EXPOSE 8200

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:%s/saude' % os.environ.get('PORTA','8200'), timeout=4)" || exit 1

# Log de acesso registra apenas método, rota e status (nunca o corpo com as respostas).
CMD ["sh", "-c", "exec gunicorn --workers 2 --bind 0.0.0.0:${PORTA} --access-logfile - --access-logformat '%(t)s \"%(m)s %(U)s\" %(s)s %(L)ss' 'app.main:create_app()'"]
