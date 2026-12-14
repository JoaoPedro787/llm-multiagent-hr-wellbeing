"""Ponta a ponta: vários pedidos numa mensagem do chat, com o A0 e os agentes A1 e A2 de verdade.

Só precisa do A0 em localhost:8000 e dos agentes aprovados (o A0 fala com eles pela rede do Docker; as portas
dos agentes não precisam estar publicadas no host).
"""

import httpx
import pytest

from .conftest import A0, bd, colaborador_livre, entrar


@pytest.fixture(scope="module")
def no_ar():
    try:
        httpx.get(f"{A0}/saude", timeout=3).raise_for_status()
    except httpx.HTTPError:
        pytest.skip("A0 fora do ar: rode `make up`")
    situacao = {r["agente"]: r["situacao"] for r in bd().linhas("SELECT agente, situacao FROM configuracao.agente")}
    if situacao.get("A1") != "APROVADO" or situacao.get("A2") != "APROVADO":
        pytest.skip("A1 e A2 precisam estar aprovados: rode `make agentes`")


def _conversa(login: str) -> list[dict]:
    u = bd().linha("SELECT id_usuario FROM cadastro.usuario WHERE login = :l", l=login)
    c = bd().linha("SELECT * FROM orquestracao.conversa WHERE id_usuario = :u AND ativa ORDER BY id_conversa DESC LIMIT 1", u=u["id_usuario"])
    return bd().linhas("SELECT * FROM orquestracao.mensagem WHERE id_conversa = :c ORDER BY id_mensagem", c=c["id_conversa"])


def test_beneficios_e_atestado_numa_resposta(no_ar):
    c = colaborador_livre(email=False)
    s = entrar(c["login"])
    s.post("/chat/mensagem", data={"texto": "Quais benefícios tenho e como envio um atestado?"})
    msgs = _conversa(c["login"])
    pessoa = max(i for i, m in enumerate(msgs) if m["autor"] == "PESSOA")
    respostas = msgs[pessoa + 1:]
    assert len(respostas) == 1 and respostas[0]["autor"] == "A0"
    secoes = respostas[0]["dados"]["secoes"]
    assert [(x["titulo"], x["autor"], x["status"]) for x in secoes] == [("Férias e benefícios", "A2", "CONCLUIDA"), ("Envio de atestado", "A1", "CONCLUIDA")]
    assert all(x["texto"] and x["texto"] != "—" for x in secoes)
    acoes = bd().linhas("""SELECT acao, tarefa -> 'payload' AS payload FROM orquestracao.tarefa_agente
                           WHERE thread_id = (SELECT thread_id FROM orquestracao.conversa WHERE id_conversa = :c) ORDER BY id_tarefa_agente""",
                        c=msgs[0]["id_conversa"])
    # cada agente recebe só o seu pedido (com o LLM ligado, reescrito para ser entendido sozinho)
    assert [a["acao"] for a in acoes] == ["a2.responder", "a1.conversar"]
    a2, a1 = (a["payload"].get("pergunta") or a["payload"].get("texto") for a in acoes)
    assert "benef" in a2.lower() and "atestado" not in a2.lower()
    assert "atestado" in a1.lower() and "benef" not in a1.lower()
    html = s.get("/chat").text
    assert "1. Férias e benefícios" in html and "2. Envio de atestado" in html


def test_intencao_unica_nao_muda(no_ar):
    c = colaborador_livre(email=False)
    s = entrar(c["login"])
    s.post("/chat/mensagem", data={"texto": "Posso dividir minhas férias?"})
    resp = _conversa(c["login"])[-1]
    assert resp["autor"] == "A2" and resp["dados"]["fontes"] and "secoes" not in resp["dados"]


def _pedir(texto: str) -> tuple[list[dict], list[dict]]:
    c = colaborador_livre(email=False)
    s = entrar(c["login"])
    s.post("/chat/mensagem", data={"texto": texto})
    msgs = _conversa(c["login"])
    pessoa = max(i for i, m in enumerate(msgs) if m["autor"] == "PESSOA")
    acoes = bd().linhas("""SELECT acao, tarefa -> 'payload' AS payload FROM orquestracao.tarefa_agente
                           WHERE thread_id = (SELECT thread_id FROM orquestracao.conversa WHERE id_conversa = :c) ORDER BY id_tarefa_agente""",
                        c=msgs[0]["id_conversa"])
    return msgs[pessoa + 1:], acoes


def test_dois_pedidos_ao_mesmo_agente(no_ar):
    respostas, acoes = _pedir("Qual luva devo usar na prensa? E quando é meu exame periódico?")
    assert len(respostas) == 1
    assert [(x["titulo"], x["autor"], x["status"]) for x in respostas[0]["dados"]["secoes"]] == [
        ("Equipamentos de proteção", "A2", "CONCLUIDA"), ("Saúde ocupacional", "A2", "CONCLUIDA")]
    assert [(a["acao"], a["payload"]["intencao"]) for a in acoes] == [("a2.responder", "F5"), ("a2.responder", "F4")]


@pytest.mark.parametrize("texto", ["Quero mandar meu atestado e a declaração de comparecimento", "Faltei ontem e quero enviar o atestado"])
def test_um_pedido_com_e(no_ar, texto):
    respostas, acoes = _pedir(texto)
    assert not any("secoes" in (m["dados"] or {}) for m in respostas)
    assert [a["acao"] for a in acoes] == ["a1.conversar"] and acoes[0]["payload"]["texto"] == texto


# ---------------------------------------------------------------- revisão: caso principal e cenários, ao vivo
def _sessao_e_pedir(texto: str, **extra):
    c = colaborador_livre(email=False)
    s = entrar(c["login"])
    r = s.post("/chat/mensagem", data={"texto": texto, **extra.pop("data", {})}, **extra)
    assert r.status_code == 200
    msgs = _conversa(c["login"])
    acoes = bd().linhas("""SELECT acao, destino, tarefa -> 'payload' AS payload FROM orquestracao.tarefa_agente
                           WHERE thread_id = (SELECT thread_id FROM orquestracao.conversa WHERE id_conversa = :c) ORDER BY id_tarefa_agente""",
                        c=msgs[0]["id_conversa"])
    ultima_pessoa = max(i for i, m in enumerate(msgs) if m["autor"] == "PESSOA")
    return s, c, msgs[ultima_pessoa + 1:], acoes


def test_principal_epis_e_atestado(no_ar):
    s, _, respostas, acoes = _sessao_e_pedir("Quais EPIs devo pedir e como envio um atestado?")
    assert len(respostas) == 1
    blocos = respostas[0]["dados"]["secoes"]
    assert [(x["titulo"], x["autor"], x["status"]) for x in blocos] == [
        ("Equipamentos de proteção", "A2", "CONCLUIDA"), ("Envio de atestado", "A1", "CONCLUIDA")]
    assert [(a["destino"], a["acao"]) for a in acoes] == [("A2", "a2.responder"), ("A1", "a1.conversar")]
    assert "atestado" not in acoes[0]["payload"]["pergunta"].lower() and "epi" not in acoes[1]["payload"]["texto"].lower()
    html = s.get("/chat").text
    assert html.index("1. Equipamentos de proteção") < html.index("2. Envio de atestado")


def test_bem_estar_e_estresse(no_ar):
    _, _, respostas, acoes = _sessao_e_pedir("Quero lembretes de pausa. Estou muito estressado com o trabalho.")
    blocos = respostas[0]["dados"]["secoes"]
    assert [x["titulo"] for x in blocos] == ["Pausas e ergonomia", "Estresse e apoio"]
    assert [(a["destino"], a["acao"]) for a in acoes] == [("A2", "a2.responder"), ("A3", "a3.acompanhar")]
    assert acoes[1]["payload"]["intencao"] == "estresse_relatado" and all(x["status"] == "CONCLUIDA" for x in blocos)


def test_um_pedido_epi_olhos_e_rosto(no_ar):
    _, _, respostas, acoes = _sessao_e_pedir("Qual EPI protege olhos e rosto?")
    assert not any("secoes" in (m["dados"] or {}) for m in respostas)
    assert [(a["acao"], a["payload"]["pergunta"]) for a in acoes] == [("a2.responder", "Qual EPI protege olhos e rosto?")]


def test_anexo_de_atestado_e_duvida_de_epi(no_ar):
    from datetime import date, timedelta

    from a0 import atestado_teste

    hoje = date.today()
    pdf = atestado_teste.gerar_pdf("Pessoa de Teste", atestado_teste.validar_periodo(str(hoje - timedelta(days=2)), str(hoje), hoje))
    s, c, respostas, acoes = _sessao_e_pedir("Qual EPI devo usar na prensa?", files={"arquivo": ("atestado-teste.pdf", pdf, "application/pdf")})
    r, = [m for m in respostas if m["autor"] == "A0"]
    b1, b2 = r["dados"]["secoes"]
    assert (b1["titulo"], b1["status"], b2["titulo"], b2["status"]) == ("Envio de atestado", "CONFIRMACAO", "Equipamentos de proteção", "CONCLUIDA")
    assert [(a["acao"], "arquivo" in a["payload"]) for a in acoes] == [("a1.processar_documento", True), ("a2.responder", False)]
    assert b1["campos"]["dias"] == 3
    s.post("/chat/mensagem", data={"botao": "confirmar_atestado", "subtarefa": b1["id"]})
    depois = bd().linha("SELECT dados FROM orquestracao.mensagem WHERE id_mensagem = :i", i=r["id_mensagem"])["dados"]["secoes"]
    assert depois[0]["status"] == "CONCLUIDA" and depois[1] == b2
    feitas = bd().linhas("SELECT acao FROM orquestracao.tarefa_agente WHERE thread_id = (SELECT thread_id FROM orquestracao.conversa "
                         "WHERE id_conversa = :c) ORDER BY id_tarefa_agente", c=r["id_conversa"])
    assert [a["acao"] for a in feitas] == ["a1.processar_documento", "a2.responder", "a1.confirmar"]


def test_confirmacao_pendente_do_rh_e_resposta_do_a2(no_ar):
    s, c, respostas, acoes = _sessao_e_pedir("Preciso ver meu holerite e quando é meu exame periódico?")
    r = respostas[0]
    rh, a2 = r["dados"]["secoes"]
    assert (rh["status"], a2["status"], [b["botao"] for b in rh["botoes"]]) == ("CONFIRMACAO", "CONCLUIDA", ["rh_sim", "rh_nao"])
    assert [a["acao"] for a in acoes] == ["a2.responder"]
    s.post("/chat/mensagem", data={"botao": "rh_sim", "subtarefa": rh["id"]})
    s.post("/chat/mensagem", data={"botao": "rh_sim", "subtarefa": rh["id"]})  # repetido: não abre outra
    u = bd().linha("SELECT id_usuario FROM cadastro.usuario WHERE login = :l", l=c["login"])
    assert bd().valor("SELECT count(*) FROM orquestracao.conversa_humana WHERE id_solicitante = :u", u=u["id_usuario"]) == 1
    depois = bd().linha("SELECT dados FROM orquestracao.mensagem WHERE id_mensagem = :i", i=r["id_mensagem"])["dados"]["secoes"]
    assert depois[0]["status"] == "CONCLUIDA" and depois[1] == a2
