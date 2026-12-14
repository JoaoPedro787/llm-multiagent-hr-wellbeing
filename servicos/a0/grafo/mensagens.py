"""Mensagens do chat (orquestracao.mensagem e orquestracao.conversa).

O conteúdo sempre passa por `remover_dados_sensiveis` antes de gravar (CPF e senha).
`coletar()`: enquanto ativo, `publicar` guarda as mensagens numa lista em vez de gravar. É assim que uma
subtarefa (mensagem com vários pedidos) reaproveita os nós de sempre e o A0 monta uma resposta única.
O marcador do resultado do teste do A3 nunca é coletado: ele tem índice único e é trocado na exibição.
"""

from __future__ import annotations

import contextlib
import json
import uuid
from contextvars import ContextVar

from sinergia_comum.protecao import remover_dados_sensiveis

from .. import bd


def conversa_ativa(id_usuario: int, tipo: str = "FUNCIONARIO") -> dict:
    c = bd.linha("""SELECT * FROM orquestracao.conversa WHERE id_usuario = :u AND tipo = :t AND ativa
                    ORDER BY id_conversa DESC LIMIT 1""", u=id_usuario, t=tipo)
    return c or nova_conversa(id_usuario, tipo)


def nova_conversa(id_usuario: int, tipo: str = "FUNCIONARIO") -> dict:
    with bd.transacao() as con:
        bd.executar("UPDATE orquestracao.conversa SET ativa = false WHERE id_usuario = :u AND tipo = :t AND ativa", con,
                    u=id_usuario, t=tipo)
        return bd.linha("""INSERT INTO orquestracao.conversa (tipo, id_usuario, thread_id, titulo)
                           VALUES (:t, :u, :th, :ti) RETURNING *""", con, t=tipo, u=id_usuario,
                        th=f"{tipo.lower()}-{id_usuario}-{uuid.uuid4().hex[:12]}",
                        ti="Conversa com o SinergIA" if tipo == "FUNCIONARIO" else "Chat de dados do RH")


def por_thread(thread_id: str) -> dict | None:
    return bd.linha("SELECT * FROM orquestracao.conversa WHERE thread_id = :t", t=thread_id)


_coletor: ContextVar[list | None] = ContextVar("coletor_mensagens", default=None)


@contextlib.contextmanager
def coletar():
    """Captura o que seria publicado neste bloco (mesma thread) e devolve a lista."""
    caixa: list[dict] = []
    marca = _coletor.set(caixa)
    try:
        yield caixa
    finally:
        _coletor.reset(marca)


def publicar(id_conversa: int, autor: str, conteudo: str, tipo: str = "TEXTO", dados: dict | None = None,
             id_caso: int | None = None, rastro: dict | None = None, con=None) -> int:
    caixa = _coletor.get()
    if caixa is not None and (dados or {}).get("a3") != "resultado":
        caixa.append({"autor": autor, "conteudo": remover_dados_sensiveis(conteudo or ""), "tipo": tipo,
                      "dados": json.loads(json.dumps(dados, default=str)) if dados else {}, "id_caso": id_caso,
                      "rastro": json.loads(json.dumps(rastro, default=str)) if rastro else None})
        return 0
    id_msg = bd.valor("""INSERT INTO orquestracao.mensagem (id_conversa, autor, tipo, conteudo, dados, rastro, id_caso)
                         VALUES (:c, :a, :t, :x, CAST(:d AS jsonb), CAST(:r AS jsonb), :k) RETURNING id_mensagem""", con,
                      c=id_conversa, a=autor, t=tipo, x=remover_dados_sensiveis(conteudo or ""),
                      d=json.dumps(dados, ensure_ascii=False, default=str) if dados is not None else None,
                      r=json.dumps(rastro, ensure_ascii=False, default=str) if rastro is not None else None, k=id_caso)
    bd.executar("UPDATE orquestracao.conversa SET atualizada_em = now() WHERE id_conversa = :c", con, c=id_conversa)
    return id_msg


def atualizar(id_mensagem: int, conteudo: str, dados: dict, rastro: dict | None = None) -> None:
    """Reescreve uma mensagem já publicada (a resposta única que ainda esperava um agente)."""
    bd.executar("""UPDATE orquestracao.mensagem SET conteudo = :x, dados = CAST(:d AS jsonb),
                   rastro = COALESCE(CAST(:r AS jsonb), rastro) WHERE id_mensagem = :i""",
                i=id_mensagem, x=remover_dados_sensiveis(conteudo or ""), d=json.dumps(dados, ensure_ascii=False, default=str),
                r=json.dumps(rastro, ensure_ascii=False, default=str) if rastro is not None else None)


def concluir_espera(id_conversa: int, id_tarefa: str, texto: str) -> None:
    """Troca a mensagem 'aguardando o agente…' por uma nota de que a resposta chegou (ou não)."""
    bd.executar("""UPDATE orquestracao.mensagem SET tipo = 'SISTEMA', conteudo = :t
                   WHERE id_conversa = :c AND tipo = 'AGUARDANDO' AND dados ->> 'id_tarefa' = :i""",
                c=id_conversa, i=id_tarefa, t=texto)


def ultimas(id_conversa: int, depois: int = 0, limite: int = 200) -> list[dict]:
    return bd.linhas("""SELECT * FROM orquestracao.mensagem WHERE id_conversa = :c AND id_mensagem > :d
                        ORDER BY id_mensagem LIMIT :l""", c=id_conversa, d=depois, l=limite)
