"""Entrega as saídas do A3: e-mails ao colaborador e avisos no painel (RH e Saúde Ocupacional).

Quem chama: o job `saidas_a3` (a cada minuto) e o chat, logo depois de uma ação do A3.
Sem e-mail possível, o A3 recebe `falha_envio` com o motivo; nunca se marca como enviado o que não saiu.
Tabelas: orquestracao.entrega (grava), cadastro.usuario e colaborador (lê).
"""

from __future__ import annotations

import logging
import os

from .. import bd
from ..agentes import a3
from . import email as smtp
from . import servico as entrega

log = logging.getLogger("a0.entrega.a3")


def responsavel_saude() -> int | None:
    """Usuário TST que cuida da Saúde Ocupacional (A3_SAUDE_OCUPACIONAL_LOGIN)."""
    return bd.valor("SELECT id_usuario FROM cadastro.usuario WHERE login = :l AND perfil = 'TST' AND ativo",
                    l=os.environ.get("A3_SAUDE_OCUPACIONAL_LOGIN") or "tst")


def _enviar_email(e: dict) -> dict:
    c = bd.linha("""SELECT c.*, u.id_usuario FROM cadastro.colaborador c JOIN cadastro.usuario u USING (id_colaborador)
                    WHERE id_colaborador = :c AND u.ativo AND c.situacao = 'ATIVO'""", c=e["id_colaborador"])
    if not c:
        return {"estado": "falha_envio", "motivo": "colaborador inativo"}
    entrega.entregar_simples(c["id_usuario"], e["titulo"], e["texto"], origem=f"a3-comunicacao:{e['id_comunicacao']}", autor="A3")
    if not c["email"] or not c["email_confirmado_em"]:
        return {"estado": "falha_envio", "motivo": "e-mail ausente ou não confirmado (a mensagem ficou no painel)"}
    if c["preferencia_aviso"] != "PAINEL_EMAIL":
        return {"estado": "falha_envio", "motivo": "a pessoa escolheu receber só no painel"}
    if not smtp.config_smtp()["host"]:
        return {"estado": "falha_envio", "motivo": "sem provedor de e-mail configurado", "pode_repetir": True}
    try:
        smtp.enviar(c["email"], e["titulo"], e["texto"] + "\n\n— SinergIA · Metalúrgica Horizonte (mensagem automática, dados fictícios)")
    except OSError as exc:
        return {"estado": "falha_envio", "motivo": f"servidor de e-mail indisponível ({exc.__class__.__name__})", "pode_repetir": True}
    return {"estado": "enviado"}


def processar() -> str:
    try:
        saidas = a3.pedir("/saidas")
    except (a3.A3Indisponivel, a3.A3Recusou) as exc:
        return f"A3 indisponível: {exc}"
    enviados = 0
    for e in saidas["emails"]:
        r = _enviar_email(e)
        enviados += r["estado"] == "enviado"
        a3.pedir(f"/comunicacoes/{e['id_comunicacao']}/estado", r)
    for n in saidas["avisos"]:
        origem = f"a3-aviso:{n['id_notificacao']}"
        if n["destino"] == "RH":
            entrega.avisar_perfil("RH", n["titulo"], n["texto"], origem=origem)
        else:
            quem = responsavel_saude()
            if not quem:
                log.error("A3_SAUDE_OCUPACIONAL_LOGIN não aponta para um usuário TST ativo: aviso fica pendente")
                continue
            entrega.entregar_simples(quem, n["titulo"], n["texto"], tipo="alerta", origem=origem, autor="A3")
        a3.pedir(f"/avisos/{n['id_notificacao']}/enviado")
    return f"e-mails enviados: {enviados}/{len(saidas['emails'])} · avisos: {len(saidas['avisos'])}"
