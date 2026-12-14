"""API REST para os agentes: cadastro, sinal de vida, resultados assíncronos e download de anexos.

Autenticação por `Authorization: Bearer <token do agente>` (sem sessão nem CSRF).
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from sinergia_comum.config import carregar

from .. import arquivos, bd, seguranca
from ..agentes import cadastro, resultados

rotas = APIRouter(tags=["agentes"])


def _bearer(request: Request) -> str | None:
    h = request.headers.get("authorization", "")
    return h[7:] if h.lower().startswith("bearer ") else None


@rotas.post("/agentes/registrar")
async def registrar(request: Request):
    dados = await request.json()
    try:
        return cadastro.registrar(str(dados.get("codigo_registro", "")), dados.get("cartao") or {}, dados.get("endereco") or {})
    except cadastro.CadastroRecusado as exc:
        return JSONResponse({"erro": str(exc)}, status_code=403)


@rotas.post("/agentes/{agente}/sinal")
async def sinal(agente: str, request: Request):
    if cadastro.agente_do_token(_bearer(request), agente) != agente:
        return JSONResponse({"erro": "token inválido"}, status_code=401)
    dados = await request.json() if await request.body() else {}
    return {"situacao": cadastro.sinal(agente, dados)}


@rotas.post("/agentes/resultados")
async def receber_resultado(request: Request):
    agente = cadastro.agente_do_token(_bearer(request))
    if not agente:
        return JSONResponse({"erro": "token inválido"}, status_code=401)
    if bd.valor("SELECT situacao FROM configuracao.agente WHERE agente = :a", a=agente) != "APROVADO":
        return JSONResponse({"erro": "agente não aprovado"}, status_code=403)
    try:
        dados = await request.json()
    except ValueError:
        return JSONResponse({"erro": "corpo não é JSON"}, status_code=422)
    try:
        return resultados.receber(dados, agente)
    except resultados.ResultadoRecusado as exc:
        return JSONResponse({"erro": exc.mensagem, "detalhes": exc.detalhes}, status_code=exc.status)


def link_arquivo(id_arquivo: int) -> str:
    """Link temporário (15 min) para o agente baixar o anexo."""
    return f"{carregar().a0_url_interna}/arquivos/{id_arquivo}?token={seguranca.gerar('arquivo', id_arquivo, 900)}"


@rotas.get("/arquivos/{id_arquivo}")
def baixar_arquivo(id_arquivo: int, token: str = ""):
    if not seguranca.conferir("arquivo", id_arquivo, token):
        return JSONResponse({"erro": "link inválido ou vencido"}, status_code=403)
    a = bd.linha("SELECT * FROM orquestracao.arquivo WHERE id_arquivo = :i", i=id_arquivo)
    if not a:
        return JSONResponse({"erro": "arquivo não encontrado"}, status_code=404)
    caminho = arquivos.caminho_arquivo(a["caminho"])
    if not caminho.is_file():
        return JSONResponse({"erro": "arquivo sumiu do volume"}, status_code=404)
    return FileResponse(caminho, media_type=a["mime"], filename=a["nome_original"])
