"""Recebe RESULTADOs assíncronos (POST /agentes/resultados), idempotente por id_mensagem.

Depois de gravar, entrega ao processador de casos (retoma o grafo da conversa ou aplica direto).
Tabelas: orquestracao.tarefa_agente.
"""

from __future__ import annotations

import json
import logging

from pydantic import ValidationError
from sinergia_contratos import Resultado

from .. import bd, protecao

log = logging.getLogger("a0.resultados")


class ResultadoRecusado(Exception):
    def __init__(self, status: int, mensagem: str, detalhes=None):
        super().__init__(mensagem)
        self.status, self.mensagem, self.detalhes = status, mensagem, detalhes


def receber(dados: dict, agente: str) -> dict:
    try:
        res = Resultado.model_validate(dados)
    except ValidationError as exc:
        raise ResultadoRecusado(422, "RESULTADO inválido", [{"campo": ".".join(map(str, e["loc"])), "erro": e["msg"]}
                                                            for e in exc.errors()]) from exc
    if res.origem != agente:
        raise ResultadoRecusado(403, f"o token é do {agente}, mas o RESULTADO diz origem {res.origem}")
    resultado = json.loads(res.model_dump_json())
    with bd.transacao() as con:
        t = bd.linha("SELECT * FROM orquestracao.tarefa_agente WHERE id_mensagem = :i FOR UPDATE", con, i=str(res.em_resposta_a))
        if not t:
            raise ResultadoRecusado(404, "não há TAREFA com esse id (em_resposta_a)")
        if t["destino"] != agente:
            raise ResultadoRecusado(403, "esta TAREFA não foi enviada para este agente")
        if t["status"] == "RESPONDIDA":
            if (t["resultado"] or {}).get("id_mensagem") == resultado["id_mensagem"]:
                return {"ok": True, "repetido": True}
            raise ResultadoRecusado(409, "esta TAREFA já foi respondida")
        atrasado = t["status"] == "EXPIRADA"
        bd.executar("""UPDATE orquestracao.tarefa_agente SET status = 'RESPONDIDA', modo = 'ASSINCRONO',
                       resultado = CAST(:r AS jsonb), respondida_em = now(),
                       duracao_ms = (extract(epoch FROM now() - enviada_em) * 1000)::integer,
                       erro = CASE WHEN :atrasado THEN 'resposta chegou depois do prazo' ELSE erro END
                       WHERE id_mensagem = :i""", con, r=json.dumps(resultado, ensure_ascii=False), i=t["id_mensagem"],
                    atrasado=atrasado)
    t["resultado"] = resultado
    protecao.examinar(agente, t["acao"], t["id_mensagem"], "RESPOSTA", resultado)
    log.info("RESULTADO assíncrono de %s para %s (%s)", agente, t["acao"], resultado["status"])
    from ..casos import processador

    aplicado = processador.resultado_assincrono(t, resultado)
    return {"ok": True, "aplicado": aplicado, "atrasado": atrasado}


def expirar_vencidas() -> list[dict]:
    """Job `assincronas`: marca EXPIRADA quem passou do prazo e devolve as tarefas para avisar quem esperava."""
    vencidas = bd.linhas("""UPDATE orquestracao.tarefa_agente SET status = 'EXPIRADA', erro = 'o agente não respondeu no prazo'
                            WHERE status = 'AGUARDANDO' AND expira_em < now() RETURNING *""")
    if vencidas:
        from ..casos import processador

        for t in vencidas:
            processador.tarefa_expirada(t)
    return vencidas
