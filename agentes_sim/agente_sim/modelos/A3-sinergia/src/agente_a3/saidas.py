"""Saídas do A3: e-mails ao colaborador e avisos no painel. O A0 busca, entrega e devolve o estado.

Cada item é reservado por 5 minutos para dois processos não enviarem o mesmo. Quem chama: api.py.
Tabelas: apoio.a3_comunicacao, a3_notificacao (grava); cadastro.colaborador, apoio.a3_consulta, a3_contato (lê).
"""

from __future__ import annotations

from datetime import datetime

from sinergia_comum.tempo import FUSO

from . import banco, config
from .config import mensagem


def _quando(v: datetime) -> str:
    return v.astimezone(FUSO).strftime("%d/%m/%Y às %H:%M")


def reservar() -> dict:
    with banco.transacao() as con:
        emails = banco.linhas(con, """
            UPDATE apoio.a3_comunicacao m SET reservado_ate = now() + interval '5 minutes'
            FROM cadastro.colaborador c WHERE c.id_colaborador = m.id_colaborador AND m.id_comunicacao IN (
              SELECT id_comunicacao FROM apoio.a3_comunicacao WHERE agendar_para <= now()
                AND (estado = 'agendado' OR (estado = 'falha_envio' AND pode_repetir AND tentativas < :m))
                AND (reservado_ate IS NULL OR reservado_ate < now()) ORDER BY id_comunicacao LIMIT 50 FOR UPDATE SKIP LOCKED)
            RETURNING m.id_comunicacao, m.id_colaborador, m.tipo, m.dados, c.nome""", m=config.MAX_TENTATIVAS_EMAIL)
        avisos = banco.linhas(con, """
            UPDATE apoio.a3_notificacao n SET reservado_ate = now() + interval '5 minutes'
            FROM cadastro.colaborador c WHERE c.id_colaborador = n.id_colaborador AND n.id_notificacao IN (
              SELECT id_notificacao FROM apoio.a3_notificacao WHERE estado = 'pendente'
                AND (reservado_ate IS NULL OR reservado_ate < now()) ORDER BY id_notificacao LIMIT 50 FOR UPDATE SKIP LOCKED)
            RETURNING n.id_notificacao, n.tipo, n.id_referencia, n.destino, n.criada_em, c.nome""")
        for a in avisos:
            v = {"nome": a["nome"], "data": _quando(a.pop("criada_em"))}
            if a["tipo"] == "contato":
                motivo = banco.linha(con, "SELECT motivo FROM apoio.a3_contato WHERE id_contato = :i", i=a["id_referencia"])
                v["motivo"] = config.NOME_MOTIVO[motivo["motivo"]]
            a.update(titulo=mensagem(f"aviso_{a['tipo']}_titulo"), texto=mensagem(f"aviso_{a['tipo']}", **v))
    for e in emails:
        dados = e.pop("dados")
        v = {"nome": e.pop("nome").split()[0]}
        if dados.get("data_hora"):
            v["data_hora"] = _quando(datetime.fromisoformat(dados["data_hora"]))
        e.update(titulo=mensagem(f"email_{e['tipo']}_titulo"), texto=mensagem(f"email_{e['tipo']}", **v))
    return {"emails": emails, "avisos": avisos}


def estado_email(id_comunicacao: int, estado: str, motivo: str | None, pode_repetir: bool) -> bool:
    with banco.transacao() as con:
        c = banco.linha(con, "SELECT estado FROM apoio.a3_comunicacao WHERE id_comunicacao = :i FOR UPDATE", i=id_comunicacao)
        permitido = {"enviado": ("agendado", "falha_envio"), "falha_envio": ("agendado", "falha_envio"), "entregue": ("enviado",)}
        if not c or c["estado"] not in permitido[estado]:
            return False
        banco.executar(con, """UPDATE apoio.a3_comunicacao SET estado = :e, motivo_falha = :m, pode_repetir = :p,
                               tentativas = tentativas + 1, reservado_ate = now() + interval '2 minutes' WHERE id_comunicacao = :i""",
                       e=estado, m=motivo, p=pode_repetir, i=id_comunicacao)
        banco.transicao(con, "comunicacao", id_comunicacao, c["estado"], estado, "A0")
    return True


def aviso_enviado(id_notificacao: int) -> bool:
    with banco.transacao() as con:
        return bool(banco.executar(con, "UPDATE apoio.a3_notificacao SET estado = 'enviada' WHERE id_notificacao = :i AND estado = 'pendente'",
                                   i=id_notificacao))


def painel(escopo: str) -> dict:
    """Dados da página Acompanhamento. Consultas só para a Saúde Ocupacional; contatos conforme o destino."""
    with banco.transacao() as con:
        contatos = banco.linhas(con, """SELECT k.*, c.nome, c.matricula, s.nome AS setor FROM apoio.a3_contato k
                                        JOIN cadastro.colaborador c USING (id_colaborador) JOIN cadastro.setor s USING (id_setor)
                                        WHERE destino = :d ORDER BY (estado = 'encerrada'), aberta_em DESC LIMIT 200""", d=escopo)
        consultas = banco.linhas(con, """SELECT k.*, c.nome, c.matricula, s.nome AS setor FROM apoio.a3_consulta k
                                         JOIN cadastro.colaborador c USING (id_colaborador) JOIN cadastro.setor s USING (id_setor)
                                         ORDER BY (estado IN ('pendente_agendamento', 'agendado')) DESC, encaminhada_em DESC LIMIT 200""") \
            if escopo == "SAUDE" else []
    for k in contatos:
        k["motivo"] = config.NOME_MOTIVO[k["motivo"]]
    return {"contatos": contatos, "consultas": consultas}
