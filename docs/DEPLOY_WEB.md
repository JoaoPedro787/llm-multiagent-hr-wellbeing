# Deploy Web em 3 Frentes — SinergIA 2

Este guia descreve como publicar o SinergIA 2 fora do Docker Compose local, separando a aplicação em **3 frentes independentes** (mais dois opcionais gerenciados/auxiliares quando necessário):

1. **Frente 3 — Banco de Dados (Supabase ou Neon)**: PostgreSQL gerenciado.
2. **Frente 2 — Backend / API Unificado (Render, Railway ou Fly.io)**: único serviço ASGI consolidando `A0` + `A1` + `A2` + `A3` + `Formulário A3 (MLP NumPy)`.
3. **Frente 1 — Frontend (Vercel ou Cloudflare Workers)**: CDN para `/static/*` (Tailwind v4) + Edge BFF proxy *same-origin* preservando Jinja2 + HTMX, cookies `HttpOnly` e CSRF.
4. **Opcionais**:
   - **Embeddings neurais do A2 via API** (`EMBEDDINGS_PROVEDOR=api` com Gemini/OpenAI — evita instalar PyTorch no Backend).
   - **Presidio (detecção de dados sensíveis)**: como serviço auxiliar privado (`docker/presidio.Dockerfile` + `PRESIDIO_TOKEN`) ou embutido com `BACKEND_PERFIL=completo`.
   - **Observabilidade (Langfuse Cloud)**: via variáveis `OBS_LANGFUSE=1` + `LANGFUSE_*`.

> **Importante**: o ambiente local (`docker-compose.yml`, `agentes_sim/docker-compose.yml` e `Makefile`) continua intacto para desenvolvimento e testes.

---

## Arquitetura das 3 Frentes

```text
Navegador
   │  HTTPS (mesma origem: cookies HttpOnly + CSRF + HTMX)
   ▼
[Frente 1: Frontend — Vercel / Cloudflare]
   ├── /static/* e /formulario-estresse/static/*  ──► servidos pela Edge CDN
   ├── /_agentes/* e /_protecao/*                ──► bloqueados na borda (403)
   └── demais rotas                              ──► BFF Proxy -> BACKEND_URL
                                                          │
                                                          ▼
[Frente 2: Backend Unificado — Render / Railway / Fly.io]
   ├── A0 (FastAPI + LangGraph + APScheduler)
   ├── /_agentes/a1 (A1-Sinergia)         [loopback interno, protocolo sinergia/1]
   ├── /_agentes/a2 (A2-Sinergia + API)   [loopback interno, protocolo sinergia/1]
   ├── /_agentes/a3 (A3-Acompanhamento)   [loopback interno, protocolo sinergia/1]
   └── /formulario-estresse (MLP NumPy)   [WSGI montado sob o mesmo domínio]
                                                          │
                                                          ▼
[Frente 3: Banco Gerenciado — Supabase / Neon]
   ├── DATABASE_URL        (pooler em Transaction Mode para queries SQLAlchemy)
   └── DATABASE_URL_DIRETA (conexão direta/sessão para db_init e LangGraph)
```

---

## Passo 1 — Frente 3: Banco de Dados (Supabase ou Neon)

1. Crie um projeto no **Supabase** ou **Neon**.
2. Copie **duas URLs** (consulte `.env.nuvem.example`):
   - **Supabase**:
     - `DATABASE_URL`: *Transaction pooler* (porta `6543`).
     - `DATABASE_URL_DIRETA`: *Direct connection* ou *Session pooler* (porta `5432`).
   - **Neon**:
     - `DATABASE_URL`: string *Pooled* (`-pooler` no host).
     - `DATABASE_URL_DIRETA`: string *Direct* (sem `-pooler` no host).
3. Defina `DB_MODO=gerenciado` e `DB_SSLMODE=require`.
4. Aplique as migrações (`0001` a `0012`) a partir da sua máquina ou do `preDeployCommand` do PaaS:

```bash
DB_MODO=gerenciado \
DATABASE_URL="postgresql://..." \
DATABASE_URL_DIRETA="postgresql://..." \
SEMEAR_DEMO=1 \
uv run --extra app python -m db_init
```

> No modo `gerenciado`, o `db_init` pula `papeis.py` e `db/permissoes.sql` (que requerem superusuário local) e grava `SINERGIA_DATA_REFERENCIA` em `cadastro.parametro_sistema` em vez de executar `ALTER DATABASE`.

---

## Passo 2 — Frente 2: Backend Unificado (Render / Railway / Fly.io)

### Opção A — Render (`render.yaml`)

1. Conecte o repositório no Render usando o arquivo `render.yaml` da raiz.
2. Preencha as variáveis secretas no painel do Render (`DATABASE_URL`, `DATABASE_URL_DIRETA`, `CHAVE_MESTRA`, `SEGREDO_SESSAO`, `A3_SEGREDO_FORMULARIO`, `GROQ_API_KEY`, `EMBEDDINGS_API_KEY`).
3. Após publicar o Frontend (Passo 3), preencha `SINERGIA_URL_PUBLICA` e `A0_URL_PUBLICA` com a URL final do Frontend (`https://...`).

### Opção B — Railway ou Fly.io

- Use o Dockerfile `docker/backend.Dockerfile` com `BACKEND_PERFIL=enxuto` (padrão).
- Configure as mesmas variáveis de ambiente de `.env.nuvem.example`.
- Se a plataforma não tiver `preDeployCommand`, defina `RODAR_DB_INIT_NO_BOOT=1` no primeiro deploy (e depois volte para `0`).
- Confira o healthcheck em `GET /saude`.

### Embeddings Neurais do A2 sem PyTorch

No perfil `enxuto`, o A2 usa busca semântica neural via API externa compatível com `/v1/embeddings`:

- **Google Gemini API**:
  - `EMBEDDINGS_PROVEDOR=api`
  - `EMBEDDINGS_URL_BASE=https://generativelanguage.googleapis.com/v1beta/openai`
  - `EMBEDDINGS_MODELO=gemini-embedding-001`
  - `EMBEDDINGS_DIM=768`
- **OpenAI**:
  - `EMBEDDINGS_PROVEDOR=api`
  - `EMBEDDINGS_URL_BASE=https://api.openai.com/v1`
  - `EMBEDDINGS_MODELO=text-embedding-3-small`
  - `EMBEDDINGS_DIM=384`

Sem `EMBEDDINGS_API_KEY`, o perfil `enxuto` usa automaticamente `hashing` + BM25 como fallback leve.

### Observação sobre anexos/atestados em disco

Por padrão, anexos enviados são gravados em `PASTA_ARQUIVOS` (`/tmp/sinergia/arquivos` quando não há disco persistente). Em PaaS com sistema de arquivos efêmero, anexe um **Persistent Disk** em `/dados/arquivos` para preservar novos uploads entre redeploys.

---

## Passo 3 — Frente 1: Frontend (Vercel ou Cloudflare)

### Vercel

1. Crie um novo projeto na Vercel apontando o **Root Directory** para `frontend`.
2. O arquivo `frontend/vercel.json` já define `buildCommand: bash build.sh` e `outputDirectory: public`.
3. Configure a variável de ambiente `BACKEND_URL` com a URL HTTPS do Backend (ex.: `https://sinergia-backend.onrender.com`, sem barra no final).
4. Faça o deploy.

### Cloudflare Workers (Static Assets)

1. Na pasta `frontend/`, gere os estáticos com `bash build.sh`.
2. Em `frontend/cloudflare/`, configure o segredo `BACKEND_URL` (`npx wrangler secret put BACKEND_URL`) e publique (`npx wrangler deploy`).

---

## Opcionais: Presidio e Langfuse Cloud

- **Presidio (detecção de dados sensíveis com spaCy PT-BR)**:
  - Suba `docker/presidio.Dockerfile` como serviço privado auxiliar (ex.: no Render `pserv` ou Railway privado) definindo um segredo forte em `PRESIDIO_TOKEN`.
  - No Backend, defina `PROTECAO_DADOS=1`, `PRESIDIO_URL=http://sinergia-presidio:8300` (ou URL privada do PaaS) e o mesmo `PRESIDIO_TOKEN`.
  - Em instâncias com **≥ 2 GB RAM**, também é possível embutir tudo buildando o Backend com `BACKEND_PERFIL=completo` e `PRESIDIO_EMBUTIDO=1`.
- **Langfuse Cloud**:
  - Crie um projeto no Langfuse Cloud e configure no Backend: `OBS_LANGFUSE=1`, `LANGFUSE_BASE_URL=https://cloud.langfuse.com`, `LANGFUSE_PUBLIC_KEY` e `LANGFUSE_SECRET_KEY`.

---

## Validação Local das 3 Frentes (Isolada do Ambiente Ativo)

Para testar a topologia completa sem interferir nos containers do `docker-compose.yml` ativo:

```bash
cp .env.nuvem.example .env.nuvem
# Preencha as chaves locais ou do Supabase/Neon no .env.nuvem
docker compose -f docker-compose.nuvem-local.yml --env-file .env.nuvem --profile db-local up --build
```

- Frontend (Caddy + estáticos): `http://localhost:18080`
- Backend direto (diagnóstico): `http://localhost:18000/saude`
- Confirme que `http://localhost:18080/_agentes/a1/saude` retorna HTTP `403`.
