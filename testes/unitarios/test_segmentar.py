"""Segmentação de pedidos (roteamento/segmentar.py): pontos de corte, contexto compartilhado e agrupamento sem LLM."""

import pytest
from a0.roteamento import segmentar


@pytest.mark.parametrize("texto, esperado", [
    ("Quais benefícios tenho e como envio um atestado?", ["Quais benefícios tenho", "como envio um atestado?"]),
    ("Qual luva devo usar na prensa? E quando é meu exame periódico?", ["Qual luva devo usar na prensa?", "E quando é meu exame periódico?"]),
    ("Minha luva rasgou, e também quero saber quando é meu exame periódico",
     ["Minha luva rasgou", "quero saber quando é meu exame periódico"]),
    # "e" sem abertura de pedido depois: um pedido só
    ("Quero mandar meu atestado e a declaração de comparecimento", ["Quero mandar meu atestado e a declaração de comparecimento"]),
    ("Posso dividir minhas férias e vender um terço?", ["Posso dividir minhas férias e vender um terço?"]),
    ("Posso dividir minhas férias?", ["Posso dividir minhas férias?"]),
    ("Qual EPI protege olhos e rosto?", ["Qual EPI protege olhos e rosto?"]),
    ("Quais EPIs devo pedir e como envio um atestado?", ["Quais EPIs devo pedir", "como envio um atestado?"]),
    ("", []),
])
def test_fragmentos(texto, esperado):
    assert segmentar.fragmentos(texto) == esperado


def test_dobrar_mantem_posicoes():
    t = "Férias e AÇÃO?"
    assert len(segmentar.dobrar(t)) == len(t) and segmentar.dobrar(t) == "ferias e acao?"


def test_contexto_referencia_leva_o_trecho_anterior():
    trechos = ["Fui ao dentista ontem.", "Como mando esse documento?"]
    assert segmentar.contexto_compartilhado(trechos, 1) == "Antes, na mesma mensagem: Fui ao dentista ontem."


def test_contexto_sem_referencia_leva_so_a_data():
    """Proteção de dados: o pedido de benefício não recebe o relato da consulta, só a data citada."""
    trechos = ["Fui ao dentista ontem e preciso mandar o atestado", "quando cai o vale-alimentação?"]
    ctx = segmentar.contexto_compartilhado(trechos, 1)
    assert ctx == "Data citada na mensagem: ontem" and "dentista" not in ctx
    assert segmentar.contexto_compartilhado(trechos, 0) == ""


def _r(tipo, id_assunto=None):
    return {"tipo_rota": tipo, "rota": {"assunto": {"id_assunto": id_assunto} if id_assunto else None}}


def test_agrupar_assuntos_diferentes_viram_dois_pedidos():
    g = segmentar.agrupar(["Quais benefícios tenho", "como envio um atestado?"], [_r("A2", 5), _r("ATESTADO", 2)])
    assert [t for t, _ in g] == ["Quais benefícios tenho", "como envio um atestado?"]


def test_agrupar_mesmo_assunto_vira_um_pedido():
    g = segmentar.agrupar(["Faltei ontem", "quero enviar o atestado"], [_r("ATESTADO", 2), _r("ATESTADO", 2)])
    assert g == [("Faltei ontem quero enviar o atestado", _r("ATESTADO", 2))]


def test_agrupar_fragmento_sem_assunto_e_contexto_do_vizinho():
    g = segmentar.agrupar(["Bom dia", "minha luva rasgou", "obrigado"], [_r("MENU"), _r("A2", 4), _r("MENU")])
    assert g == [("Bom dia minha luva rasgou obrigado", _r("A2", 4))]


def test_agrupar_pedido_sem_assunto_nao_some():
    """Causa da falha: "Quais EPIs devo pedir" sem palavra-chave era engolido pelo pedido de atestado."""
    g = segmentar.agrupar(["Quais EPIs devo pedir", "como envio um atestado?"], [_r("MENU"), _r("ATESTADO", 2)])
    assert [t for t, _ in g] == ["Quais EPIs devo pedir", "como envio um atestado?"]


@pytest.mark.parametrize("texto, esperado", [("Quais EPIs devo pedir", True), ("como envio um atestado?", True),
                                             ("e quando é meu exame", True), ("Faltei ontem", False), ("Bom dia", False)])
def test_eh_pedido(texto, esperado):
    assert segmentar.eh_pedido(texto) is esperado


def test_agrupar_acompanhamento_e_um_pedido_so():
    g = segmentar.agrupar(["estou estressado", "quero falar com um psicólogo"], [_r("A3"), _r("A3_ESCLARECER")])
    assert len(g) == 1
