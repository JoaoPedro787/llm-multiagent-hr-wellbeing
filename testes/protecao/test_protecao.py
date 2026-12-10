"""Proteção de dados, fase 1: observa sem mudar nada e nunca grava o valor. Os que usam banco só rodam no laboratório."""

import json
import os
import uuid

import httpx
import pytest
from a0 import protecao

lab = pytest.mark.skipif(os.environ.get("SINERGIA_LAB") != "1" or os.environ.get("DB_PORTA", "5432") == "5432",
                         reason="laboratório: use SINERGIA_LAB=1 e DB_PORTA de um banco separado")
TAREFA = {"acao": "a1.conversar", "id_mensagem": "x", "contexto": {"id_colaborador": 7},
          "payload": {"texto": "Sou Maria, CPF 529.982.247-25", "historico_resumo": ""}, "registro_inicial": {"nome": "Maria Oliveira"}}


def test_separa_campos_conhecidos_de_texto_livre():
    campos, textos = protecao.separar(TAREFA)
    assert dict(campos) == {("registro_inicial.nome", "NOME"): 1}
    assert [c for c, _ in textos] == ["payload.texto"]


def test_documento_medico_e_clinica():
    campos, textos = protecao.separar({"payload": {
        "arquivo": {"url": "http://a0/x", "mime": "image/png", "sha256": "ab", "nome": "maria.png"},
        "formulario": {"inicio": "2026-12-01", "clinica": "Clínica X", "profissional": {"nome": "Ana", "numero": "123", "uf": "SP"}}}})
    assert {t for _, t in campos} == {"DOCUMENTO", "NOME_ARQUIVO", "CLINICA", "NOME_MEDICO", "REGISTRO_MEDICO"} and textos == []


def test_so_o_a1_e_examinado(monkeypatch):
    chamadas = []
    monkeypatch.setattr(protecao.fundo, "enviar", lambda *a: chamadas.append(a))
    protecao.examinar("A2", "a2.responder", "i", "ENVIO", TAREFA)
    protecao.examinar("A3", "a3.acompanhar", "i", "ENVIO", TAREFA)
    assert chamadas == []
    protecao.examinar("A1", "a1.conversar", "i", "ENVIO", TAREFA)
    assert len(chamadas) == 1


@pytest.fixture
def presidio(monkeypatch):
    """Presidio falso; `ligado = False` simula a queda."""
    estado = type("E", (), {"ligado": True})()

    def responder(req):
        if not estado.ligado:
            raise httpx.ConnectError("fora")
        return httpx.Response(200, json=[{"CPF": 1} if "529" in t else {} for t in json.loads(req.content)["textos"]])

    monkeypatch.setattr(protecao, "transporte", httpx.MockTransport(responder))
    return estado


def _linhas(i):
    return protecao.bd.linhas("""SELECT a.*, o.campo, o.tipo, o.origem, o.quantidade FROM orquestracao.protecao_analise a
                                 LEFT JOIN orquestracao.protecao_ocorrencia o USING (id_analise) WHERE a.id_mensagem = CAST(:i AS uuid)""", i=i)


@lab
def test_grava_tipo_e_nunca_o_valor(presidio):
    i = str(uuid.uuid4())
    protecao._analisar("A1", "a1.conversar", i, "ENVIO", TAREFA)
    protecao._analisar("A1", "a1.conversar", i, "ENVIO", TAREFA)  # repetida não duplica
    linhas = _linhas(i)
    assert {(x["campo"], x["tipo"], x["origem"]) for x in linhas} == {("registro_inicial.nome", "NOME", "CAMPO"), ("payload.texto", "CPF", "TEXTO")}
    assert len(linhas) == 2 and "529" not in str(linhas) and "Maria" not in str(linhas)


@lab
def test_presidio_fora_do_ar_vira_falha_visivel(presidio):
    presidio.ligado = False
    i = str(uuid.uuid4())
    protecao._analisar("A1", "a1.conversar", i, "ENVIO", TAREFA)
    assert {x["situacao"] for x in _linhas(i)} == {"FALHA"}
    assert protecao.resumo(1)["falhas"] >= 1


@lab
def test_troca_com_o_a1_segue_igual(presidio, monkeypatch):
    """O A1 recebe exatamente o que recebia, com o Presidio no ar ou não."""
    from a0.agentes import cliente
    from sinergia_comum.cifra import cifrar

    protecao.bd.executar("""UPDATE configuracao.agente SET situacao = 'APROVADO', esquema = 'http', host = 'a1', porta = 1,
                            token_cifrado = :t WHERE agente = 'A1'""", t=cifrar("t"))
    recebido = []

    def a1(req):
        t = json.loads(req.content)
        recebido.append(t)
        return httpx.Response(200, json={"tipo": "RESULTADO", "acao": t["acao"], "origem": "A1", "destino": "A0", "status": "OK",
                                         "em_resposta_a": t["id_mensagem"], "payload": {}, "correlacao": t["correlacao"]})

    monkeypatch.setattr(cliente, "transporte", httpx.MockTransport(a1))
    monkeypatch.setenv("A0_FUNDO_SINCRONO", "1")
    for ligado in (True, False):
        presidio.ligado = ligado
        d = cliente.despachar("a1.conversar", contexto={"id_colaborador": 1, "perfil": "COLABORADOR"}, payload=TAREFA["payload"],
                              registro_inicial=TAREFA["registro_inicial"])
        assert d.ok and recebido[-1]["payload"] == TAREFA["payload"] and recebido[-1]["registro_inicial"] == TAREFA["registro_inicial"]
        assert {x["direcao"] for x in _linhas(d.id_mensagem)} == {"ENVIO", "RESPOSTA"}


@lab
def test_pagina_so_para_admin():
    from a0 import principal

    from ..acompanhamento.conftest import Pessoa

    r = Pessoa(principal.app, "admin").c.get("/admin/protecao")
    assert r.status_code == 200 and "Modo de observação" in r.text and "poderia" in r.text.lower()
    assert Pessoa(principal.app, "rh").c.get("/admin/protecao").status_code == 403


