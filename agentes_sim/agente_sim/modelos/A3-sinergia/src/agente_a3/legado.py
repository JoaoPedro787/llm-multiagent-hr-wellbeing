"""As seis ações antigas do A3 (avisos de atestado, ponto, alertas, dados do RH), ainda SIMULADAS.

Continuam porque o fluxo de atestados do A1 e o chat do RH dependem delas. Reaproveita o motor do agente simulado,
com os modelos JSON em legado/A3. Quem chama: api.py. Não lê nem grava tabelas.
"""

from __future__ import annotations

from agente_sim import modelos

from . import config

modelos.PASTA = config.PASTA_LEGADO  # vale só neste processo
ACOES = ("a3.abrir_acompanhamento", "a3.avisar_evento", "a3.verificar_caso", "a3.rotina_diaria", "a3.consultar_dados",
         "a3.consultar_alertas")


def responder(tarefa: dict) -> dict:
    return modelos.montar_resultado("A3", tarefa)
