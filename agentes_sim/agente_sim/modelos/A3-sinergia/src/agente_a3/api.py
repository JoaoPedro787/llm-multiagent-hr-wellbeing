"""API do A3 (FastAPI).

- A0 → A3: POST /tarefas (envelope sinergia/1) e /interno/* (Bearer com o token do cadastro);
- formulário → A3: /formulario/* (segredo A3_SEGREDO_FORMULARIO no cabeçalho);
- A3 → A0: cadastro, sinal de vida e aviso de oferta concluída.
Logs só com eventos técnicos: nunca resposta, escore ou classificação. Tabelas: ver regras.py, teste.py e saidas.py.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager

import httpx
from agente_sim.armazem import Armazem, agora
from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sinergia_contratos import Tarefa, acoes_do_agente, resultado_para
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from . import banco, config, legado, metricas, regras, saidas, teste
from .contratos import Conclusao, EstadoComunicacao, NovoEstado, PedidoColaborador, Requisicao, Token

log = logging.getLogger("agente_a3")
armazem: Armazem
transporte: httpx.AsyncBaseTransport | None = None  # os testes trocam por um transporte falso


# ------------------------------------------------------------------ cadastro no A0
def cartao() -> dict:
    return {"agente": "A3", "nome": "A3 — Acompanhamento", "versao": config.VERSAO, "protocolo": "sinergia/1", "transporte": "REST",
            "simulado": False, "modo": "automatico", "acoes": acoes_do_agente("A3")}


async def _cadastro(cliente: httpx.AsyncClient) -> bool:
    """Cadastra (se preciso) e manda o sinal de vida. True = está cadastrado."""
    token = armazem.get("token")
    if not token:
        r = await cliente.post(f"{config.A0_URL}/agentes/registrar", json={
            "codigo_registro": config.CODIGO_REGISTRO, "cartao": cartao(),
            "endereco": {"esquema": "http", "host": config.HOST_PUBLICO, "porta": config.PORTA}})
        if r.status_code >= 400:
            armazem.set("situacao", "recusado")
            return False
        token = r.json()["token"]
        armazem.set("token", token)
    r = await cliente.post(f"{config.A0_URL}/agentes/A3/sinal", headers={"Authorization": f"Bearer {token}"},
                           json={"versao": config.VERSAO, "modo": "automatico", "tarefas_pendentes": 0})
    if r.status_code in (401, 403, 404):
        armazem.set("token", None)
        armazem.set("situacao", "sem_cadastro")
        return False
    r.raise_for_status()
    armazem.set("situacao", r.json().get("situacao"))
    armazem.set("ultimo_sinal", agora())
    return True


async def _laco() -> None:
    """Sinal de vida e retenção do resultado."""
    async with httpx.AsyncClient(timeout=10, transport=transporte) as cliente:
        while True:
            espera = 10
            try:
                if await _cadastro(cliente):
                    espera = config.INTERVALO_SINAL
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                armazem.set("situacao", "sem_contato")
                log.warning("sem contato com o A0: %s", exc.__class__.__name__)
            try:
                await run_in_threadpool(teste.apagar_antigos)
            except SQLAlchemyError as exc:
                log.warning("retenção não executada: %s", exc.__class__.__name__)
            await asyncio.sleep(espera)


@asynccontextmanager
async def ciclo(app: FastAPI):
    global armazem
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    armazem = Armazem(os.path.join(config.PASTA_DADOS, "A3.sqlite3"))
    armazem.set("modo", "automatico")
    if not config.SEGREDO_FORMULARIO:
        log.error("A3_SEGREDO_FORMULARIO vazio: o link do teste fica desligado")
    tarefa = asyncio.create_task(_laco()) if os.environ.get("SEM_CADASTRO") != "1" else None
    yield
    if tarefa:
        tarefa.cancel()


app = FastAPI(title="SinergIA — A3 Acompanhamento", version=config.VERSAO, lifespan=ciclo)
metricas.registrar()


@app.exception_handler(RequestValidationError)
async def _invalido(request: Request, exc: RequestValidationError):
    """Erro de validação sem devolver o que foi enviado."""
    return JSONResponse({"erro": "pedido inválido", "campos": [".".join(map(str, e["loc"])) for e in exc.errors()]}, status_code=422)


@app.exception_handler(teste.LinkInvalido)
async def _link(request: Request, exc: teste.LinkInvalido):
    return JSONResponse({"erro": str(exc)}, status_code=410)


@app.exception_handler(regras.TransicaoInvalida)
async def _transicao(request: Request, exc: regras.TransicaoInvalida):
    return JSONResponse({"erro": str(exc)}, status_code=409)


# ------------------------------------------------------------------ autenticação
def _bearer_ok(request: Request) -> bool:
    token = armazem.get("token")
    return bool(token) and hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {token}".encode())


def so_a0(request: Request) -> None:
    if not _bearer_ok(request):
        raise HTTPException(401, "não autorizado")


def so_formulario(request: Request) -> None:
    enviado = request.headers.get("x-a3-segredo", "")
    if not config.SEGREDO_FORMULARIO or not hmac.compare_digest(enviado.encode(), config.SEGREDO_FORMULARIO.encode()):
        raise HTTPException(401, "não autorizado")


# ------------------------------------------------------------------ protocolo sinergia/1
@app.post("/tarefas")
async def receber_tarefa(request: Request):
    if not _bearer_ok(request):
        return JSONResponse({"erro": "não autorizado (token do agente ausente ou errado)"}, status_code=401)
    try:
        tarefa = Tarefa.model_validate(await request.json())
    except (ValidationError, ValueError):
        return JSONResponse({"erro": "envelope sinergia/1 inválido"}, status_code=422)
    if tarefa.destino != "A3":
        return JSONResponse({"erro": f"esta TAREFA é para o {tarefa.destino}, e eu sou o A3"}, status_code=422)
    if tarefa.acao in legado.ACOES:
        return JSONResponse(await run_in_threadpool(_legado, json.loads(tarefa.model_dump_json())))
    r = await run_in_threadpool(_acompanhar, tarefa)
    return JSONResponse(json.loads(r.model_dump_json()))


def _legado(t: dict) -> dict:
    """Mensagem repetida devolve o mesmo resultado, como no agente simulado."""
    existente = armazem.obter(t["id_mensagem"])
    if existente and existente.get("resultado"):
        return existente["resultado"]
    armazem.nova(t, "automatico")
    resultado = legado.responder(t)
    armazem.atualizar(t["id_mensagem"], status="respondida", resultado=resultado, enviado_em=agora())
    return resultado


def _acompanhar(tarefa: Tarefa):
    try:
        req = Requisicao.model_validate(tarefa.payload)
        if req.id_colaborador != tarefa.contexto.id_colaborador:
            raise ValueError("colaborador diferente da sessão")
    except ValueError:  # inclui ValidationError
        return resultado_para(tarefa, payload={"status": "erro_validacao", "acoes": [], "estado_registrado": {}})
    try:
        resposta = regras.processar(req)
    except SQLAlchemyError as exc:
        log.error("ação %s falhou: %s", req.intencao, exc.__class__.__name__)
        return resultado_para(tarefa, status="ERRO", erro={"codigo": "BANCO", "mensagem": "acompanhamento indisponível agora",
                                                           "reprocessavel": True})
    log.info("evento %s: %s", req.intencao, resposta.status)
    return resultado_para(tarefa, payload=resposta.model_dump(mode="json"))


@app.get("/saude")
def saude():
    try:
        with banco.transacao() as con:
            banco.linha(con, "SELECT 1 AS ok")
        ok = True
    except SQLAlchemyError:
        ok = False
    corpo = {"ok": ok, "agente": "A3", "versao": config.VERSAO, "modo": "automatico", "tarefas_pendentes": 0,
             "situacao_cadastro": armazem.get("situacao"), "banco": "ok" if ok else "indisponível"}
    return JSONResponse(corpo, status_code=200 if ok else 503)


@app.get("/cartao")
def ver_cartao():
    return cartao()


# ------------------------------------------------------------------ rotas internas (só o A0)
interno = APIRouter(prefix="/interno", dependencies=[Depends(so_a0)])


@interno.post("/ofertas/{id_oferta}/link")
def link(id_oferta: int, p: PedidoColaborador):
    return {"token": teste.gerar_link(id_oferta, p.id_colaborador)}


@interno.post("/ofertas/concluidas")
def concluidas(p: PedidoColaborador):
    return teste.concluidas(p.id_colaborador)


@interno.post("/ofertas/{id_oferta}/resultado")
def ver_resultado(id_oferta: int, p: PedidoColaborador, enviar: bool = False):
    return teste.resultado(id_oferta, p.id_colaborador, enviar=enviar)


@interno.post("/saidas")
def reservar_saidas():
    return saidas.reservar()


@interno.post("/comunicacoes/{id_comunicacao}/estado")
def estado_comunicacao(id_comunicacao: int, p: EstadoComunicacao):
    return {"ok": saidas.estado_email(id_comunicacao, p.estado, p.motivo, p.pode_repetir)}


@interno.post("/avisos/{id_notificacao}/enviado")
def aviso(id_notificacao: int):
    return {"ok": saidas.aviso_enviado(id_notificacao)}


@interno.get("/painel/{escopo}")
def painel(escopo: str):
    if escopo not in ("RH", "SAUDE"):
        raise HTTPException(404)
    return saidas.painel(escopo)


@interno.post("/consultas/{ident}/estado")
def estado_consulta(ident: int, p: NovoEstado):
    with banco.transacao() as con:
        regras.mudar_consulta(con, ident, p.estado, p.quem, p.data_hora)
    return {"ok": True}


@interno.post("/contatos/{ident}/estado/{escopo}")
def estado_contato(ident: int, escopo: str, p: NovoEstado):
    with banco.transacao() as con:
        if not banco.linha(con, "SELECT 1 AS ok FROM apoio.a3_contato WHERE id_contato = :i AND destino = :d", i=ident, d=escopo):
            raise HTTPException(404)
        regras.mudar_contato(con, ident, p.estado, p.quem)
    return {"ok": True}


app.include_router(interno)

# ------------------------------------------------------------------ formulário do teste
formulario = APIRouter(prefix="/formulario", dependencies=[Depends(so_formulario)])


@formulario.post("/validar")
def validar(p: Token):
    teste.validar(p.token)
    return {"ok": True}


@formulario.post("/concluir")
def concluir(p: Conclusao, fundo: BackgroundTasks):
    fundo.add_task(avisar_a0, teste.concluir(p.token, p.classificacao))
    return {"ok": True}


async def avisar_a0(oferta: dict) -> None:
    """Avisa o A0 para mostrar o resultado na conversa. Se falhar, o A0 descobre sozinho quando a pessoa voltar ao chat."""
    try:
        async with httpx.AsyncClient(timeout=10, transport=transporte) as c:
            r = await c.post(f"{config.A0_URL}/agentes/a3/oferta-concluida", json=oferta,
                             headers={"Authorization": f"Bearer {armazem.get('token')}"})
        if r.status_code >= 400:
            log.warning("o A0 recusou o aviso de oferta concluída: HTTP %s", r.status_code)
    except httpx.HTTPError as exc:
        log.warning("aviso de oferta concluída não chegou ao A0: %s", exc.__class__.__name__)


app.include_router(formulario)
