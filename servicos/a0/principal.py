"""Aplicação FastAPI do A0 — orquestrador do SinergIA 2.

Monta: arquivos estáticos, middleware (sessão + cabeçalhos de segurança), tratamento de erros,
rotas da API dos agentes e das páginas por perfil, o grafo da conversa (LangGraph), o agendador
e (quando `BACKEND_MODO_UNIFICADO=1`) os sub-apps embutidos de A1/A2/A3/Formulário/Presidio.
Observabilidade opcional (pacote sinergia_observabilidade): métricas na porta interna 9464 e traces no Langfuse.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import quote

import sinergia_observabilidade as obs
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sinergia_comum.config import carregar
from sinergia_comum.logs import configurar
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware

from . import bd
from .api import a3 as api_a3
from .api import agentes as api_agentes
from .autenticacao import sessao
from .autenticacao.permissoes import PrecisaCompletar, PrecisaEntrar
from .autenticacao.rotas import rotas as rotas_login
from .web import rotas_registradas
from .web.visual import BASE, pagina

log = configurar("a0")
obs.configurar("a0")  # observabilidade opcional (OBS_METRICAS / OBS_LANGFUSE); desligada = nada muda

CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
_SEM_SESSAO = ("/static", "/agentes/", "/arquivos/", "/saude", "/_agentes/", "/_protecao/", "/formulario-estresse")


class Sessao(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request.state.usuario = None
        if not request.url.path.startswith(_SEM_SESSAO):
            request.state.usuario = sessao.carregar(request.cookies.get(sessao.COOKIE))
        resposta = await call_next(request)
        resposta.headers.setdefault("X-Frame-Options", "DENY")
        resposta.headers.setdefault("X-Content-Type-Options", "nosniff")
        resposta.headers.setdefault("Referrer-Policy", "same-origin")
        if not request.url.path.startswith(("/docs", "/redoc", "/openapi", "/formulario-estresse")):
            resposta.headers.setdefault("Content-Security-Policy", CSP)
        if request.url.path.startswith("/static"):
            resposta.headers.setdefault("Cache-Control", "public, max-age=3600")
        return resposta


def _eh_api(request: Request) -> bool:
    return request.url.path.startswith(("/agentes/", "/arquivos/", "/api/")) or "application/json" in request.headers.get("accept", "")


def criar_app(modo: str | None = None) -> FastAPI:
    cfg_inicial = carregar()
    modo_efetivo = (modo or cfg_inicial.modo_app or "completo").lower()
    if modo_efetivo not in ("completo", "api", "web"):
        raise ValueError(f"SINERGIA_MODO_APP inválido: {modo_efetivo}")

    @asynccontextmanager
    async def ciclo(aplicacao: FastAPI):
        cfg = carregar()
        usa_api = modo_efetivo in ("completo", "api")
        tarefa_sinais: asyncio.Task | None = None
        async with AsyncExitStack() as stack:
            if usa_api:
                from .grafo import conversa

                conversa.iniciar()
                if cfg.backend_modo_unificado:
                    from . import embutidos

                    tarefa_sinais = await embutidos.iniciar(aplicacao, stack)
                if cfg.agendador_ativo:
                    from .agendador import agenda

                    agenda.iniciar()
            log.info("A0 no ar (ambiente %s, modo %s, unificado=%s)", cfg.ambiente, modo_efetivo, cfg.backend_modo_unificado)
            try:
                yield
            finally:
                if tarefa_sinais is not None:
                    tarefa_sinais.cancel()
                    await asyncio.gather(tarefa_sinais, return_exceptions=True)
                if usa_api:
                    if cfg.agendador_ativo:
                        from .agendador import agenda

                        agenda.parar()
                    from .grafo import conversa

                    conversa.encerrar()
                obs.encerrar()

    aplicacao = FastAPI(
        title="SinergIA 2 — A0 (orquestrador)",
        version="0.1.0",
        lifespan=ciclo,
        description="API do orquestrador. As páginas do frontend estão em /; a API dos agentes em /agentes/*.",
    )
    aplicacao.add_middleware(Sessao)
    # Métricas HTTP e span nos RESULTADOS assíncronos dos agentes (só quando a observabilidade está ligada).
    obs.instrumentar_app(aplicacao, rastrear=("/agentes/resultados",))
    obs.registrar_verificacao("banco", lambda: bd.valor("SELECT 1"))

    @aplicacao.exception_handler(PrecisaEntrar)
    async def _precisa_entrar(request: Request, exc: PrecisaEntrar):
        if _eh_api(request):
            return JSONResponse({"erro": "entre no sistema"}, status_code=401)
        destino = f"/entrar?proximo={quote(request.url.path)}"
        if request.headers.get("hx-request"):
            return HTMLResponse("", status_code=401, headers={"HX-Redirect": destino})
        return RedirectResponse(destino, status_code=303)

    @aplicacao.exception_handler(PrecisaCompletar)
    async def _precisa_completar(request: Request, exc: PrecisaCompletar):
        if request.headers.get("hx-request"):
            return HTMLResponse("", status_code=403, headers={"HX-Redirect": exc.destino})
        return RedirectResponse(exc.destino, status_code=303)

    @aplicacao.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException):
        if _eh_api(request):
            return JSONResponse({"erro": exc.detail}, status_code=exc.status_code)
        if request.headers.get("hx-request"):
            return HTMLResponse(f'<p class="text-sm text-red-600">{exc.detail}</p>', status_code=exc.status_code,
                                headers={"X-Mensagem": quote(str(exc.detail))})
        titulos = {403: "Acesso negado", 404: "Página não encontrada"}
        return pagina(request, "paginas/erro.html", {"codigo": exc.status_code, "titulo_erro": titulos.get(exc.status_code, "Erro"),
                                                     "mensagem": exc.detail if exc.status_code != 404 else "O endereço não existe."},
                      status_code=exc.status_code)

    @aplicacao.get("/saude", tags=["saúde"])
    def saude():
        """Saúde do A0 (usada pelo healthcheck do contêiner/PaaS)."""
        cfg = carregar()
        try:
            bd.valor("SELECT 1")
            return {
                "ok": True,
                "servico": "a0",
                "banco": "ok",
                "modo_db": cfg.db_modo,
                "modo_app": modo_efetivo,
                "modo_unificado": cfg.backend_modo_unificado,
            }
        except Exception as exc:  # noqa: BLE001
            return JSONResponse({"ok": False, "servico": "a0", "banco": str(exc)[:200]}, status_code=503)

    if modo_efetivo in ("completo", "api"):
        aplicacao.include_router(api_agentes.rotas)
        aplicacao.include_router(api_a3.rotas)
        if cfg_inicial.backend_modo_unificado:
            from . import embutidos

            embutidos.montar(aplicacao)

    if modo_efetivo in ("completo", "web"):
        aplicacao.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
        aplicacao.include_router(rotas_login)
        for r in rotas_registradas():
            aplicacao.include_router(r)

    logging.getLogger("a0").info("rotas carregadas (modo=%s)", modo_efetivo)
    return aplicacao


app = criar_app()
