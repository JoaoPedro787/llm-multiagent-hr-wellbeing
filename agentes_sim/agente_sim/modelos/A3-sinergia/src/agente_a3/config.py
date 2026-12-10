"""Configuração do A3 (variáveis de ambiente) e os modelos de mensagem aprovados.

Quem chama: todos os módulos do A3. Não lê nem grava tabelas.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

PASTA = Path(__file__).parent
LEMBRETE_DIAS = int(os.environ.get("A3_LEMBRETE_DIAS", "7"))
RETENCAO_DIAS = int(os.environ.get("A3_RETENCAO_RESULTADO_DIAS", "30"))
LINK_MINUTOS = int(os.environ.get("A3_LINK_MINUTOS", "30"))
SEGREDO_FORMULARIO = os.environ.get("A3_SEGREDO_FORMULARIO", "")
A0_URL = os.environ.get("A0_URL", "http://a0:8000").rstrip("/")
CODIGO_REGISTRO = os.environ.get("CODIGO_REGISTRO", "dev-registro-1234")
HOST_PUBLICO = os.environ.get("HOST_PUBLICO", "agente-a3")
PORTA = int(os.environ.get("PORTA", "8103"))
PASTA_DADOS = os.environ.get("PASTA_DADOS", "/dados")
PASTA_LEGADO = Path(os.environ.get("A3_PASTA_LEGADO", PASTA.parents[1] / "legado"))
INTERVALO_SINAL = int(os.environ.get("INTERVALO_SINAL_S", "60"))
VERSAO = "1.0.0"
MAX_TENTATIVAS_EMAIL = 3

# O motivo define o destino do contato humano (seção 8). Nunca vem do texto do chat.
DESTINO_CONTATO = {"sobrecarga": "RH", "organizacao_trabalho": "RH", "outro": "RH", "saude": "SAUDE", "retorno_afastamento": "SAUDE"}
NOME_DESTINO = {"RH": "o RH", "SAUDE": "a Saúde Ocupacional"}
NOME_MOTIVO = {"sobrecarga": "sobrecarga de trabalho", "organizacao_trabalho": "organização do trabalho", "saude": "saúde",
               "retorno_afastamento": "retorno de afastamento", "outro": "conversa com a equipe"}
NOME_COMUNICACAO = {"boas_vindas": "Orientações de retorno", "lembrete_retorno": "Lembrete pós-retorno",
                    "consulta_agendada": "Agendamento da consulta"}

_MODELOS = json.loads((PASTA / "modelos_mensagem.json").read_text(encoding="utf-8"))


def mensagem(modelo: str, **variaveis) -> str:
    """Texto aprovado do modelo, com as variáveis preenchidas."""
    return _MODELOS[modelo].format(**variaveis) if variaveis else _MODELOS[modelo]
