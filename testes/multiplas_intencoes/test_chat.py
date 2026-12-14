"""Vários pedidos na mesma mensagem do chat: segmentação, encaminhamento, resposta única, falha, confirmação e espera."""

import json
import re

from .conftest import resultado


def a0(msgs):
    return [m for m in msgs if m["autor"] != "PESSOA"]


def tarefas(mundo, acao=None):
    return [t for t in mundo.agentes.tarefas if acao is None or t["acao"] == acao]


def resposta_unica(msgs):
    respostas = a0(msgs)
    assert len(respostas) == 1, [(m["autor"], m["conteudo"][:60]) for m in respostas]
    assert respostas[0]["dados"]["multiplos"]
    return respostas[0]


# ---------------------------------------------------------------- 1. dois pedidos, dois agentes
def test_beneficios_e_atestado_vao_ao_a2_e_ao_a1_numa_resposta(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Quais benefícios tenho e como envio um atestado?")
    assert [m["autor"] for m in msgs][0] == "PESSOA" and sum(m["autor"] == "PESSOA" for m in msgs) == 1
    r = resposta_unica(msgs)
    s1, s2 = r["dados"]["secoes"]
    assert (s1["n"], s1["titulo"], s1["trecho"], s1["status"]) == (1, "Férias e benefícios", "Quais benefícios tenho", "CONCLUIDA")
    assert (s2["n"], s2["titulo"], s2["trecho"], s2["status"]) == (2, "Envio de atestado", "como envio um atestado?", "CONCLUIDA")
    assert s1["autor"] == "A2" and "[A2] Quais benefícios tenho" in s1["texto"] and s1["fontes"] == ["Política interna"]
    assert s2["autor"] == "A1" and "[A1] como envio um atestado?" in s2["texto"]
    # cada agente recebe só o seu trecho, não a mensagem inteira
    a2, = tarefas(mundo, "a2.responder")
    a1, = tarefas(mundo, "a1.conversar")
    assert a2["payload"]["pergunta"] == "Quais benefícios tenho" and a2["payload"]["intencao"] == "F2"
    assert a1["payload"]["texto"] == "como envio um atestado?" and "benefícios" not in a1["payload"]["historico_resumo"]
    # o roteamento do A1 continua o de sempre: abre o caso do chat
    assert a1["correlacao"]["id_caso"] and r["rastro"]["rota"]["como"] == "segmentacao_regras"
    assert [x["destinos"] for x in r["rastro"]["subtarefas"]] == [["A2"], ["A1"]]
    html = p.html()
    assert "1. Férias e benefícios" in html and "2. Envio de atestado" in html and html.index("1. Férias") < html.index("2. Envio")


# ---------------------------------------------------------------- 2. dois pedidos, mesmo agente
def test_dois_pedidos_ao_mesmo_agente(pessoa, mundo):
    p = pessoa()
    r = resposta_unica(p.diz("Qual luva devo usar na prensa? E quando é meu exame periódico?"))
    assert [(x["titulo"], x["status"], x["autor"]) for x in r["dados"]["secoes"]] == [
        ("Equipamentos de proteção", "CONCLUIDA", "A2"), ("Saúde ocupacional", "CONCLUIDA", "A2")]
    enviados = tarefas(mundo, "a2.responder")
    assert [(t["payload"]["intencao"], t["payload"]["pergunta"]) for t in enviados] == [
        ("F5", "Qual luva devo usar na prensa?"), ("F4", "E quando é meu exame periódico?")]


def test_mesmo_assunto_separado_pelo_llm(pessoa, mundo, monkeypatch):
    """Com o LLM, duas perguntas distintas do mesmo assunto viram duas subtarefas (sem LLM, juntariam)."""
    from a0 import llm

    p = pessoa()
    monkeypatch.setattr(llm, "segmentar_pedidos", lambda t: [
        llm.PedidoSegmentado(trecho="Posso dividir minhas férias", pedido="Posso dividir minhas férias?", contexto=""),
        llm.PedidoSegmentado(trecho="quando cai o vale-alimentação?", pedido="Quando cai o vale-alimentação?", contexto="")])
    r = resposta_unica(p.diz("Posso dividir minhas férias e quando cai o vale-alimentação?"))
    assert [x["titulo"] for x in r["dados"]["secoes"]] == ["Férias e benefícios", "Férias e benefícios"]
    assert [t["payload"]["pergunta"] for t in tarefas(mundo, "a2.responder")] == ["Posso dividir minhas férias?", "Quando cai o vale-alimentação?"]
    assert r["rastro"]["rota"]["como"] == "segmentacao_llm"


def test_referencia_compartilhada_vai_no_contexto(pessoa, mundo, monkeypatch):
    from a0 import llm

    p = pessoa()
    monkeypatch.setattr(llm, "segmentar_pedidos", lambda t: [
        llm.PedidoSegmentado(trecho="Fui ao dentista ontem, como mando esse documento", pedido="Como mando o atestado do dentista de ontem?",
                             contexto="consulta no dentista ontem"),
        llm.PedidoSegmentado(trecho="quando é meu exame periódico?", pedido="Quando é meu exame periódico?", contexto="")])
    resposta_unica(p.diz("Fui ao dentista ontem, como mando esse documento e quando é meu exame periódico?"))
    a1, = tarefas(mundo, "a1.conversar")
    a2, = tarefas(mundo, "a2.responder")
    assert a1["payload"]["texto"] == "Como mando o atestado do dentista de ontem?" and "consulta no dentista ontem" in a1["payload"]["historico_resumo"]
    assert "dentista" not in a2["payload"]["pergunta"] + a2["payload"]["historico_resumo"]


# ---------------------------------------------------------------- 3. um pedido com "e"
def test_um_pedido_com_e_continua_uma_tarefa(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Quero mandar meu atestado e a declaração de comparecimento")
    assert not any((m["dados"] or {}).get("multiplos") for m in msgs)
    a1, = tarefas(mundo)
    assert a1["payload"]["texto"] == "Quero mandar meu atestado e a declaração de comparecimento"


def test_relato_e_pedido_do_mesmo_assunto_sao_um_pedido(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Faltei ontem e quero enviar o atestado")
    assert not any((m["dados"] or {}).get("multiplos") for m in msgs)
    assert [t["payload"]["texto"] for t in tarefas(mundo)] == ["Faltei ontem e quero enviar o atestado"]


def test_llm_junta_mas_ha_dois_assuntos_por_palavra_chave(pessoa, mundo, monkeypatch):
    """Benefícios e atestado são assuntos distintos reconhecidos por regra: o LLM juntar não descarta nenhum."""
    from a0 import llm

    p = pessoa()
    monkeypatch.setattr(llm, "segmentar_pedidos", lambda t: [llm.PedidoSegmentado(trecho=t, pedido=t, contexto="")])
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    assert [x["titulo"] for x in r["dados"]["secoes"]] == ["Férias e benefícios", "Envio de atestado"] and len(tarefas(mundo)) == 2


# ---------------------------------------------------------------- 4. falha, confirmação e espera
def test_agente_fora_do_ar_nao_derruba_os_outros_pedidos(pessoa, mundo):
    p = pessoa()
    mundo.agentes.modo["A1"] = "fora"
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    s1, s2 = r["dados"]["secoes"]
    assert s1["status"] == "CONCLUIDA" and "[A2] Quais benefícios tenho" in s1["texto"]
    assert s2["status"] == "FALHOU" and s2["rotulo_status"] == "não concluído" and "indisponível" in s2["texto"]
    assert "Registrar ausência" in s2["texto"]


def test_excecao_numa_subtarefa_preserva_a_outra(pessoa, mundo, monkeypatch):
    from a0.grafo import conversa

    p = pessoa()

    def quebra(s):
        raise RuntimeError("defeito simulado")

    monkeypatch.setattr(conversa, "preparar_a2", quebra)
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    s1, s2 = r["dados"]["secoes"]
    assert s1["status"] == "FALHOU" and "Não consegui concluir" in s1["texto"]
    assert s2["status"] == "CONCLUIDA" and "[A1]" in s2["texto"]


def test_confirmacao_pendente_e_resultado_do_outro_pedido(pessoa, mundo, banco):
    p = pessoa()
    r = resposta_unica(p.diz("Preciso ver meu holerite e quando é meu exame periódico?"))
    s1, s2 = r["dados"]["secoes"]
    assert s1["titulo"] == "Assunto com o RH" and s1["status"] == "CONFIRMACAO" and s1["rotulo_status"] == "precisa da sua resposta"
    assert [b["botao"] for b in s1["botoes"]] == ["rh_sim", "rh_nao"]
    assert s2["status"] == "CONCLUIDA" and "[A2] quando é meu exame periódico?" in s2["texto"]
    # a confirmação continua valendo na mensagem seguinte, só com o pedido do RH
    p.diz(botao="rh_sim")
    assert banco.valor("""SELECT assunto FROM orquestracao.conversa_humana WHERE id_solicitante = :u ORDER BY 1 DESC LIMIT 1""",
                       u=p.u["id_usuario"]) == "Preciso ver meu holerite"


def test_espera_assincrona_retoma_sem_repetir_chamadas(pessoa, mundo):
    from a0.casos import processador

    p = pessoa()
    mundo.agentes.modo["A2"] = "assincrono"
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    s1, s2 = r["dados"]["secoes"]
    assert s1["status"] == "AGUARDANDO" and "Aguardando o A2" in s1["texto"] and r["dados"]["aguardando"]
    assert s2["status"] == "CONCLUIDA" and "[A1]" in s2["texto"]
    assert len(tarefas(mundo)) == 2
    a2 = tarefas(mundo, "a2.responder")[0]
    assert processador.resultado_assincrono(processador.tarefa(a2["id_mensagem"]), resultado(a2, "Você tem plano de saúde e vale-refeição."))
    depois = p.mensagens(r["id_mensagem"] - 1)
    r2 = resposta_unica(depois)  # a mesma mensagem, atualizada; nenhuma outra
    assert r2["id_mensagem"] == r["id_mensagem"] and not r2["dados"]["aguardando"]
    s1, s2 = r2["dados"]["secoes"]
    assert s1["status"] == "CONCLUIDA" and s1["texto"].endswith("Você tem plano de saúde e vale-refeição.") and "Aguardando" not in s1["texto"]
    assert s2["texto"] == r["dados"]["secoes"][1]["texto"]
    assert len(tarefas(mundo)) == 2  # retomar não chamou ninguém de novo


def test_espera_que_expira_fica_na_secao(pessoa, mundo):
    from a0.casos import processador

    p = pessoa()
    mundo.agentes.modo["A2"] = "assincrono"
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    a2 = tarefas(mundo, "a2.responder")[0]
    processador.tarefa_expirada(processador.tarefa(a2["id_mensagem"]))
    r2 = resposta_unica(p.mensagens(r["id_mensagem"] - 1))
    assert r2["dados"]["secoes"][0]["status"] == "FALHOU" and "não respondeu a tempo" in r2["dados"]["secoes"][0]["texto"]
    assert r2["dados"]["secoes"][1]["status"] == "CONCLUIDA"


def test_duas_esperas_retomam_na_ordem_em_que_chegam(pessoa, mundo):
    from a0.casos import processador

    p = pessoa()
    mundo.agentes.modo.update(A1="assincrono", A2="assincrono")
    r = resposta_unica(p.diz("Quais benefícios tenho e como envio um atestado?"))
    a2, a1 = tarefas(mundo, "a2.responder")[0], tarefas(mundo, "a1.conversar")[0]
    processador.resultado_assincrono(processador.tarefa(a1["id_mensagem"]), resultado(a1, "Anexe a foto do atestado."))
    meio = resposta_unica(p.mensagens(r["id_mensagem"] - 1))
    assert [x["status"] for x in meio["dados"]["secoes"]] == ["AGUARDANDO", "CONCLUIDA"] and meio["dados"]["aguardando"]
    processador.resultado_assincrono(processador.tarefa(a2["id_mensagem"]), resultado(a2, "Plano de saúde."))
    fim = resposta_unica(p.mensagens(r["id_mensagem"] - 1))
    assert [x["status"] for x in fim["dados"]["secoes"]] == ["CONCLUIDA", "CONCLUIDA"] and not fim["dados"]["aguardando"]
    assert len(tarefas(mundo)) == 2


# ---------------------------------------------------------------- 5. intenção única e segurança
def test_intencao_unica_continua_como_antes(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Posso dividir minhas férias?")
    respostas = a0(msgs)
    assert [(m["autor"], m["tipo"]) for m in respostas] == [("A2", "TEXTO")]
    assert respostas[0]["conteudo"] == "[A2] Posso dividir minhas férias?" and "secoes" not in (respostas[0]["dados"] or {})
    t, = tarefas(mundo)
    assert t["payload"]["pergunta"] == "Posso dividir minhas férias?" and t["payload"]["historico_resumo"] == ""


def test_mensagem_sensivel_nao_e_dividida(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Quais benefícios tenho e não aguento mais o assédio do meu líder")
    respostas = a0(msgs)
    assert len(respostas) == 1 and "188" in respostas[0]["conteudo"] and not (respostas[0]["dados"] or {}).get("multiplos")
    assert tarefas(mundo) == []


# ---------------------------------------------------------------- caso principal e os cenários da revisão
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _blocos(r):
    return [(x["n"], x["titulo"], x["trecho"], x["status"], x["autor"]) for x in r["dados"]["secoes"]]


def test_principal_epis_e_atestado_sem_llm(pessoa, mundo):
    """A falha: sem o LLM, "EPIs" não casava com "epi" e o pedido era engolido pelo de atestado (só o A1 respondia)."""
    p = pessoa()
    r = resposta_unica(p.diz("Quais EPIs devo pedir e como envio um atestado?"))
    assert _blocos(r) == [(1, "Equipamentos de proteção", "Quais EPIs devo pedir", "CONCLUIDA", "A2"),
                          (2, "Envio de atestado", "como envio um atestado?", "CONCLUIDA", "A1")]
    assert [(t["destino"], t["acao"]) for t in tarefas(mundo)] == [("A2", "a2.responder"), ("A1", "a1.conversar")]
    a2, a1 = tarefas(mundo)
    assert (a2["payload"]["pergunta"], a2["payload"]["intencao"], a2["payload"]["historico_resumo"]) == ("Quais EPIs devo pedir", "F5", "")
    assert a1["payload"]["texto"] == "como envio um atestado?" and "EPI" not in a1["payload"]["historico_resumo"]
    ids = [x["id"] for x in r["dados"]["secoes"]]
    assert len(set(ids)) == 2 and all(re.fullmatch(r"[0-9a-f]{12}", i) for i in ids)
    html = p.html()
    assert html.index("1. Equipamentos de proteção") < html.index("2. Envio de atestado")
    assert "[A2] Quais EPIs devo pedir" in html and "[A1] como envio um atestado?" in html


def test_um_pedido_so_qual_epi_protege_olhos_e_rosto(pessoa, mundo):
    p = pessoa()
    msgs = p.diz("Qual EPI protege olhos e rosto?")
    assert not any((m["dados"] or {}).get("multiplos") for m in msgs)
    t, = tarefas(mundo)
    assert (t["acao"], t["payload"]["pergunta"], t["payload"]["intencao"]) == ("a2.responder", "Qual EPI protege olhos e rosto?", "F5")


def test_bem_estar_e_estresse_seguem_as_rotas_reais(pessoa, mundo):
    p = pessoa()
    r = resposta_unica(p.diz("Quero lembretes de pausa. Estou muito estressado com o trabalho."))
    assert [(x["titulo"], x["autor"]) for x in r["dados"]["secoes"]] == [("Pausas e ergonomia", "A2"), ("Estresse e apoio", "A0")]
    assert [(t["destino"], t["acao"]) for t in tarefas(mundo)] == [("A2", "a2.responder"), ("A3", "a3.acompanhar")]
    a2, a3 = tarefas(mundo)
    assert a2["payload"]["intencao"] == "F1" and "estress" not in a2["payload"]["pergunta"]
    assert a3["payload"]["intencao"] == "estresse_relatado" and "pausa" not in json.dumps(a3["payload"])
    assert "[A3] estresse_relatado" in r["dados"]["secoes"][1]["texto"]


def test_atestado_epi_e_estresse_na_mesma_frase(pessoa, mundo):
    p = pessoa()
    r = resposta_unica(p.diz("quero enviar atestado, trocar meu epi e tenho estresse laboral"))
    secoes = r["dados"]["secoes"]
    assert [(x["trecho"], x["autor"]) for x in secoes] == [
        ("quero enviar atestado", "A1"), ("trocar meu epi", "A2"), ("tenho estresse laboral", "A0"),
    ]
    assert len({x["id"] for x in secoes}) == 3
    assert [t["acao"] for t in tarefas(mundo)] == ["a1.conversar", "a2.responder", "a3.acompanhar"]
    assert secoes[2]["link_teste"]["url"] == "/chat/teste/1"
    html = p.html()
    assert '[A1] quero enviar atestado' in html and '[A2] trocar meu epi' in html
    assert 'href="/chat/teste/1"' in html


def test_estresse_e_beneficios_sem_verbo(pessoa, mundo):
    r = resposta_unica(pessoa().diz("estresse e beneficios"))
    assert [x["trecho"] for x in r["dados"]["secoes"]] == ["estresse", "beneficios"]
    assert [t["acao"] for t in tarefas(mundo)] == ["a3.acompanhar", "a2.responder"]


def test_anexo_vai_so_ao_atestado_e_duvida_ao_a2(pessoa, mundo, banco):
    p = pessoa()
    msgs = p.diz("Qual EPI devo usar na prensa?", arquivo=("atestado.png", PNG, "image/png"))
    assert [m["tipo"] for m in msgs if m["autor"] == "PESSOA"] == ["ANEXO", "TEXTO"]
    r = resposta_unica(msgs)
    assert _blocos(r) == [(1, "Envio de atestado", "[anexo: atestado.png]", "CONFIRMACAO", "A1"),
                          (2, "Equipamentos de proteção", "Qual EPI devo usar na prensa?", "CONCLUIDA", "A2")]
    a1, a2 = tarefas(mundo)
    assert a1["acao"] == "a1.processar_documento" and a1["payload"]["arquivo"]["mime"] == "image/png"
    assert a2["acao"] == "a2.responder" and set(a2["payload"]) >= {"pergunta"} and "arquivo" not in a2["payload"]
    assert a2["payload"]["pergunta"] == "Qual EPI devo usar na prensa?" and a2["payload"]["historico_resumo"] == ""
    s1 = r["dados"]["secoes"][0]
    assert s1["campos"]["inicio"] == "2026-12-09" and r["id_caso"] == s1["id_caso"]
    html = p.html()
    assert 'value="confirmar_atestado"' in html and f'name="subtarefa" value="{s1["id"]}"' in html
    # a conferência no bloco: só ele avança; nada mais é despachado de novo
    p.diz(botao="confirmar_atestado", subtarefa=s1["id"])
    assert [t["acao"] for t in tarefas(mundo)] == ["a1.processar_documento", "a2.responder", "a1.confirmar"]
    depois = banco.linha("SELECT * FROM orquestracao.mensagem WHERE id_mensagem = :i", i=r["id_mensagem"])
    b1, b2 = depois["dados"]["secoes"]
    assert b1["status"] == "CONCLUIDA" and "Você conferiu os dados" in b1["texto"] and b2 == r["dados"]["secoes"][1]
    assert banco.valor("SELECT estado FROM orquestracao.caso WHERE id_caso = :c", c=s1["id_caso"]) == "EM_VALIDACAO_RH"
    assert 'value="confirmar_atestado"' not in p.html()


def test_confirmacao_do_rh_correlacionada_pelo_bloco(pessoa, mundo, banco):
    p = pessoa()
    r = resposta_unica(p.diz("Preciso ver meu holerite e quando é meu exame periódico?"))
    rh, a2 = r["dados"]["secoes"]
    assert rh["status"] == "CONFIRMACAO" and f'name="subtarefa" value="{rh["id"]}"' in p.html()
    p.diz(botao="rh_sim", subtarefa=rh["id"])
    conversas = banco.linhas("SELECT assunto FROM orquestracao.conversa_humana WHERE id_solicitante = :u", u=p.u["id_usuario"])
    assert [c["assunto"] for c in conversas] == ["Preciso ver meu holerite"]
    depois = banco.linha("SELECT dados FROM orquestracao.mensagem WHERE id_mensagem = :i", i=r["id_mensagem"])["dados"]["secoes"]
    assert depois[0]["status"] == "CONCLUIDA" and depois[0]["botoes"] == [] and depois[1] == a2
    # clique repetido no mesmo bloco: não abre outra conversa
    msgs = p.diz(botao="rh_sim", subtarefa=rh["id"])
    assert "já foi atendido" in msgs[-1]["conteudo"]
    assert banco.valor("SELECT count(*) FROM orquestracao.conversa_humana WHERE id_solicitante = :u", u=p.u["id_usuario"]) == 1
    assert len(tarefas(mundo)) == 1


def test_regras_conferem_o_llm_que_junta_assuntos_diferentes(pessoa, mundo, monkeypatch):
    """Falha vista ao vivo: o LLM devolveu 1 pedido para pausa + estresse e só o A3 respondeu."""
    from a0 import llm

    p = pessoa()
    texto = "Quero lembretes de pausa. Estou muito estressado com o trabalho."
    monkeypatch.setattr(llm, "segmentar_pedidos", lambda t: [llm.PedidoSegmentado(trecho=t, pedido=t, contexto="")])
    r = resposta_unica(p.diz(texto))
    assert [x["titulo"] for x in r["dados"]["secoes"]] == ["Pausas e ergonomia", "Estresse e apoio"]
    assert [t["destino"] for t in tarefas(mundo)] == ["A2", "A3"] and r["rastro"]["rota"]["como"] == "segmentacao_regras_conferindo_llm"


def test_llm_decide_quando_as_regras_nao_tem_evidencia(pessoa, mundo, monkeypatch):
    from a0 import llm

    p = pessoa()
    monkeypatch.setattr(llm, "segmentar_pedidos", lambda t: [llm.PedidoSegmentado(trecho=t, pedido=t, contexto="")])
    msgs = p.diz("Faltei ontem e quero enviar o atestado")
    assert not any((m["dados"] or {}).get("multiplos") for m in msgs) and len(tarefas(mundo)) == 1
