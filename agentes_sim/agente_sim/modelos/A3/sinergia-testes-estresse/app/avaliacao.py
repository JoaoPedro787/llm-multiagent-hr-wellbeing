"""Montagem do vetor de entrada, inferência e estrutura JSON de cada avaliação.

Fluxo: respostas (escala natural 1-5) -> inversão dos itens (-) -> médias de treino para o que
faltar -> ordem original das 39 entradas -> Min-Max -> MLP -> escores.
"""
import os
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from .inferencia import FEATURES, LIMIAR, normalizar, rede
from .questionario import (COMPLEMENTARES, FIXAS, ITENS, MEDIAS, METADADOS, OBRIGATORIAS)

FUSO = ZoneInfo(os.environ.get("TZ", "America/Sao_Paulo"))
MODOS = ("simplificada", "detalhada")
ROTULOS = {0: "Padrão associado ao estresse", 1: "Padrão não associado ao estresse"}


class ErroValidacao(ValueError):
    def __init__(self, mensagem, detalhes=None):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.detalhes = detalhes or {}


def _valor_natural(variavel, valor):
    """Aceita 1..5 como inteiro, texto ("4") ou número inteiro (4.0)."""
    v = None
    if isinstance(valor, bool):
        v = None
    elif isinstance(valor, int):
        v = valor
    elif isinstance(valor, float) and valor.is_integer():
        v = int(valor)
    elif isinstance(valor, str) and valor.strip().isdigit():
        v = int(valor.strip())
    if v is None or not 1 <= v <= 5:
        raise ErroValidacao("Valor inválido.", {"variavel": variavel, "permitido": "inteiro de 1 a 5"})
    return v


def codificar(variavel, natural):
    """Converte a resposta natural para a codificação do dataset (itens (-) invertidos: 6 - resposta)."""
    return 6 - natural if ITENS[variavel]["invertido"] else natural


def avaliar(respostas, modo=None, id_funcionario=None):
    """Executa uma avaliação. `respostas` = {variável: 1..5 na escala natural}.

    Devolve (registro, avisos). Lança ErroValidacao para entradas inválidas.
    """
    if not isinstance(respostas, dict):
        raise ErroValidacao("O campo 'respostas' deve ser um objeto {variável: valor}.")
    avisos = []
    respostas = {k: v for k, v in respostas.items() if v not in (None, "")}

    ignoradas_fixas = [k for k in respostas if k in FIXAS]
    desconhecidas = [k for k in respostas if k not in OBRIGATORIAS and k not in COMPLEMENTARES and k not in FIXAS]
    if ignoradas_fixas:
        avisos.append("Variáveis de referência fixa foram ignoradas: " + ", ".join(ignoradas_fixas))
    if desconhecidas:
        avisos.append("Variáveis que não são entradas perguntáveis foram ignoradas: " + ", ".join(sorted(desconhecidas)))

    complementares_dadas = [k for k in COMPLEMENTARES if k in respostas]
    if modo is None:
        modo = "detalhada" if complementares_dadas else "simplificada"
    if modo not in MODOS:
        raise ErroValidacao("Modo inválido.", {"permitido": list(MODOS)})
    if modo == "simplificada" and complementares_dadas:
        avisos.append("Modo simplificado: respostas complementares foram ignoradas.")
        complementares_dadas = []

    faltando = [k for k in OBRIGATORIAS if k not in respostas]
    if faltando:
        raise ErroValidacao("Responda todas as perguntas prioritárias.", {"faltando": faltando})

    usadas = OBRIGATORIAS + complementares_dadas
    naturais = {k: _valor_natural(k, respostas[k]) for k in usadas}
    codificados = {k: codificar(k, v) for k, v in naturais.items()}
    automaticos = {k: MEDIAS[k] for k in FEATURES if k not in codificados}

    vetor = [float(codificados[k]) if k in codificados else float(automaticos[k]) for k in FEATURES]
    vetor_norm = normalizar(vetor)
    p_sem = rede(vetor_norm)
    classe = int(p_sem >= LIMIAR)

    registro = {
        "id_avaliacao": str(uuid.uuid4()),
        "data_hora": datetime.now(FUSO).isoformat(timespec="seconds"),
        "id_funcionario": id_funcionario,
        "tipo_avaliacao": modo,
        "respostas_usuario": {k: naturais[k] for k in usadas},
        "valores_preenchidos_automaticamente": automaticos,
        "vetor_entrada": {
            "ordem": list(FEATURES),
            "valores_codificados": [round(v, 4) for v in vetor],
            "valores_normalizados": [round(float(v), 6) for v in vetor_norm],
        },
        "classificacao": {"classe": classe, "rotulo": ROTULOS[classe]},
        "escores": {"estresse": round(1.0 - p_sem, 6), "ausencia_estresse": round(p_sem, 6)},
        "resumo": {"perguntas_respondidas": len(usadas),
                   "variaveis_preenchidas_automaticamente": len(automaticos)},
        "versao_modelo": METADADOS["versao_modelo"],
        "hash_pesos": METADADOS["hash_pesos_sha256"][:16],
    }
    return registro, avisos
