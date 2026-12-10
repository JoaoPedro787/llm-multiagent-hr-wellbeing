"""Modo com token (aberto pelo chat): não mostra resultado e manda ao A3 só a classificação."""
import pytest

from app import chat
from app.avaliacao import avaliar
from app.main import create_app
from app.questionario import OBRIGATORIAS

RESPOSTAS = {k: 3 for k in OBRIGATORIAS}


@pytest.fixture()
def a3(monkeypatch):
    chamadas = []
    monkeypatch.setattr(chat, "_a3", lambda caminho, corpo: chamadas.append((caminho, corpo)))
    return chamadas


@pytest.fixture()
def cliente():
    return create_app().test_client()


def test_envio_manda_so_a_classificacao(cliente, a3):
    r = cliente.post("/api/enviar", json={"token": "tk", "respostas": RESPOSTAS, "modo": "simplificada"})
    assert r.get_json() == {"ok": True}
    caminho, corpo = a3[-1]
    esperada = chat.CLASSIFICACAO[avaliar(RESPOSTAS)[0]["classificacao"]["classe"]]
    assert caminho == "/formulario/concluir" and corpo == {"token": "tk", "classificacao": esperada}


def test_mlp_fora_do_ar_nunca_inventa(cliente, a3, monkeypatch):
    def falha(*a, **k):
        raise RuntimeError("pesos")
    monkeypatch.setattr(chat, "avaliar", falha)
    assert cliente.post("/api/enviar", json={"token": "tk", "respostas": RESPOSTAS}).status_code == 200
    assert a3[-1][1]["classificacao"] == "indisponivel"


def test_respostas_incompletas_nao_gastam_o_link(cliente, a3):
    assert cliente.post("/api/enviar", json={"token": "tk", "respostas": {"JS23": 3}}).status_code == 400
    assert [c for c, _ in a3] == ["/formulario/validar"]


def test_link_vencido(cliente, monkeypatch):
    def falha(*a):
        raise chat.LinkInvalido
    monkeypatch.setattr(chat, "_a3", falha)
    assert cliente.get("/?t=x").status_code == 410
    assert cliente.post("/api/enviar", json={"token": "x", "respostas": RESPOSTAS}).status_code == 410


def test_tela_do_chat_sem_resultado_e_volta_pelo_mesmo_endereco(cliente, a3):
    pagina = cliente.get("/?t=tk").get_data(as_text=True)
    assert 'data-token="tk"' in pagina and "Enviar respostas" in pagina and 'id="resultado"' not in pagina
    fim = cliente.get("/concluido", headers={"Host": "192.168.51.104:8200"}).get_data(as_text=True)
    assert "Pronto, suas respostas foram enviadas" in fim and 'href="http://192.168.51.104:8000/chat"' in fim


def test_modo_independente_continua(cliente):
    pagina = cliente.get("/").get_data(as_text=True)
    assert "Avaliar estresse" in pagina and 'id="resultado"' in pagina and "data-token" not in pagina
