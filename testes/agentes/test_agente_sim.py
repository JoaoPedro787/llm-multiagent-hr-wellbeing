"""Agente simulado (seção 9): cadastro, sinal, /tarefas síncrono e assíncrono, envio do resultado, modelos."""

import json
import uuid

import httpx
import pytest
from agente_sim import modelos
from sinergia_contratos import ACOES, Resultado

from .conftest import TESTE, exemplo


def test_saude_e_cartao(agente):
    c, _ = agente("A2")
    s = c.get("/saude").json()
    assert s["ok"] and s["agente"] == "A2" and s["modo"] == "automatico" and s["tarefas_pendentes"] == 0
    cartao = c.get("/cartao").json()
    assert cartao["protocolo"] == "sinergia/1" and cartao["transporte"] == "REST"
    assert {a["acao"] for a in cartao["acoes"]} == {a for a, v in ACOES.items() if v[0] == "A2"}


def test_sem_token_recusa(agente):
    c, _ = agente("A1")
    assert c.post("/tarefas", json=exemplo("a1.conversar")).status_code == 401


def test_token_certo_aceita_e_teste_sem_token_so_antes_da_aprovacao(agente):
    c, srv = agente("A1")
    srv.armazem.set("token", "abc")
    srv.armazem.set("situacao", "APROVADO")
    assert c.post("/tarefas", json=exemplo("a1.conversar"), headers={"Authorization": "Bearer abc"}).status_code == 200
    t = exemplo("a1.conversar") | {"id_mensagem": str(uuid.uuid4())}
    assert c.post("/tarefas", json=t, headers=TESTE).status_code == 401  # aprovado: só com token
    srv.armazem.set("situacao", "AGUARDANDO_APROVACAO")
    assert c.post("/tarefas", json=t, headers=TESTE).status_code == 200


def test_envelope_invalido_explica_o_erro(agente):
    c, _ = agente("A1")
    t = exemplo("a1.conversar")
    t.pop("contexto")
    t["acao"] = "a1.inexistente"
    r = c.post("/tarefas", json=t, headers=TESTE)
    assert r.status_code == 422
    assert r.json()["detalhes"]


def test_tarefa_de_outro_agente(agente):
    c, _ = agente("A1")
    r = c.post("/tarefas", json=exemplo("a2.responder"), headers=TESTE)
    assert r.status_code == 422 and "A2" in r.json()["erro"]


def test_automatico_responde_200_e_e_idempotente(agente):
    c, _ = agente("A1")
    t = exemplo("a1.registrar_formulario")
    r1 = c.post("/tarefas", json=t, headers=TESTE)
    assert r1.status_code == 200
    res = Resultado.model_validate(r1.json())
    assert str(res.em_resposta_a) == t["id_mensagem"]
    assert res.estado_proposto == "VALIDADO"
    assert res.payload["atestado"]["dias"] == 2 and res.payload["atestado"]["fim"] == "2026-11-21"
    assert [e.tipo for e in res.eventos] == ["atestado.registrado"]
    r2 = c.post("/tarefas", json=t, headers=TESTE)
    assert r2.json() == r1.json()
    assert c.get("/api/tarefas").json()[0]["status"] == "respondida"


def test_variante_padrao_configuravel(agente):
    c, _ = agente("A1")
    c.post("/api/config", json={"variantes": {"a1.registrar_formulario": "div_profissional"}})
    res = c.post("/tarefas", json=exemplo("a1.registrar_formulario"), headers=TESTE).json()
    assert res["estado_proposto"] == "EM_VALIDACAO_RH"
    assert res["payload"]["divergencias"][0]["tipo"] == "PROFISSIONAL_FORA_DA_LISTA"
    assert {e["tipo"] for e in res["eventos"]} == {"atestado.registrado", "atestado.em_validacao_rh"}


def test_decisao_do_rh_segue_a_tarefa(agente):
    c, _ = agente("A1")
    t = exemplo("a1.aplicar_decisao_rh")
    t["payload"]["decisao"] = "rejeitar"
    res = c.post("/tarefas", json=t, headers=TESTE).json()
    assert res["estado_proposto"] == "ENCERRADO"


def test_relato_de_epi_abre_solicitacao(agente):
    c, _ = agente("A2")
    t = exemplo("a2.responder")
    t["payload"]["subtipo"] = "avaria"
    res = c.post("/tarefas", json=t, headers=TESTE).json()
    assert res["payload"]["id_solicitacao_epi"] >= 5000
    assert res["eventos"][0]["tipo"] == "solicitacao_epi.aberta"


@pytest.fixture
def legado_a3(monkeypatch):
    """As ações antigas do A3 moram dentro do A3 novo (A3-sinergia/legado)."""
    monkeypatch.setattr(modelos, "PASTA", modelos.PASTA / "A3-sinergia" / "legado")


def test_manual_responde_202_e_envia_ao_a0(agente, legado_a3):
    c, srv = agente("A3")
    recebidos = []

    def a0_falso(request: httpx.Request):
        recebidos.append((request.url.path, request.headers.get("authorization"), json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "aplicado": True})

    srv.transporte = httpx.MockTransport(a0_falso)
    srv.armazem.set("token", "tok-a3")
    c.post("/api/config", json={"modo": "manual"})
    t = exemplo("a3.verificar_caso")
    r = c.post("/tarefas", json=t, headers={"Authorization": "Bearer tok-a3"})
    assert r.status_code == 202 and r.json() == {"aceita": True, "id_mensagem": t["id_mensagem"], "modo": "manual"}
    assert c.get("/saude").json()["tarefas_pendentes"] == 1
    envio = c.post(f"/api/tarefas/{t['id_mensagem']}/enviar", json={"variante": "divergencia_ponto"}).json()
    assert envio["status"] == "respondida" and envio["resposta_a0"]["http"] == 200
    caminho, auth, corpo = recebidos[0]
    assert caminho == "/agentes/resultados" and auth == "Bearer tok-a3"
    res = Resultado.model_validate(corpo)
    assert res.estado_proposto == "DIVERGENCIA" and str(res.em_resposta_a) == t["id_mensagem"]
    assert c.get("/saude").json()["tarefas_pendentes"] == 0


def test_manual_com_json_editado_invalido(agente, legado_a3):
    c, srv = agente("A3")
    srv.armazem.set("token", "t")
    c.post("/api/config", json={"modo": "manual"})
    t = exemplo("a3.rotina_diaria")
    c.post("/tarefas", json=t, headers={"Authorization": "Bearer t"})
    r = c.post(f"/api/tarefas/{t['id_mensagem']}/enviar", json={"corpo": {"status": "TALVEZ"}})
    assert r.status_code == 422


def test_console_abre(agente):
    c, _ = agente("A1")
    c.post("/tarefas", json=exemplo("a1.processar_documento"), headers=TESTE)
    html = c.get("/").text
    assert "Sinerg" in html and "A1 — Recepção de atestados" in html and "a1.processar_documento" in html
    assert "a1.processar_documento" in c.get("/parcial/tarefas").text
    id_msg = exemplo("a1.processar_documento")["id_mensagem"]
    detalhe = c.get(f"/parcial/tarefas/{id_msg}").text
    assert "TAREFA recebida do A0" in detalhe


def test_cadastro_e_sinal(agente):
    import asyncio

    _, srv = agente("A2")
    chamadas = []

    def a0_falso(request: httpx.Request):
        chamadas.append(request.url.path)
        if request.url.path == "/agentes/registrar":
            corpo = json.loads(request.content)
            assert corpo["codigo_registro"] and corpo["endereco"]["host"] == "agente-a2" and corpo["cartao"]["agente"] == "A2"
            return httpx.Response(200, json={"id_agente": "A2", "situacao": "AGUARDANDO_APROVACAO", "token": "novo"})
        if request.headers.get("authorization") == "Bearer novo":
            return httpx.Response(200, json={"situacao": "APROVADO"})
        return httpx.Response(401, json={})

    async def rodar():
        async with httpx.AsyncClient(transport=httpx.MockTransport(a0_falso)) as cli:
            await srv.registrar(cli)
            assert srv.armazem.get("token") == "novo"
            await srv.sinal(cli)
            assert srv.armazem.get("situacao") == "APROVADO" and srv.armazem.get("ultimo_sinal")
            srv.armazem.set("token", "velho")
            await srv.sinal(cli)
            assert srv.armazem.get("token") is None  # 401: vai se cadastrar de novo

    asyncio.run(rodar())
    assert chamadas == ["/agentes/registrar", "/agentes/A2/sinal", "/agentes/A2/sinal"]


@pytest.mark.parametrize("agente_nome", ["A1", "A2"])
def test_todos_os_modelos_geram_resultado_valido(agente_nome):
    """Cada variante de cada ação, preenchida com a TAREFA de exemplo, valida no schema sinergia/1."""
    total = 0
    for acao in modelos.acoes(agente_nome):
        t = exemplo(acao)
        for v in modelos.variantes(agente_nome, acao):
            res = modelos.montar_resultado(agente_nome, t, v)
            Resultado.model_validate(res)
            total += 1
    assert total >= 8


def test_modelos_antigos_do_a3_geram_resultado_valido(legado_a3):
    antigas = [a for a, v in ACOES.items() if v[0] == "A3" and a != "a3.acompanhar"]
    total = 0
    for acao in antigas:
        for v in modelos.variantes("A3", acao):
            Resultado.model_validate(modelos.montar_resultado("A3", exemplo(acao), v))
            total += 1
    assert len(antigas) == 6 and total >= 8


def test_variantes_minimas_da_especificacao(monkeypatch):
    esperado = {
        ("A1", "a1.conversar"): 2, ("A1", "a1.processar_documento"): 4, ("A1", "a1.confirmar"): 4,
        ("A1", "a1.registrar_formulario"): 4, ("A1", "a1.aplicar_decisao_rh"): 3, ("A1", "a1.registrar_baixa_fisica"): 1,
        ("A2", "a2.responder"): 3, ("A2", "a2.gerar_lembretes"): 2, ("A2", "a2.recomendar_beneficios"): 2,
        ("A3", "a3.abrir_acompanhamento"): 1, ("A3", "a3.avisar_evento"): 1, ("A3", "a3.verificar_caso"): 2,
        ("A3", "a3.rotina_diaria"): 2, ("A3", "a3.consultar_dados"): 2, ("A3", "a3.consultar_alertas"): 2,
    }
    padrao = modelos.PASTA
    for (ag, acao), n in esperado.items():
        monkeypatch.setattr(modelos, "PASTA", padrao / "A3-sinergia" / "legado" if ag == "A3" else padrao)
        proprias = [v for v in modelos.variantes(ag, acao) if not v.startswith("erro_")]
        assert len(proprias) >= n, (acao, proprias)
        assert {"erro_reprocessavel", "erro_nao_reprocessavel"} <= set(modelos.variantes(ag, acao))
