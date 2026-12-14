"""API interna do Presidio (contêiner `presidio` ou serviço auxiliar). Quem chama: só o A0 (servicos/a0/protecao).

Nunca grava nem registra em log o texto recebido. Não acessa o banco.
Quando `PRESIDIO_TOKEN` está definida, exige `Authorization: Bearer <token>` em `/detectar` e `/testar`.
"""

from __future__ import annotations

import hmac
import os
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import detectores


@asynccontextmanager
async def ciclo(app: FastAPI):
    detectores.detectar("aquecimento")
    yield


app = FastAPI(title="SinergIA — proteção de dados", lifespan=ciclo, docs_url=None, redoc_url=None, openapi_url=None)


def _exigir_token(request: Request) -> None:
    esperado = os.environ.get("PRESIDIO_TOKEN", "").strip()
    if not esperado:
        return
    auth = request.headers.get("authorization", "")
    enviado = auth[7:] if auth.lower().startswith("bearer ") else ""
    if not enviado or not hmac.compare_digest(enviado, esperado):
        raise HTTPException(status_code=401, detail="token inválido")


class Textos(BaseModel):
    textos: list[str] = Field(max_length=200)


class Texto(BaseModel):
    texto: str = Field(max_length=5000)


@app.exception_handler(RequestValidationError)
async def _invalido(request: Request, exc: RequestValidationError):
    return JSONResponse({"erro": "pedido inválido"}, status_code=422)  # sem devolver o que foi enviado


@app.get("/saude")
def saude():
    return {"ok": True, "servico": "presidio"}


@app.post("/detectar", dependencies=[Depends(_exigir_token)])
def detectar(p: Textos):
    """Para cada texto, os tipos encontrados e quantos. Nunca o valor."""
    saida = []
    for t in p.textos:
        contagem: dict[str, int] = {}
        for a in detectores.detectar(t[:20000]):
            contagem[a["tipo"]] = contagem.get(a["tipo"], 0) + 1
        saida.append(contagem)
    return saida


@app.post("/testar", dependencies=[Depends(_exigir_token)])
def testar(p: Texto):
    achados = detectores.detectar(p.texto)
    return {"mascarado": detectores.mascarar(p.texto, achados), "achados": [{"tipo": a["tipo"], "confianca": a["confianca"]} for a in achados]}
