"""Gerar atestado de teste: regras de data no servidor, o PDF (carimbo e rótulos) e as rotas do portal.

Os testes de rota usam o A0 em memória sobre o banco do núcleo (`make up`); não gravam nada (a geração não abre caso).
"""

import re
from datetime import date

import pytest
from a0 import atestado_teste as at

HOJE = date(2026, 12, 11)


# ---------------------------------------------------------------- regras (sem banco)
@pytest.mark.parametrize("inicio, fim, dias", [("2026-12-09", "2026-12-11", 3), ("2026-12-11", "2026-12-11", 1), ("2026-01-01", "2026-12-31", 365)])
def test_periodo_valido_e_duracao(inicio, fim, dias):
    assert at.validar_periodo(inicio, fim, HOJE).dias == dias


@pytest.mark.parametrize("inicio, fim, trecho", [
    ("", "2026-12-11", "Informe a data"), ("2026-13-01", "2026-12-11", "Informe a data"), ("11/12/2026", "2026-12-12", "Informe a data"),
    ("2026-12-11", "2026-12-10", "anterior à de início"), ("2026-01-01", "2027-01-01", "no máximo 365"),
    ("2024-12-11", "2024-12-12", "muito longe de hoje")])
def test_periodo_invalido(inicio, fim, trecho):
    with pytest.raises(at.DatasInvalidas, match=trecho):
        at.validar_periodo(inicio, fim, HOJE)


def test_texto_com_rotulos_do_extrator_e_sem_doenca():
    t = at.linhas_do_documento("Isadora da Mata Castro", at.validar_periodo("2026-12-09", "2026-12-11", HOJE), at.MOTIVOS[0])
    corpo = " ".join(t["corpo"])
    assert "paciente Isadora da Mata Castro," in t["corpo"][1]  # nome na mesma linha de "paciente"
    assert "3 (três) dias" in corpo and "09/12/2026 a 11/12/2026" in corpo and t["local_data"] == "São Paulo - SP, 09 de dezembro de 2026."
    assert not re.search(r"\bCID\b|\bCRM\b|\bCRO\b", corpo + str(t["campos"]))


def test_pdf_tem_carimbo_emissor_e_assinatura_ficticios():
    pdf = at.gerar_pdf("Isadora da Mata Castro", at.validar_periodo("2026-12-09", "2026-12-11", HOJE), at.MOTIVOS[1])
    assert pdf.startswith(b"%PDF-1.4") and pdf.rstrip().endswith(b"%%EOF")
    assert pdf.count(at.CARIMBO.encode("cp1252")) == 3  # topo, rodapé e margem
    for texto in (at.EMISSOR, at.ASSINATURA, "paciente Isadora da Mata Castro,", at.MOTIVOS[1]):
        assert at._literal(texto)[1:-1] in pdf  # como fica dentro do PDF (parênteses escapados)
    assert b"/Image" not in pdf and b"/Count 1" in pdf


def test_habilitado_so_em_desenvolvimento_e_homologacao(monkeypatch):
    for ambiente, esperado in (("desenvolvimento", True), ("homologacao", True), ("producao", False)):
        monkeypatch.setenv("AMBIENTE", ambiente)
        assert at.habilitado() is esperado


# ---------------------------------------------------------------- rotas do portal (A0 em memória, banco do núcleo)
@pytest.fixture(scope="module")
def app():
    from a0 import bd

    try:
        bd.valor("SELECT 1")
    except Exception:  # noqa: BLE001
        pytest.skip("banco fora do ar: rode `make up`")
    from a0 import principal

    return principal.app


@pytest.fixture
def sessao(app, monkeypatch):
    from a0 import bd
    from fastapi.testclient import TestClient

    monkeypatch.setenv("AMBIENTE", "desenvolvimento")
    u, outro = bd.linhas("""SELECT u.*, c.nome FROM cadastro.usuario u JOIN cadastro.colaborador c USING (id_colaborador)
        WHERE c.situacao = 'ATIVO' AND u.ativo AND u.perfil = 'COLABORADOR' AND NOT u.trocar_senha AND u.aceitou_privacidade_em IS NOT NULL
        ORDER BY u.id_usuario LIMIT 2""")
    c = TestClient(app, base_url="http://192.168.51.104:8000")
    c.get("/entrar")
    r = c.post("/entrar", data={"login": u["login"], "senha": "1234", "csrf": c.cookies.get("sinergia_csrf"), "proximo": "/"}, follow_redirects=False)
    assert r.status_code == 303
    c.csrf = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/atestados").text).group(1)
    c.u, c.outro = u, outro
    return c


def _pdf(c, **dados):
    return c.post("/atestado-teste/pdf", data={"csrf": c.csrf, **dados}, follow_redirects=False)


def test_botao_aparece_perto_do_envio(sessao):
    for pagina in ("/atestados", "/ausencia"):
        assert 'href="/atestado-teste"' in sessao.get(pagina).text and "Gerar atestado de teste" in sessao.get(pagina).text


def test_formulario_usa_os_dados_da_sessao(sessao):
    html = sessao.get("/atestado-teste").text
    nome = re.search(r'id="at-nome"[^>]*value="([^"]+)"[^>]*readonly', html)
    assert nome and nome.group(1) == sessao.u["nome"]
    editaveis = re.findall(r'<input(?![^>]*readonly)(?![^>]*type="hidden")[^>]*name="([^"]+)"', html)
    assert sorted(editaveis) == ["fim", "inicio"]


def test_baixa_pdf_com_nome_da_sessao(sessao):
    r = _pdf(sessao, inicio="2026-12-09", fim="2026-12-11")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == 'attachment; filename="atestado-teste.pdf"'
    assert sessao.u["nome"].encode("cp1252") in r.content and at.CARIMBO.encode("cp1252") in r.content


def test_nao_gera_em_nome_de_outro_colaborador(sessao):
    """Campos forjados (nome, id, login) são ignorados: o nome vem sempre da sessão."""
    r = _pdf(sessao, inicio="2026-12-09", fim="2026-12-11", nome=sessao.outro["nome"], id_colaborador=str(sessao.outro["id_colaborador"]),
             id_usuario=str(sessao.outro["id_usuario"]), login=sessao.outro["login"])
    assert r.status_code == 200
    assert sessao.u["nome"].encode("cp1252") in r.content and sessao.outro["nome"].encode("cp1252") not in r.content


@pytest.mark.parametrize("inicio, fim, trecho", [("2026-12-11", "2026-12-01", "anterior à de início"), ("", "", "Informe a data"),
                                                 ("2020-01-01", "2020-01-02", "muito longe de hoje")])
def test_datas_invalidas_rejeitadas_no_servidor(sessao, inicio, fim, trecho):
    r = _pdf(sessao, inicio=inicio, fim=fim)
    assert r.status_code == 400 and "text/html" in r.headers["content-type"] and trecho in r.text


def test_gerar_nao_abre_caso_nem_chama_agente(sessao):
    from a0 import bd

    antes = bd.linha("SELECT (SELECT count(*) FROM orquestracao.caso) c, (SELECT count(*) FROM orquestracao.tarefa_agente) t")
    assert _pdf(sessao, inicio="2026-12-09", fim="2026-12-10").status_code == 200
    assert bd.linha("SELECT (SELECT count(*) FROM orquestracao.caso) c, (SELECT count(*) FROM orquestracao.tarefa_agente) t") == antes


def test_exige_csrf_e_perfil(sessao, app):
    from fastapi.testclient import TestClient

    assert sessao.post("/atestado-teste/pdf", data={"inicio": "2026-12-09", "fim": "2026-12-10"}).status_code == 403
    anonimo = TestClient(app, base_url="http://192.168.51.104:8000")
    assert anonimo.get("/atestado-teste", follow_redirects=False).status_code in (303, 401)


def test_fora_de_dev_e_homologacao_nao_existe(sessao, monkeypatch):
    monkeypatch.setenv("AMBIENTE", "producao")
    assert sessao.get("/atestado-teste").status_code == 404
    assert _pdf(sessao, inicio="2026-12-09", fim="2026-12-10").status_code == 404
    assert "/atestado-teste" not in sessao.get("/atestados").text
