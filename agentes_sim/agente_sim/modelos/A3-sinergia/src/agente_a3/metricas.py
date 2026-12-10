"""Métricas do A3 no Prometheus: só números agregados da empresa, lidos do banco na hora da coleta.

Quem chama: api.py (registrar). Tabelas: apoio.a3_* (só contagens).
"""

from __future__ import annotations

import logging

from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

from . import banco

log = logging.getLogger("agente_a3.metricas")
SQL = """SELECT (SELECT count(*) FROM apoio.a3_oferta_teste) AS oferecidos,
  (SELECT count(*) FROM apoio.a3_oferta_teste WHERE estado = 'concluida') AS concluidos,
  (SELECT count(*) FROM apoio.a3_transicao WHERE entidade = 'comunicacao' AND para = 'falha_envio') AS falhas,
  (SELECT count(*) FROM apoio.a3_consulta WHERE estado = 'pendente_agendamento') AS consultas,
  (SELECT count(*) FROM apoio.a3_contato WHERE estado = 'aberta') AS contatos"""


class _Coletor:
    def describe(self):
        return []

    def collect(self):
        try:
            with banco.transacao() as con:
                n = banco.linha(con, SQL)
        except Exception as exc:  # noqa: BLE001 — sem banco não há métrica; o A3 segue no ar
            log.warning("métricas indisponíveis: %s", exc.__class__.__name__)
            return
        yield CounterMetricFamily("a3_testes_oferecidos", "Testes de estresse oferecidos.", value=n["oferecidos"])
        yield CounterMetricFamily("a3_testes_concluidos", "Testes de estresse concluídos.", value=n["concluidos"])
        yield CounterMetricFamily("a3_emails_falha", "Falhas de envio de e-mail do A3.", value=n["falhas"])
        yield GaugeMetricFamily("a3_consultas_pendentes_agendamento", "Consultas aguardando agendamento.", value=n["consultas"])
        yield GaugeMetricFamily("a3_solicitacoes_pendentes", "Pedidos de contato ainda sem primeiro contato.", value=n["contatos"])


def registrar() -> None:
    REGISTRY.register(_Coletor())
