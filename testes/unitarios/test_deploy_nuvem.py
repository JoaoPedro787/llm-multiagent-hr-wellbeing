"""Testes unitários das abstrações para deploy web em 3 frentes (Frontend, Backend unificado e Supabase/Neon)."""

from __future__ import annotations

import importlib
import json
import math
import sys
import types
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

RAIZ = Path(__file__).resolve().parents[2]


# --------------------------------------------------------------------------- Frente 3: Banco gerenciado
def test_bd_url_modo_papeis_preservado(monkeypatch):
    from sinergia_comum import bd

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_DIRETA", raising=False)
    monkeypatch.delenv("DB_MODO", raising=False)
    monkeypatch.setenv("DB_HOST", "db")
    monkeypatch.setenv("DB_PORTA", "5432")
    monkeypatch.setenv("DB_NOME", "sinergia")
    monkeypatch.setenv("SENHA_PAPEIS", "segredo")

    assert bd.url("a0_orquestrador") == "postgresql+psycopg://a0_orquestrador:segredo@db:5432/sinergia"
    assert bd.url_psycopg("a0_orquestrador") == "postgresql://a0_orquestrador:segredo@db:5432/sinergia"


def test_bd_url_modo_gerenciado_supabase_e_neon(monkeypatch):
    from sinergia_comum import bd

    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@aws-0.pooler.supabase.com:6543/postgres")
    monkeypatch.setenv("DATABASE_URL_DIRETA", "postgresql://user:pass@db.projeto.supabase.co:5432/postgres")
    monkeypatch.setenv("DATABASE_URL_A3", "postgresql://a3:p@ep-cool.neon.tech:5432/neondb?sslmode=verify-full")
    monkeypatch.delenv("DB_MODO", raising=False)
    monkeypatch.delenv("DB_SSLMODE", raising=False)

    u_pool = bd.url("a0_orquestrador")
    assert u_pool.startswith("postgresql+psycopg://user:pass@aws-0.pooler.supabase.com:6543/postgres")
    assert "sslmode=require" in u_pool

    u_direta = bd.url_psycopg(direta=True)
    assert u_direta == "postgresql://user:pass@db.projeto.supabase.co:5432/postgres?sslmode=require"

    u_a3 = bd.url("a3_apoio")
    assert "sslmode=verify-full" in u_a3
    assert "ep-cool.neon.tech" in u_a3


def test_db_init_migrar_pula_permissoes_no_modo_gerenciado(monkeypatch):
    from db_init import migrar

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@ep-x.neon.tech/db")
    executados: list[str] = []

    class _ResultadoFake:
        def all(self):
            return []

    class _ConFake:
        def execute(self, stmt, params=None):
            executados.append(str(stmt))
            return _ResultadoFake()

    monkeypatch.setattr(migrar, "_executar_arquivo", lambda con, caminho: executados.append(caminho.name))
    novas = migrar.aplicar(_ConFake())

    assert "0012_deploy_nuvem.sql" in novas
    assert "permissoes.sql" not in executados


def test_migracao_0012_tem_comentario_na_view():
    sql = (RAIZ / "db" / "migracoes" / "0012_deploy_nuvem.sql").read_text(encoding="utf-8")
    assert "COMMENT ON VIEW configuracao.vw_agente" in sql
    assert "'EMBUTIDO'" in sql
    assert "parametro_sistema" in sql


# --------------------------------------------------------------------------- Frente 2: Embeddings API & Presidio
def test_a2_api_embedder_batch_e_normalizacao(monkeypatch):
    a2_src = str(RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A2-sinergia" / "src")
    if a2_src not in sys.path:
        sys.path.append(a2_src)
    from agente_a2.rag import embeddings

    chamadas: list[dict] = []

    def responder(req: httpx.Request) -> httpx.Response:
        corpo = json.loads(req.content)
        chamadas.append({"url": str(req.url), "auth": req.headers.get("authorization"), "corpo": corpo})
        # Retorna em ordem invertida para validar ordenação por `index` e normalização L2.
        n = len(corpo["input"])
        data = [{"index": i, "embedding": [3.0, 4.0, 0.0]} for i in reversed(range(n))]
        return httpx.Response(200, json={"data": data})

    monkeypatch.setattr(embeddings, "transporte_http", httpx.MockTransport(responder))
    emb = embeddings.criar_embedder(
        "api",
        "gemini-embedding-001",
        3,
        url_base="https://generativelanguage.googleapis.com/v1beta/openai",
        api_key="chave-teste",
    )
    vetores = emb.embed_documentos(["doc 1", "doc 2"])
    assert len(vetores) == 2
    assert math.isclose(vetores[0][0], 0.6, rel_tol=1e-6)
    assert math.isclose(vetores[0][1], 0.8, rel_tol=1e-6)
    assert chamadas[0]["auth"] == "Bearer chave-teste"
    assert chamadas[0]["url"].endswith("/embeddings")

    q = emb.embed_consulta("férias")
    assert len(q) == 3 and math.isclose(sum(x * x for x in q), 1.0, rel_tol=1e-6)


def test_a2_api_embedder_exige_chave():
    a2_src = str(RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A2-sinergia" / "src")
    if a2_src not in sys.path:
        sys.path.append(a2_src)
    from agente_a2.rag.embeddings import criar_embedder

    with pytest.raises(ValueError, match="EMBEDDINGS_API_KEY"):
        criar_embedder("api", "text-embedding-3-small", 384, api_key="")


def test_presidio_token_opcional(monkeypatch):
    servicos_dir = str(RAIZ / "servicos")
    if servicos_dir not in sys.path:
        sys.path.append(servicos_dir)
    detectores_stub = types.SimpleNamespace(
        detectar=lambda texto: [{"tipo": "CPF", "confianca": 1.0, "inicio": 0, "fim": 3}],
        mascarar=lambda texto, achados: "[CPF]",
    )
    monkeypatch.setitem(sys.modules, "protecao.detectores", detectores_stub)
    sys.modules.pop("protecao.app", None)
    protecao_app = importlib.import_module("protecao.app")
    from a0 import protecao as a0_protecao

    cliente = TestClient(protecao_app.app)
    monkeypatch.delenv("PRESIDIO_TOKEN", raising=False)
    assert cliente.post("/detectar", json={"textos": ["123"]}).status_code == 200

    monkeypatch.setenv("PRESIDIO_TOKEN", "segredo-presidio")
    assert cliente.get("/saude").status_code == 200
    assert cliente.post("/detectar", json={"textos": ["123"]}).status_code == 401
    assert cliente.post("/detectar", json={"textos": ["123"]}, headers={"Authorization": "Bearer segredo-presidio"}).status_code == 200

    # Cliente no A0 envia Authorization: Bearer quando PRESIDIO_TOKEN está preenchida
    headers_vistos: list[str | None] = []

    def mock_presidio(req: httpx.Request) -> httpx.Response:
        headers_vistos.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setenv("PRESIDIO_URL", "https://presidio.interno.example")
    monkeypatch.setattr(a0_protecao, "transporte", httpx.MockTransport(mock_presidio))
    assert a0_protecao.no_ar() is True
    assert headers_vistos == ["Bearer segredo-presidio"]


# --------------------------------------------------------------------------- Frente 2: Cadastro, E-mail, Arquivos, App & Formulário A3
def test_cadastro_url_base_com_prefixo_e_portas_padrao():
    from a0.agentes import cadastro

    assert cadastro.url_base({"esquema": "http", "host": "127.0.0.1", "porta": 8000, "prefixo": "/_agentes/a1"}) == "http://127.0.0.1:8000/_agentes/a1"
    assert cadastro.url_base({"esquema": "https", "host": "a1.exemplo.com", "porta": 443, "prefixo": ""}) == "https://a1.exemplo.com"
    assert cadastro.url_base({"esquema": "http", "host": "a1-sinergia", "porta": 8101}) == "http://a1-sinergia:8101"


def test_email_modo_log_nao_abre_socket(monkeypatch):
    from a0.entrega import email

    monkeypatch.setattr(email.bd, "valor", lambda *a, **k: None)
    monkeypatch.setenv("SMTP_MODO", "log")
    msg_id = email.enviar("pessoa@horizonte.example", "Assunto", "Corpo")
    assert msg_id.startswith("<") and msg_id.endswith(">")
    ok, msg = email.testar()
    assert ok is True and "modo log" in msg


def test_arquivos_fallback_para_tmp(monkeypatch, tmp_path):
    from a0 import arquivos

    monkeypatch.setenv("PASTA_ARQUIVOS", "/proc/sinergia-nao-gravavel/arquivos")
    pasta = arquivos.pasta_base()
    assert pasta == Path("/tmp/sinergia/arquivos")
    assert pasta.is_dir()


def test_criar_app_modos_e_bloqueio_rotas_internas(monkeypatch):
    from a0 import bd, principal

    monkeypatch.setenv("BACKEND_MODO_UNIFICADO", "1")
    monkeypatch.setenv("AGENTES_PERFIL", "simulado")
    monkeypatch.setattr(bd, "valor", lambda *a, **k: 1)

    app_unificado = principal.criar_app("completo")
    c = TestClient(app_unificado)
    # TestClient usa client.host == "testclient" (não loopback real), portanto é bloqueado como externo.
    r1 = c.get("/_agentes/a1/saude")
    assert r1.status_code == 403
    r_saude = c.get("/saude")
    assert r_saude.status_code == 200
    assert r_saude.json()["modo_unificado"] is True

    app_web = principal.criar_app("web")
    rotas_web = set(app_web.openapi()["paths"])
    assert "/entrar" in rotas_web
    assert "/agentes/registrar" not in rotas_web

    app_api = principal.criar_app("api")
    rotas_api = set(app_api.openapi()["paths"])
    assert "/agentes/registrar" in rotas_api
    assert "/entrar" not in rotas_api


def test_embutidos_carrega_agentes_reais_sem_conflito_de_contratos(monkeypatch, tmp_path):
    from a0 import embutidos

    monkeypatch.setenv("EMBEDDINGS_PROVEDOR", "hashing")
    monkeypatch.setenv("PASTA_DADOS", str(tmp_path / "a3_dados"))
    monkeypatch.setenv("RAG_INDICE_LOCAL", str(tmp_path / "a2_indice"))
    app_a1, _ = embutidos._carregar_a1("enxuto", 8000)
    app_a2, _ = embutidos._carregar_a2("enxuto")
    res_a3 = embutidos._carregar_a3(8000)
    assert res_a3 is not None
    app_a3, _ = res_a3

    assert app_a1.state._cartao_fn()["simulado"] is False
    assert app_a2.state._cartao_fn()["simulado"] is False
    assert app_a3.state._cartao_fn()["simulado"] is False


def test_formulario_a3_montado_em_subcaminho():
    from a2wsgi import WSGIMiddleware
    from fastapi import FastAPI

    pasta_form = str(RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A3" / "sinergia-testes-estresse")
    if pasta_form not in sys.path:
        sys.path.append(pasta_form)
    form_main = importlib.import_module("app.main")

    host = FastAPI()
    host.mount("/formulario-estresse", WSGIMiddleware(form_main.create_app()))
    c = TestClient(host)

    r_html = c.get("/formulario-estresse/")
    assert r_html.status_code == 200
    assert 'data-base-url="/formulario-estresse"' in r_html.text

    r_q = c.get("/formulario-estresse/api/questionario")
    assert r_q.status_code == 200 and "obrigatorias" in r_q.json()


def test_a2_garantir_indice_memoria_auto_ingere_e_reingere_se_dim_divergir(tmp_path):
    from datetime import date

    a2_raiz = RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A2-sinergia"
    a2_src = str(a2_raiz / "src")
    if a2_src not in sys.path:
        sys.path.append(a2_src)
    from agente_a2.rag.embeddings import HashingEmbedder
    from agente_a2.rag.ingestao import garantir_indice_memoria
    from agente_a2.rag.stores import StoreMemoria

    pasta_bases = a2_raiz / "bases_pdf"
    store = StoreMemoria(tmp_path / "idx")
    assert not store.bases_vigentes(date.today())

    rel1 = garantir_indice_memoria(store, HashingEmbedder(16), pasta_bases)
    assert rel1 is not None and len(store.bases_vigentes(date.today())) == 4
    assert len(store.trechos_vigentes(date.today())[0].embedding) == 16

    # Segunda chamada com mesma dimensão não reingere.
    assert garantir_indice_memoria(store, HashingEmbedder(16), pasta_bases) is None

    # Dimensão diferente (ex.: 16 -> 32) limpa e reingere automaticamente.
    rel2 = garantir_indice_memoria(store, HashingEmbedder(32), pasta_bases)
    assert rel2 is not None
    assert len(store.trechos_vigentes(date.today())[0].embedding) == 32
