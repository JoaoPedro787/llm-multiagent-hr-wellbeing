"""Testes da aplicação: inferência, montagem do vetor, API e páginas."""
import json
from pathlib import Path

import numpy as np
import pytest

from app.avaliacao import avaliar, codificar
from app.inferencia import FEATURES, normalizar, rede
from app.main import create_app
from app.questionario import COMPLEMENTARES, FIXAS, ITENS, MEDIAS, OBRIGATORIAS

OBRIG_NEUTRAS = {k: 3 for k in OBRIGATORIAS}


@pytest.fixture()
def cliente():
    return create_app().test_client()


def test_artefatos_coerentes():
    assert len(FEATURES) == 39
    assert len(OBRIGATORIAS) == 8 and len(COMPLEMENTARES) == 25 and len(FIXAS) == 6
    assert OBRIGATORIAS == ["JS23", "JS32", "JS24", "JS35", "JS30", "JS31", "JS33", "JS36"]
    assert set(FIXAS) == {"Sperm quality", "JP4", "JP5", "JP6", "Household income", "Educational level"}


def test_inferencia_reproduz_pytorch():
    # Pessoa #1 do conjunto de teste do notebook (valores na codificação do dataset): P(sem estresse) = 0.3892 no PyTorch
    referencia = Path(__file__).with_name("referencia_pytorch.json")
    ref = json.loads(referencia.read_text())
    for caso in ref["casos"]:
        p = rede(normalizar([caso["entrada"][f] for f in FEATURES]))
        assert abs(p - caso["prob_sem_estresse"]) < 1e-5


def test_inversao_dos_itens_negativos():
    assert ITENS["JS23"]["invertido"] and codificar("JS23", 5) == 1 and codificar("JS23", 1) == 5
    assert not ITENS["JS32"]["invertido"] and codificar("JS32", 5) == 5
    # "Tenho trabalho demais" = concordo totalmente deve AUMENTAR o escore de estresse
    alto, _ = avaliar({**OBRIG_NEUTRAS, "JS23": 5})
    baixo, _ = avaliar({**OBRIG_NEUTRAS, "JS23": 1})
    assert alto["escores"]["estresse"] > baixo["escores"]["estresse"]


def test_modo_simplificado():
    r, avisos = avaliar(OBRIG_NEUTRAS)
    assert r["tipo_avaliacao"] == "simplificada"
    assert r["resumo"] == {"perguntas_respondidas": 8, "variaveis_preenchidas_automaticamente": 31}
    assert r["vetor_entrada"]["ordem"] == FEATURES and len(r["vetor_entrada"]["valores_codificados"]) == 39
    for f in FIXAS:
        assert r["valores_preenchidos_automaticamente"][f] == MEDIAS[f]
    assert abs(r["escores"]["estresse"] + r["escores"]["ausencia_estresse"] - 1) < 1e-6
    assert r["id_funcionario"] is None and r["versao_modelo"] == "mlp-39-8-1-v1"


def test_modo_detalhado_e_complementares():
    r, _ = avaliar({**OBRIG_NEUTRAS, "JS5": 2, "JS1": 4})
    assert r["tipo_avaliacao"] == "detalhada"
    assert r["resumo"]["perguntas_respondidas"] == 10
    i = FEATURES.index("JS5")
    assert r["vetor_entrada"]["valores_codificados"][i] == 4  # JS5 é invertido: 6 - 2


def test_simplificado_ignora_complementares():
    r, avisos = avaliar({**OBRIG_NEUTRAS, "JS5": 2}, modo="simplificada")
    assert r["resumo"]["perguntas_respondidas"] == 8 and avisos


def test_variaveis_sensiveis_ignoradas():
    r, avisos = avaliar({**OBRIG_NEUTRAS, "JP6": 5, "Household income": 9})
    assert "JP6" not in r["respostas_usuario"] and any("referência fixa" in a for a in avisos)


def test_vetor_coerente_com_dataset():
    # Respostas naturais convertidas devem reproduzir exatamente o vetor codificado do dataset
    rng = np.random.default_rng(0)
    codif = {f: int(rng.integers(1, 6)) for f in OBRIGATORIAS + COMPLEMENTARES}
    naturais = {f: (6 - v if ITENS[f]["invertido"] else v) for f, v in codif.items()}
    r, _ = avaliar(naturais, modo="detalhada")
    vetor = dict(zip(FEATURES, r["vetor_entrada"]["valores_codificados"]))
    assert all(vetor[f] == codif[f] for f in codif)


def test_api_prever(cliente):
    resp = cliente.post("/api/prever", json={"respostas": OBRIG_NEUTRAS})
    assert resp.status_code == 200
    dados = resp.get_json()
    assert set(dados["avaliacao"]) >= {"id_avaliacao", "data_hora", "id_funcionario", "respostas_usuario",
                                      "valores_preenchidos_automaticamente", "vetor_entrada", "classificacao",
                                      "escores", "tipo_avaliacao", "versao_modelo"}


@pytest.mark.parametrize("corpo,status", [
    ({"respostas": {"JS23": 3}}, 400),                     # faltam prioritárias
    ({"respostas": {**OBRIG_NEUTRAS, "JS23": 7}}, 400),     # fora da escala
    ({"respostas": {**OBRIG_NEUTRAS, "JS23": "x"}}, 400),   # não numérico
    ({"respostas": OBRIG_NEUTRAS, "modo": "outro"}, 400),   # modo inválido
    ({"outra": 1}, 400),                                    # sem respostas
])
def test_api_validacao(cliente, corpo, status):
    assert cliente.post("/api/prever", json=corpo).status_code == status


def test_paginas(cliente):
    for rota, trecho in [("/", "Avaliar estresse"), ("/sobre", "Alcance da aplicação"), ("/sobre", "OS41")]:
        r = cliente.get(rota)
        assert r.status_code == 200 and trecho in r.get_data(as_text=True)
    # endereços antigos redirecionam
    assert cliente.get("/avaliacao").headers["Location"].endswith("/")
    assert cliente.get("/questionario").headers["Location"].endswith("/sobre#dados-treinamento")
    assert cliente.get("/saude").get_json()["status"] == "ok"
    assert cliente.get("/api/questionario").status_code == 200
    assert cliente.get("/rota-inexistente").status_code == 404
