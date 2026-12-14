"""Acompanhamento (A3) nas páginas: link do teste para o colaborador e o painel de RH e Saúde Ocupacional.

O RH vê os pedidos de contato dele; as consultas e os contatos de saúde, só o responsável da Saúde Ocupacional
(A3_SAUDE_OCUPACIONAL_LOGIN). Os dados vêm do A3; aqui se grava só orquestracao.log_acesso.
"""

from __future__ import annotations

import os
from datetime import datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sinergia_comum.config import carregar
from sinergia_comum.tempo import FUSO

from .. import auditoria, fundo
from ..agentes import a3
from ..autenticacao.permissoes import csrf, exigir
from ..entrega import acompanhamento as saidas
from .visual import com_aviso, pagina

rotas = APIRouter(dependencies=[Depends(csrf)])
EQUIPE = exigir("RH", "TST")


@rotas.get("/chat/teste/{id_oferta}")
def abrir_teste(id_oferta: int, request: Request, u: dict = Depends(exigir("COLABORADOR"))):
    """Confere a sessão, pede ao A3 um link novo e leva ao formulário pelo mesmo endereço que a pessoa usou."""
    try:
        token = a3.pedir(f"/ofertas/{id_oferta}/link", {"id_colaborador": u["id_colaborador"]})["token"]
    except a3.A3Recusou:
        return com_aviso(RedirectResponse("/chat", status_code=303), "info", "Este teste já foi enviado ou não está mais disponível.")
    except a3.A3Indisponivel:
        return com_aviso(RedirectResponse("/chat", status_code=303), "erro", "O teste está indisponível agora. Tente de novo em alguns minutos.")
    base = (os.environ.get("SINERGIA_URL_FORMULARIO") or "").rstrip("/")
    if not base:
        if carregar().backend_modo_unificado:
            base = "/formulario-estresse"
        else:
            base = f"{request.url.scheme}://{request.url.hostname}:{os.environ.get('A3_FORMULARIO_PORTA') or 8200}"
    return RedirectResponse(f"{base}/?t={token}", status_code=303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _escopo(u: dict) -> str:
    if u["perfil"] == "RH":
        return "RH"
    if u["id_usuario"] == saidas.responsavel_saude():
        return "SAUDE"
    raise HTTPException(403, "Só o responsável da Saúde Ocupacional pode ver esta página.")


@rotas.get("/acompanhamento")
def tela(request: Request, u: dict = Depends(EQUIPE)):
    escopo = _escopo(u)
    try:
        dados, erro = a3.pedir(f"/painel/{escopo}", metodo="GET"), None
    except (a3.A3Indisponivel, a3.A3Recusou):
        dados, erro = {"contatos": [], "consultas": []}, "O A3 está fora do ar agora."
    auditoria.acesso("ACOMPANHAMENTO_VISTO", id_usuario=u["id_usuario"], login=u["login"], detalhe={"escopo": escopo})
    return pagina(request, "paginas/acompanhamento.html", {"escopo": escopo, "erro": erro, **dados})


def _mudar(u: dict, caminho: str, corpo: dict):
    try:
        a3.pedir(caminho, corpo | {"quem": u["login"]})
    except a3.A3Recusou as exc:
        return com_aviso(RedirectResponse("/acompanhamento", status_code=303), "erro", f"Não foi possível: {exc}.")
    except a3.A3Indisponivel:
        return com_aviso(RedirectResponse("/acompanhamento", status_code=303), "erro", "O A3 está fora do ar agora.")
    auditoria.acesso("ACOMPANHAMENTO_ALTERADO", id_usuario=u["id_usuario"], login=u["login"], detalhe={"item": caminho})
    fundo.enviar(saidas.processar)
    return com_aviso(RedirectResponse("/acompanhamento", status_code=303), "ok", "Atualizado.")


@rotas.post("/acompanhamento/consultas/{ident}")
def mudar_consulta(ident: int, estado: str = Form(...), data_hora: str = Form(""), u: dict = Depends(EQUIPE)):
    if _escopo(u) != "SAUDE":
        raise HTTPException(403, "Só a Saúde Ocupacional atualiza consultas.")
    if estado not in ("agendado", "realizado", "cancelado"):
        raise HTTPException(400, "Estado inválido.")
    corpo: dict = {"estado": estado}
    if estado == "agendado":
        try:
            corpo["data_hora"] = datetime.fromisoformat(data_hora).replace(tzinfo=FUSO).isoformat()
        except ValueError:
            return com_aviso(RedirectResponse("/acompanhamento", status_code=303), "erro", "Informe a data e a hora.")
    return _mudar(u, f"/consultas/{ident}/estado", corpo)


@rotas.post("/acompanhamento/contatos/{ident}")
def mudar_contato(ident: int, estado: str = Form(...), u: dict = Depends(EQUIPE)):
    return _mudar(u, f"/contatos/{ident}/estado/{_escopo(u)}", {"estado": estado})
