"""Os critérios de aceite do acompanhamento, do chat ao banco (laboratório)."""

import json
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sinergia_comum import tempo

from .conftest import SEGREDO

pytestmark = pytest.mark.usefixtures("banco_lab", "emails")
ESTRESSE = "Estou com estresse laboral"
SEM, COM = "não indicaram um padrão associado", "costuma estar associado ao estresse"


def token(p, html):
    caminho = re.search(r'href="(/chat/teste/\d+)"', html).group(1)
    r = p.c.get(caminho, follow_redirects=False)
    assert r.status_code == 303
    return re.fullmatch(r"http://192\.168\.51\.104:8200/\?t=(.+)", r.headers["location"]).group(1)


def concluir(a3, tk, classificacao):
    return a3.post("/formulario/concluir", json={"token": tk, "classificacao": classificacao}, headers=SEGREDO)


def fazer_teste(p, a3, classificacao):
    """Relata estresse, abre o teste e o conclui. Devolve o HTML que apareceu sozinho no chat."""
    html = p.diz(ESTRESSE)
    antes = p._ultimo()
    assert concluir(a3, token(p, html), classificacao).status_code == 200
    return p.novas(antes)


def tabela(sql, nome, p):
    return sql(f"SELECT * FROM apoio.a3_{nome} WHERE id_colaborador = :c", c=p.u["id_colaborador"])


def test_01_relato_oferece_o_teste(pessoa, a3):
    p = pessoa()
    html = p.diz(ESTRESSE)
    assert "Fazer o teste de estresse laboral" in html and "8 perguntas" in html and "localhost" not in html
    tk = token(p, html)
    assert a3.post("/formulario/validar", json={"token": tk}, headers=SEGREDO).status_code == 200
    assert a3.post("/formulario/validar", json={"token": tk}).status_code == 401


def test_02_03_sem_estresse_aparece_sozinho_e_nao_encaminha(pessoa, a3, sql):
    p = pessoa()
    html = fazer_teste(p, a3, "nao_associado_estresse")
    assert SEM in html and "Conversar com alguém" in html
    assert tabela(sql, "consulta", p) == []
    assert SEM in p.c.get("/chat").text


def test_04_com_estresse_encaminha_um_e_notifica_sem_resultado(pessoa, a3, sql):
    p = pessoa()
    assert COM in fazer_teste(p, a3, "associado_estresse")
    c = tabela(sql, "consulta", p)
    assert [x["estado"] for x in c] == ["pendente_agendamento"]
    avisos = sql("""SELECT e.titulo, e.texto, u.login FROM orquestracao.entrega e JOIN cadastro.usuario u ON u.id_usuario = e.destinatario
                    WHERE e.id_saida_origem LIKE 'a3-aviso:%' ORDER BY id_entrega DESC LIMIT 1""")
    assert avisos[0]["login"] == "tst" and "SinergIA" in avisos[0]["texto"]
    assert not re.search(r"teste|estresse|resultado", avisos[0]["titulo"] + avisos[0]["texto"], re.I)


def test_05_mlp_indisponivel(pessoa, a3, sql):
    p = pessoa()
    assert "não consegui processar o resultado" in fazer_teste(p, a3, "indisponivel")
    assert tabela(sql, "consulta", p) == []


def test_05b_a3_fora_do_ar(pessoa, mundo):
    p = pessoa()
    mundo.ponte.ligada = False
    try:
        assert "indisponível" in p.diz(ESTRESSE)
        assert p.c.get("/chat").status_code == 200
    finally:
        mundo.ponte.ligada = True


def test_06_voltar_sem_preencher(pessoa):
    p = pessoa()
    p.diz(ESTRESSE)
    html = p.diz("Já preenchi")
    assert "Ainda não recebi suas respostas" in html and "Fazer o teste" in html


def test_06b_aviso_perdido_o_chat_descobre_sozinho(pessoa, a3, mundo, monkeypatch):
    p = pessoa()
    tk = token(p, p.diz(ESTRESSE))

    async def nada(_):
        return None
    monkeypatch.setattr(mundo.api, "avisar_a0", nada)
    concluir(a3, tk, "nao_associado_estresse")
    assert SEM in p.c.get("/chat").text


def test_07_recusar_o_teste(pessoa, sql):
    p = pessoa()
    p.diz(ESTRESSE)
    html = p.diz("agora não")
    assert "sem problema" in html and "Fazer o teste" not in html


def test_08_psicologo_sem_teste(pessoa, sql):
    p = pessoa()
    assert "confirmados por e-mail" in p.diz("Quero falar com um psicólogo")
    assert len(tabela(sql, "consulta", p)) == 1 and tabela(sql, "oferta_teste", p) == []


def test_09_recusa_cancela_e_mantem_contato(pessoa, sql):
    p = pessoa()
    p.diz("Quero falar com um psicólogo")
    html = p.diz("Não quero a consulta")
    assert "prefere não ter a consulta" in html and "Conversar com alguém" in html
    assert tabela(sql, "consulta", p)[0]["estado"] == "recusado_pelo_colaborador"


def test_10_dois_positivos_um_encaminhamento(pessoa, a3, sql):
    p = pessoa()
    fazer_teste(p, a3, "associado_estresse")
    fazer_teste(p, a3, "associado_estresse")
    assert len(tabela(sql, "consulta", p)) == 1 and len(tabela(sql, "oferta_teste", p)) == 2


def test_11_resultado_nao_fica_gravado_no_a0(pessoa, a3, sql):
    p = pessoa()
    fazer_teste(p, a3, "associado_estresse")
    p.diz("Qual foi o resultado do meu teste?")
    msgs = sql("SELECT conteudo, dados::text AS d, rastro::text AS r FROM orquestracao.mensagem m JOIN orquestracao.conversa v USING (id_conversa) WHERE v.id_usuario = :u", u=p.u["id_usuario"])
    tarefas = sql("SELECT tarefa::text AS t, resultado::text AS r FROM orquestracao.tarefa_agente WHERE acao = 'a3.acompanhar'")
    tudo = json.dumps([msgs, tarefas], ensure_ascii=False)
    assert "associado" not in tudo and COM not in tudo
    assert "[resultado do teste enviado ao colaborador]" in tudo


def test_11b_so_a_propria_pessoa_ve(pessoa, a3, sql):
    p, outra = pessoa(), pessoa()
    html = p.diz(ESTRESSE)
    caminho = re.search(r"/chat/teste/(\d+)", html)
    assert outra.c.get(caminho.group(0), follow_redirects=False).headers["location"] == "/chat"
    concluir(a3, token(p, html), "associado_estresse")
    assert COM not in outra.diz(botao=f"a3:preenchido:{caminho.group(1)}")


@pytest.mark.parametrize("frase", ["O que é estresse laboral?", "Meu colega está estressado", "Quero enviar um atestado", "Quando vence meu treinamento?"])
def test_12_fora_do_a3(pessoa, sql, frase):
    p = pessoa()
    p.diz(frase)
    assert tabela(sql, "evento", p) == []


def test_13_risco_a_vida(pessoa, sql):
    p = pessoa()
    html = p.diz("Estou estressado no trabalho e quero morrer")
    assert "188" in html and "Fazer o teste" not in html and tabela(sql, "evento", p) == []


def test_14_voltei_do_trabalho_e_ambiguo(pessoa, sql):
    p = pessoa()
    assert "depois de um afastamento ou apenas chegou do trabalho" in p.diz("Voltei do trabalho")
    assert tabela(sql, "evento", p) == []


def test_15_retorno_previsto_so_depois_de_confirmar(pessoa, sql):
    p = pessoa()
    html = p.diz("Volto do afastamento na segunda")
    d = tempo.hoje() + timedelta(days=(7 - tempo.hoje().weekday()) or 7)
    assert f"segunda-feira, {d:%d/%m/%Y}" in html and tabela(sql, "retorno", p) == []
    p.diz(botao=re.search(r"a3:retorno:previsto:[\d-]+", html).group(0))
    r = tabela(sql, "retorno", p)
    assert r[0]["data_prevista"] == d and r[0]["data_confirmada"] is None and tabela(sql, "comunicacao", p) == []


def test_16_retorno_confirmado_manda_boas_vindas(pessoa, sql, emails):
    p = pessoa()
    assert "Que bom ter você de volta" in p.diz("Voltei do afastamento hoje")
    assert tabela(sql, "retorno", p)[0]["data_confirmada"] == tempo.hoje()
    assert {c["tipo"]: c["estado"] for c in tabela(sql, "comunicacao", p)} == {"boas_vindas": "enviado", "lembrete_retorno": "agendado"}
    assert [e[1] for e in emails] == ["Bem-vindo de volta: orientações de retorno"]


def test_16b_sem_email_fica_falha_com_motivo(pessoa, sql, emails):
    p = pessoa(email=False)
    p.diz("Voltei do afastamento hoje")
    c = next(c for c in tabela(sql, "comunicacao", p) if c["tipo"] == "boas_vindas")
    assert c["estado"] == "falha_envio" and "painel" in c["motivo_falha"] and emails == []


def test_16c_confirmar_nao_apaga_a_prevista(pessoa, sql):
    p = pessoa()
    html = p.diz(f"Volto do afastamento dia {tempo.hoje():%d/%m/%Y}")
    p.diz(botao=re.search(r"a3:retorno:previsto:[\d-]+", html).group(0))
    p.diz("Voltei do afastamento hoje")
    r = tabela(sql, "retorno", p)
    assert len(r) == 1 and r[0]["data_prevista"] == r[0]["data_confirmada"] == tempo.hoje()


def test_17_retorno_e_estresse_juntos(pessoa, sql):
    p = pessoa()
    html = p.diz("Voltei do afastamento hoje e estou muito estressado com o trabalho")
    assert "de volta" in html and "Fazer o teste" in html


def test_18_recebi_o_email(pessoa, sql):
    p = pessoa()
    assert "Não encontrei" in p.diz("Recebi o e-mail")
    p.diz("Voltei do afastamento hoje")
    assert "registrei que você recebeu" in p.diz("Recebi o e-mail")
    c = next(c for c in tabela(sql, "comunicacao", p) if c["tipo"] == "boas_vindas")
    assert c["estado"] == "confirmado_pelo_colaborador"


def _tarefa(p, sql, intencao, ident, **dados):
    conv = sql("SELECT id_conversa FROM orquestracao.conversa WHERE id_usuario = :u AND ativa", u=p.u["id_usuario"])[0]["id_conversa"]
    from sinergia_contratos import Contexto, nova_tarefa
    return json.loads(nova_tarefa("a3.acompanhar", contexto=Contexto(canal="portal", data_hora=tempo.agora(), id_colaborador=p.u["id_colaborador"], perfil="COLABORADOR"),
                      payload={"id_evento": ident, "intencao": intencao, "id_colaborador": p.u["id_colaborador"], "id_conversa": conv,
                               "ocorrido_em": tempo.iso(tempo.agora()), "dados": dados}).model_dump_json())


@pytest.mark.parametrize("paralelo", [False, True])
def test_19_mesmo_evento_duas_vezes(pessoa, a3, sql, paralelo):
    p = pessoa()
    p.c.get("/chat")
    t = _tarefa(p, sql, "pedido_psicologo", str(uuid.uuid4()))
    h = {"Authorization": "Bearer token-a3"}

    def mandar(_):
        return a3.post("/tarefas", json=t, headers=h).json()["payload"]["status"]
    st = list(ThreadPoolExecutor(4).map(mandar, range(4))) if paralelo else [mandar(0), mandar(1)]
    assert st.count("registrado") == 1 and set(st) == {"registrado", "ja_registrado"}
    assert len(tabela(sql, "consulta", p)) == 1 and len(tabela(sql, "evento", p)) == 1


def test_19b_colaborador_diferente_da_sessao(pessoa, a3, sql):
    p = pessoa()
    p.c.get("/chat")
    t = _tarefa(p, sql, "pedido_psicologo", str(uuid.uuid4()))
    t["payload"]["id_colaborador"] += 1
    assert a3.post("/tarefas", json=t, headers={"Authorization": "Bearer token-a3"}).json()["payload"]["status"] == "erro_validacao"


# ------------------------------------------------------------------ além dos 20
def test_token_uso_unico_e_substituicao(pessoa, a3):
    p = pessoa()
    html = p.diz(ESTRESSE)
    velho, novo = token(p, html), token(p, html)
    assert concluir(a3, velho, "indisponivel").status_code == 410
    assert concluir(a3, novo + "x", "indisponivel").status_code == 410
    assert concluir(a3, novo, "indisponivel").status_code == 200
    assert concluir(a3, novo, "indisponivel").status_code == 410


def test_token_vencido(pessoa, a3, monkeypatch):
    from agente_a3 import config
    p = pessoa()
    html = p.diz(ESTRESSE)
    monkeypatch.setattr(config, "LINK_MINUTOS", -1)
    assert a3.post("/formulario/validar", json={"token": token(p, html)}, headers=SEGREDO).status_code == 410


def test_contato_so_depois_de_confirmar(pessoa, sql):
    p = pessoa()
    html = p.diz("Quero conversar com alguém sobre a sobrecarga")
    assert "Sim, abrir pedido" in html and tabela(sql, "contato", p) == []
    p.diz(botao="a3:contato_sim:sobrecarga")
    assert [(c["destino"], c["estado"]) for c in tabela(sql, "contato", p)] == [("RH", "aberta")]


def test_painel_por_perfil(pessoa, interno, sql, emails):
    p = pessoa()
    p.diz("Quero falar com um psicólogo")
    p.diz(botao="a3:contato_sim:sobrecarga")
    rh, tst = interno("rh"), interno("tst")
    nome = sql("SELECT nome FROM cadastro.colaborador WHERE id_colaborador = :c", c=p.u["id_colaborador"])[0]["nome"]
    tela_rh, tela_tst = rh.c.get("/acompanhamento").text, tst.c.get("/acompanhamento").text
    assert nome in tela_rh and "Consultas" not in tela_rh and nome in tela_tst and "Consultas" in tela_tst
    assert p.c.get("/acompanhamento", follow_redirects=False).status_code == 403
    idc = tabela(sql, "consulta", p)[0]["id_consulta"]
    assert rh.post(f"/acompanhamento/consultas/{idc}", estado="cancelado").status_code == 403
    quando = (tempo.agora() + timedelta(days=3)).strftime("%Y-%m-%dT10:00")
    assert tst.post(f"/acompanhamento/consultas/{idc}", estado="agendado", data_hora=quando).status_code == 303
    assert tabela(sql, "consulta", p)[0]["estado"] == "agendado"
    assert any("10:00" in e[2] for e in emails)


def test_retencao_apaga_a_classificacao(pessoa, a3, sql):
    from agente_a3 import teste
    p = pessoa()
    fazer_teste(p, a3, "associado_estresse")
    sql("UPDATE apoio.a3_oferta_teste SET concluida_em = now() - interval '31 days' WHERE id_colaborador = :c", c=p.u["id_colaborador"])
    teste.apagar_antigos()
    assert tabela(sql, "oferta_teste", p)[0]["classificacao"] is None
    assert "não está mais guardado" in p.c.get("/chat").text


def test_metricas_sem_pessoas(a3):
    from prometheus_client import generate_latest
    t = generate_latest().decode()
    for m in ("a3_testes_oferecidos_total", "a3_testes_concluidos_total", "a3_consultas_pendentes_agendamento", "a3_emails_falha_total", "a3_solicitacoes_pendentes"):
        assert re.search(rf"^{m} \d", t, re.M), m


def test_acoes_antigas_continuam(a3):
    from pathlib import Path
    t = json.loads((Path(__file__).parents[1] / "tarefas_exemplo/a3.consultar_alertas.json").read_text())
    r = a3.post("/tarefas", json=t, headers={"Authorization": "Bearer token-a3"})
    assert r.status_code == 200 and r.json()["status"] != "ERRO"


def test_trafego_esconde_o_conteudo(pessoa, interno, sql):
    p = pessoa()
    p.diz("Quero falar com um psicólogo")
    i = sql("SELECT max(id_tarefa_agente) AS i FROM orquestracao.tarefa_agente WHERE acao = 'a3.acompanhar'")[0]["i"]
    html = interno("rh").c.get(f"/admin/trafego/{i}").text
    assert "conteúdo reservado" in html and "pedido_psicologo" not in html
