"""Carrega o questionário traduzido e a configuração das perguntas da avaliação."""
import json
from pathlib import Path

from .inferencia import FEATURES, PASTA_MODELO

PASTA_DADOS = Path(__file__).resolve().parent / "dados"

with open(PASTA_DADOS / "questionario_ptbr.json", encoding="utf-8") as _f:
    QUESTIONARIO = json.load(_f)
with open(PASTA_MODELO / "metadados.json", encoding="utf-8") as _f:
    METADADOS = json.load(_f)
with open(PASTA_MODELO / "valores_medios.json", encoding="utf-8") as _f:
    MEDIAS = json.load(_f)["medias"]

ESCALAS = QUESTIONARIO["escalas"]

# Índice de todos os itens: id -> {texto, invertido, escala, tema, grupo, bloco}
ITENS = {}
for grupo in QUESTIONARIO["grupos"]:
    for tema in grupo["temas"]:
        for item in tema["itens"]:
            ITENS[item["id"]] = {**item, "escala": tema["escala"], "tema": tema["tema"],
                                 "grupo": grupo["codigo"], "bloco": grupo["bloco"]}
CODIFICADAS = {v["id"]: v for v in QUESTIONARIO["variaveis_codificadas"]}

OBRIGATORIAS = METADADOS["obrigatorias"]          # 8, em ordem de importância
COMPLEMENTARES = METADADOS["complementares"]      # 25, em ordem decrescente de importância
FIXAS = METADADOS["fixas_sensiveis"]              # 6, nunca perguntadas
PERGUNTAVEIS = OBRIGATORIAS + COMPLEMENTARES

assert len(PERGUNTAVEIS) + len(FIXAS) == 39
assert set(PERGUNTAVEIS) | set(FIXAS) == set(FEATURES)
assert all(f in MEDIAS for f in FEATURES)
assert all(f in ITENS and ITENS[f]["escala"] == "concordancia5" for f in PERGUNTAVEIS)


def papel(variavel):
    if variavel in OBRIGATORIAS:
        return "obrigatoria"
    if variavel in COMPLEMENTARES:
        return "complementar"
    if variavel in FIXAS:
        return "fixa"
    return "rotulo" if ITENS.get(variavel, {}).get("bloco") == "rotulo" else "nao_usada"


def pergunta_avaliacao(variavel):
    item = ITENS[variavel]
    return {"id": variavel, "texto": item["texto"], "tema": item["tema"], "invertido": item["invertido"],
            "papel": papel(variavel), "opcoes": ESCALAS[item["escala"]]["opcoes"]}
