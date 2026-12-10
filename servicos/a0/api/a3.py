"""Aviso do A3: a pessoa terminou o teste. O A0 põe o resultado na conversa (o chat atualiza a cada 2 s)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from .. import bd
from ..agentes import a3, cadastro
from ..grafo import acompanhamento, mensagens
from .agentes import _bearer

rotas = APIRouter(tags=["agentes"])


class Oferta(BaseModel):
    id_oferta: int
    id_colaborador: int
    id_conversa: int


def _entregar(o: Oferta) -> bool:
    id_usuario = bd.valor("SELECT id_usuario FROM cadastro.usuario WHERE id_colaborador = :c AND ativo", c=o.id_colaborador)
    if not id_usuario:
        return False
    return acompanhamento.publicar_resultado(o.id_oferta, o.id_colaborador, mensagens.conversa_ativa(id_usuario)["id_conversa"])


@rotas.post("/agentes/a3/oferta-concluida")
async def oferta_concluida(o: Oferta, request: Request):
    if cadastro.agente_do_token(_bearer(request), "A3") != "A3":
        return JSONResponse({"erro": "token inválido"}, status_code=401)
    if bd.valor("SELECT situacao FROM configuracao.agente WHERE agente = 'A3'") != "APROVADO":
        return JSONResponse({"erro": "agente não aprovado"}, status_code=403)
    try:
        return {"ok": True, "novo": await run_in_threadpool(_entregar, o)}
    except (a3.A3Indisponivel, a3.A3Recusou) as exc:
        return JSONResponse({"erro": str(exc)}, status_code=409)
