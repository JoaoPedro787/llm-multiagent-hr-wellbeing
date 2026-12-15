"""Montagem opcional dos serviços auxiliares (A1, A2, A3, Formulário A3 e Presidio) no mesmo processo ASGI.

Usado quando `BACKEND_MODO_UNIFICADO=1` para permitir deploy do Backend como um único serviço PaaS.
Cada agente continua usando o protocolo REST `sinergia/1` e o mesmo cadastro em `configuracao.agente`
(com `modo='EMBUTIDO'` e `prefixo='/_agentes/<id>'`), podendo ser substituído individualmente por um
serviço externo apenas definindo `A1_URL`, `A2_URL`, `A3_URL` ou `PRESIDIO_URL`.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
import secrets
import sys
from collections.abc import Callable
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sinergia_comum.bd import url_psycopg
from sinergia_comum.config import carregar
from sinergia_contratos import Tarefa, acoes_do_agente
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware

from .agentes import cadastro

log = logging.getLogger("a0.embutidos")
RAIZ = Path(__file__).resolve().parents[2]
_PREFIXOS_INTERNOS = ("/_agentes/", "/_protecao/")
_IPS_LOCAIS = {"127.0.0.1", "::1", "localhost"}


def _acrescentar_sys_path(caminho: Path) -> None:
    s = str(caminho)
    if caminho.exists() and s not in sys.path:
        # Sempre append para preservar prioridade de `pacotes/sinergia_contratos` da raiz.
        sys.path.append(s)


def _pasta_gravavel(padrao: str, fallback: str) -> str:
    for candidato in (padrao, fallback):
        if not candidato:
            continue
        p = Path(candidato)
        try:
            p.mkdir(parents=True, exist_ok=True)
            return str(p)
        except OSError:
            continue
    return fallback


def _eh_requisicao_interna(request: Request) -> bool:
    if request.headers.get("x-forwarded-for") or request.headers.get("forwarded"):
        return False
    host = request.client.host if request.client else ""
    return host in _IPS_LOCAIS


class ProtecaoRotasInternas(BaseHTTPMiddleware):
    """Impede acesso externo direto a `/_agentes/*` e `/_protecao/*` no Backend unificado."""

    async def dispatch(self, request: Request, call_next):
        if request.url.path.startswith(_PREFIXOS_INTERNOS) and not _eh_requisicao_interna(request):
            return JSONResponse({"erro": "rota interna restrita"}, status_code=403)
        return await call_next(request)


def _criar_app_simulado(agente: str) -> FastAPI:
    from agente_sim import modelos

    nomes = {
        "A1": "A1 — Recepção de atestados (simulado)",
        "A2": "A2 — Bem-estar e orientação (simulado)",
        "A3": "A3 — Apoio, prazos e alertas (simulado)",
    }
    sub = FastAPI(title=f"SinergIA {agente} embutido (simulado)", docs_url=None, redoc_url=None, openapi_url=None)
    sub.state.token = ""

    def _cartao() -> dict:
        return {
            "agente": agente,
            "nome": nomes.get(agente, agente),
            "versao": "0.1.0-embutido-sim",
            "protocolo": "sinergia/1",
            "transporte": "REST",
            "simulado": True,
            "modo": "automatico",
            "acoes": acoes_do_agente(agente),
        }

    @sub.get("/saude")
    def saude():
        return {"ok": True, "agente": agente, "modo": "automatico", "tarefas_pendentes": 0}

    @sub.get("/cartao")
    def cartao():
        return _cartao()

    @sub.post("/tarefas")
    async def tarefas(request: Request):
        enviado = request.headers.get("authorization", "")
        esperado = f"Bearer {sub.state.token}"
        if not sub.state.token or not secrets.compare_digest(enviado, esperado):
            raise HTTPException(401, "token inválido")
        try:
            t = Tarefa.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise HTTPException(422, f"tarefa inválida: {exc}") from None
        return await run_in_threadpool(modelos.responder, agente, t.model_dump(mode="json"))

    sub.state._cartao_fn = _cartao
    return sub


def _carregar_a1(perfil: str, porta: int) -> tuple[FastAPI, Callable[[str], None]]:
    if perfil == "simulado":
        app_a1 = _criar_app_simulado("A1")
        return app_a1, lambda tok: setattr(app_a1.state, "token", tok)
    try:
        _acrescentar_sys_path(RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A1-sinergia" / "src")
        os.environ.setdefault("A1_DATABASE_DSN", url_psycopg("a1_recepcao"))
        os.environ.setdefault("A1_MODO_LLM", "groq" if os.environ.get("GROQ_API_KEY") else "mock")
        os.environ.setdefault("POLITICA_CID", "nao_extrair")
        os.environ.setdefault("WHO_ICD_ENABLED", "false")
        os.environ.setdefault("A1_ARQUIVO_TOKEN", "/tmp/sinergia/a1_token")
        amostra = RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A1-sinergia" / ".storage" / "atestados" / "atestado_sem_cid_crm.pdf"
        if amostra.is_file():
            os.environ.setdefault("A1_AMOSTRA_TESTE", str(amostra))
        mod = importlib.import_module("sinergia.agentes.a1_recepcao.api_a0")
        app_a1 = mod.criar_app()
        app_a1.state._cartao_fn = mod.cartao

        def _injetar(tok: str) -> None:
            app_a1.state.token = tok
            app_a1.state.url = os.environ.get("A0_URL_INTERNA", f"http://127.0.0.1:{porta}").rstrip("/")
            app_a1.state.situacao = "APROVADO"

        return app_a1, _injetar
    except Exception as exc:  # noqa: BLE001 — fallback seguro para modo simulado se faltar dependência
        log.warning("A1 real indisponível (%s); usando A1 simulado", exc)
        app_a1 = _criar_app_simulado("A1")
        return app_a1, lambda tok: setattr(app_a1.state, "token", tok)


def _carregar_a2(perfil: str) -> tuple[FastAPI, Callable[[str], None]]:
    if perfil == "simulado":
        app_a2 = _criar_app_simulado("A2")
        return app_a2, lambda tok: setattr(app_a2.state, "token", tok)
    try:
        a2_raiz = RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A2-sinergia"
        _acrescentar_sys_path(a2_raiz / "src")
        if "EMBEDDINGS_PROVEDOR" not in os.environ:
            if os.environ.get("EMBEDDINGS_API_KEY"):
                os.environ["EMBEDDINGS_PROVEDOR"] = "api"
            elif perfil == "completo":
                os.environ["EMBEDDINGS_PROVEDOR"] = "sentence_transformers"
            else:
                os.environ["EMBEDDINGS_PROVEDOR"] = "hashing"
        pasta_dados = _pasta_gravavel(os.environ.get("A2_PASTA_DADOS", ""), "/tmp/sinergia/a2_dados")
        os.environ.setdefault("A2_ESTADO_API", str(Path(pasta_dados) / "api_a0.sqlite3"))
        os.environ.setdefault("INTERACOES_DB_URL", "sqlite:///" + (Path(pasta_dados) / "interacoes.db").as_posix())
        os.environ.setdefault("RAG_PASTA_BASES", str(a2_raiz / "bases_pdf"))
        indice_padrao = a2_raiz / "indice_local"
        if (indice_padrao / "indice.json").exists():
            os.environ.setdefault("RAG_INDICE_LOCAL", str(indice_padrao))
        else:
            os.environ.setdefault("RAG_INDICE_LOCAL", _pasta_gravavel("", "/tmp/sinergia/a2_indice"))
        mod = importlib.import_module("agente_a2.api_a0")
        app_a2 = mod.app
        app_a2.state._cartao_fn = mod.cartao

        def _injetar(tok: str) -> None:
            app_a2.state.protocolo.salvar_token(tok)
            app_a2.state.protocolo.situacao = "APROVADO"

        return app_a2, _injetar
    except Exception as exc:  # noqa: BLE001
        log.warning("A2 real indisponível (%s); usando A2 simulado", exc)
        app_a2 = _criar_app_simulado("A2")
        return app_a2, lambda tok: setattr(app_a2.state, "token", tok)


def _carregar_a3(porta: int) -> tuple[FastAPI, Callable[[str], None]] | None:
    try:
        _acrescentar_sys_path(RAIZ / "agentes_sim")
        _acrescentar_sys_path(RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A3-sinergia" / "src")
        os.environ["PASTA_DADOS"] = _pasta_gravavel(os.environ.get("PASTA_DADOS", "/dados"), "/tmp/sinergia/a3_dados")
        os.environ.setdefault("A0_URL", f"http://127.0.0.1:{porta}")
        os.environ.setdefault("SEM_CADASTRO", "1")
        mod = importlib.import_module("agente_a3.api")
        mod.config.A0_URL = os.environ.get("A0_URL_INTERNA", f"http://127.0.0.1:{porta}").rstrip("/")
        app_a3 = mod.app
        app_a3.state._cartao_fn = mod.cartao

        def _injetar(tok: str) -> None:
            mod.armazem.set("token", tok)
            mod.armazem.set("situacao", "APROVADO")

        return app_a3, _injetar
    except Exception as exc:  # noqa: BLE001
        log.warning("A3 real indisponível (%s); usando A3 simulado", exc)
        app_a3 = _criar_app_simulado("A3")
        return app_a3, lambda tok: setattr(app_a3.state, "token", tok)


def _montar_formulario_a3(app: FastAPI, porta: int) -> None:
    if os.environ.get("SINERGIA_URL_FORMULARIO", "").strip():
        return
    try:
        from a2wsgi import WSGIMiddleware

        pasta_form = RAIZ / "agentes_sim" / "agente_sim" / "modelos" / "A3" / "sinergia-testes-estresse"
        _acrescentar_sys_path(pasta_form)
        if not os.environ.get("A3_API_URL"):
            a3_ext = os.environ.get("A3_URL", "").strip().rstrip("/")
            os.environ["A3_API_URL"] = a3_ext or f"http://127.0.0.1:{porta}/_agentes/a3"
        mod = importlib.import_module("app.main")
        app.mount("/formulario-estresse", WSGIMiddleware(mod.create_app()))
        log.info("formulário A3 montado em /formulario-estresse")
    except Exception as exc:  # noqa: BLE001
        log.warning("formulário A3 não montado (%s)", exc)


def _montar_presidio(app: FastAPI, porta: int) -> FastAPI | None:
    cfg = carregar()
    presidio_url = os.environ.get("PRESIDIO_URL", "").strip()
    eh_externo = bool(presidio_url and urlsplit(presidio_url).hostname not in (None, "presidio", "127.0.0.1", "localhost"))
    if not cfg.presidio_embutido or eh_externo:
        return None
    try:
        _acrescentar_sys_path(RAIZ / "servicos")
        mod = importlib.import_module("protecao.app")
        os.environ["PRESIDIO_URL"] = f"http://127.0.0.1:{porta}/_protecao"
        app.mount("/_protecao", mod.app)
        log.info("Presidio montado em /_protecao")
        return mod.app
    except Exception as exc:  # noqa: BLE001
        log.warning("Presidio embutido indisponível (%s)", exc)
        return None


def montar(app: FastAPI) -> list[dict]:
    """Monta sub-apps embutidos no FastAPI antes do startup e devolve a lista para inicialização."""
    cfg = carregar()
    porta = cfg.porta
    montados: list[dict] = []
    app.add_middleware(ProtecaoRotasInternas)

    if not os.environ.get("A1_URL", "").strip():
        app_a1, inj_a1 = _carregar_a1(cfg.agentes_perfil, porta)
        app.mount("/_agentes/a1", app_a1)
        montados.append({"agente": "A1", "prefixo": "/_agentes/a1", "app": app_a1, "injetar": inj_a1})

    if not os.environ.get("A2_URL", "").strip():
        app_a2, inj_a2 = _carregar_a2(cfg.agentes_perfil)
        app.mount("/_agentes/a2", app_a2)
        montados.append({"agente": "A2", "prefixo": "/_agentes/a2", "app": app_a2, "injetar": inj_a2})

    if not os.environ.get("A3_URL", "").strip():
        res_a3 = _carregar_a3(porta)
        if res_a3 is not None:
            app_a3, inj_a3 = res_a3
            app.mount("/_agentes/a3", app_a3)
            montados.append({"agente": "A3", "prefixo": "/_agentes/a3", "app": app_a3, "injetar": inj_a3})

    _montar_formulario_a3(app, porta)
    presidio_app = _montar_presidio(app, porta)
    app.state._embutidos_config = {"itens": montados, "presidio": presidio_app}
    return montados


async def _laco_sinais(agentes: list[str]) -> None:
    while True:
        await asyncio.sleep(50)
        try:
            await run_in_threadpool(cadastro.renovar_sinais, agentes)
        except Exception as exc:  # noqa: BLE001
            log.warning("falha ao renovar sinais dos embutidos: %s", exc)


async def iniciar(app: FastAPI, stack: AsyncExitStack) -> asyncio.Task | None:
    """Inicia lifespans dos sub-apps montados, registra tokens no banco e inicia batimento local."""
    info = getattr(app.state, "_embutidos_config", None) or {}
    itens: list[dict] = info.get("itens") or []
    presidio_app: FastAPI | None = info.get("presidio")
    cfg = carregar()
    porta = cfg.porta

    # Evita que sub-apps (A1/A2) disparem loops externos de cadastro durante o startup embutido.
    a0_url_anterior = os.environ.pop("A0_URL", None)
    sem_cad_anterior = os.environ.get("SEM_CADASTRO")
    os.environ["SEM_CADASTRO"] = "1"
    try:
        for item in itens:
            sub = item["app"]
            await stack.enter_async_context(sub.router.lifespan_context(sub))
        if presidio_app is not None:
            await stack.enter_async_context(presidio_app.router.lifespan_context(presidio_app))
    finally:
        if a0_url_anterior is not None:
            os.environ["A0_URL"] = a0_url_anterior
        if sem_cad_anterior is None:
            os.environ.pop("SEM_CADASTRO", None)
        else:
            os.environ["SEM_CADASTRO"] = sem_cad_anterior

    agentes_ativos: list[str] = []
    for item in itens:
        sub = item["app"]
        cartao = sub.state._cartao_fn()
        tok = await run_in_threadpool(
            cadastro.registrar_embutido,
            item["agente"],
            cartao,
            porta,
            item["prefixo"],
            auto_aprovar=cfg.agentes_auto_aprovar,
        )
        item["injetar"](tok)
        agentes_ativos.append(item["agente"])
        log.info("agente %s embutido pronto em %s", item["agente"], item["prefixo"])

    if not agentes_ativos:
        return None
    return asyncio.create_task(_laco_sinais(agentes_ativos))
