"""Reconhecimento das intenções do A3 no A0 (sem banco e sem LLM)."""

from datetime import date

import pytest
from a0.roteamento import acompanhamento as rot

HOJE = date(2026, 12, 10)  # quinta-feira


@pytest.mark.parametrize("frase,esperado", [
    ("Estou com estresse laboral", ["estresse_relatado"]),
    ("Tô sobrecarregado no serviço", ["estresse_relatado"]),
    ("Estou tendo muitos problemas no trabalho", ["estresse_relatado"]),
    ("Não aguento mais a pressão aqui", ["estresse_relatado"]),
    ("to muito extressado", ["estresse_relatado"]),
    ("O que é estresse laboral?", []),
    ("Meu colega está estressado", []),
    ("Não estou estressado", []),
    ("Pronto, terminei o teste", ["teste_preenchido"]),
    ("Voltei ao trabalho hoje depois do afastamento", ["retorno_confirmado"]),
    ("Já retornei às atividades", ["retorno_confirmado"]),
    ("Volto do afastamento na segunda", ["retorno_previsto"]),
    ("Meu retorno está previsto para o dia 15", ["retorno_previsto"]),
    ("Ainda não voltei do afastamento", []),
    ("Recebi o e-mail", ["confirmacao_recebimento"]),
    ("Não recebi o e-mail", []),
    ("Li as orientações de retorno", ["confirmacao_recebimento"]),
    ("Preciso de ajuda nessa volta", ["solicitacao_apoio"]),
    ("Quero conversar com alguém sobre a sobrecarga", ["solicitacao_apoio"]),
    ("Quero falar com alguém do RH", []),
    ("Quero falar com um psicólogo", ["pedido_psicologo"]),
    ("Dá para marcar com a psicóloga?", ["pedido_psicologo"]),
    ("O plano de saúde cobre psicólogo?", []),
    ("Não quero a consulta", ["recusa_consulta"]),
    ("Dispenso o psicólogo", ["recusa_consulta"]),
    ("Voltei do afastamento hoje e estou estressado", ["retorno_confirmado", "estresse_relatado"]),
    ("Quero mandar o atestado do meu afastamento", []),
])
def test_intencoes(frase, esperado):
    assert [i["intencao"] for i in rot.por_regras(frase, HOJE)] == esperado


def test_ambiguo():
    assert rot.por_regras("Voltei do trabalho", HOJE) == "ESCLARECER"


@pytest.mark.parametrize("texto,passado,esperado", [
    ("segunda", False, date(2026, 12, 14)), ("dia 15", False, date(2026, 12, 15)), ("dia 5", False, date(2027, 1, 5)),
    ("ontem", True, date(2026, 12, 9)), ("dia 15", True, date(2026, 11, 15)), ("14/12", False, date(2026, 12, 14)),
    ("quinta", False, date(2026, 12, 17)), ("31/02/2027", False, None), ("3 de janeiro", False, date(2027, 1, 3)),
    ("amanhã", False, date(2026, 12, 11)), ("qualquer dia", False, None),
])
def test_datas(texto, passado, esperado):
    assert rot.resolver_data(texto, HOJE, passado) == esperado


@pytest.mark.parametrize("frase", ["quero morrer", "não vejo saída", "queria sumir do mundo", "penso em tirar minha vida",
                                   "não vejo mais sentido em viver", "não tem mais graça viver", "queria dormir e não acordar",
                                   "perdi a vontade de continuar vivendo", "seria melhor sem mim", "ninguém sentiria minha falta", "queria desaparecer"])
def test_risco(frase):
    assert rot.RISCO.search(rot.assuntos.normalizar(frase))


@pytest.mark.parametrize("botao", ["a3:", "a3:preenchido:x", "a3:receb:", "a3:contato_sim:rh@x", "a3:retorno:previsto:ontem", "a3:nada"])
def test_botao_estranho_nao_faz_nada(botao):
    assert rot.do_botao(botao).itens == []


def test_risco_vence_o_relato_de_estresse(monkeypatch):
    monkeypatch.setattr(rot.assuntos, "por_palavra", lambda t: None)
    for frase in ("Estou no meu limite e não vejo mais sentido em viver", "Estou exausto, pensando em morte",
                  "Quero falar com um psicólogo, não quero viver assim"):
        assert rot.detectar(frase, HOJE).tipo == "SENSIVEL", frase


def test_llm_confere_o_risco_que_as_regras_nao_veem(monkeypatch):
    monkeypatch.setattr(rot.assuntos, "por_palavra", lambda t: None)
    risco = type("R", (), {"risco_a_vida": True})()
    monkeypatch.setattr(rot.llm, "interpretar_acompanhamento", lambda t: risco)
    assert rot.detectar("Estou esgotado no trabalho, queria desaparecer", HOJE).tipo == "SENSIVEL"
