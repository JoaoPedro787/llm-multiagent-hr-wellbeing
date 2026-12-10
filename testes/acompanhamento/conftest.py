"""Laboratório do acompanhamento: A0 e A3 de verdade, em memória, num PostgreSQL SEPARADO.

Os testes gravam dados, então só rodam com SINERGIA_LAB=1 e um banco que não seja o da porta 5432
(ver docs/A3-ACOMPANHAMENTO.md). O LLM fica em modo falso, e o e-mail é capturado.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
LAB = os.environ.get("SINERGIA_LAB") == "1" and os.environ.get("DB_PORTA", "5432") != "5432"


def pytest_collection_modifyitems(items):
    if not LAB:
        for i in items:
            if "acompanhamento" in str(i.path) and "banco_lab" in getattr(i, "fixturenames", ()):
                i.add_marker(pytest.mark.skip(reason="laboratório do A3: use SINERGIA_LAB=1 e DB_PORTA de um banco separado"))


if LAB:
    sys.path.insert(0, str(RAIZ / "agentes_sim/agente_sim/modelos/A3-sinergia/src"))
    os.environ.update(SEM_CADASTRO="1", PASTA_DADOS=tempfile.mkdtemp(), A3_SEGREDO_FORMULARIO="segredo-de-teste",
                      SINERGIA_LLM_FALSO="1", A0_FUNDO_SINCRONO="1", AGENDADOR_ATIVO="0", GROQ_API_KEY="")

SEGREDO = {"X-A3-Segredo": "segredo-de-teste"}


@pytest.fixture(scope="session")
def banco_lab():
    from sinergia_comum.bd import criar_engine

    return criar_engine()


@pytest.fixture(scope="session")
def a3(banco_lab):
    from agente_a3 import api
    from fastapi.testclient import TestClient

    with TestClient(api.app) as c:
        api.armazem.set("token", "token-a3")
        yield c


@pytest.fixture(scope="session")
def mundo(a3, banco_lab):
    """A0 em memória, ligado ao A3 em memória."""
    import httpx
    from a0 import principal
    from a0.agentes import cliente
    from a0.grafo import conversa
    from agente_a3 import api
    from fastapi.testclient import TestClient
    from langgraph.checkpoint.memory import MemorySaver
    from sinergia_comum.cifra import cifrar
    from sqlalchemy import text

    with banco_lab.begin() as con:
        con.execute(text("""UPDATE configuracao.agente SET situacao = 'APROVADO', esquema = 'http', host = 'agente-a3', porta = 8103,
                            token_cifrado = :t WHERE agente = 'A3'"""), {"t": cifrar("token-a3")})

    class Ponte(httpx.BaseTransport):
        ligada = True

        def handle_request(self, req):
            if req.url.host != "agente-a3" or not self.ligada:
                raise httpx.ConnectError("fora do ar")
            r = a3.request(req.method, req.url.raw_path.decode(), content=req.read(), headers=dict(req.headers))
            return httpx.Response(r.status_code, content=r.content, headers={"content-type": "application/json"})

    class Volta(httpx.AsyncBaseTransport):
        async def handle_async_request(self, req):
            from starlette.concurrency import run_in_threadpool

            r = await run_in_threadpool(lambda: TestClient(principal.app).request(
                req.method, req.url.path, content=req.content, headers=dict(req.headers)))
            return httpx.Response(r.status_code, content=r.content)

    ponte = Ponte()
    cliente.transporte, api.transporte = ponte, Volta()
    conversa._grafo = conversa.construir(MemorySaver())
    mundo = type("Mundo", (), {})()
    mundo.ponte, mundo.app, mundo.api = ponte, principal.app, api
    return mundo


@pytest.fixture
def emails(monkeypatch):
    from a0.entrega import email

    caixa = []
    monkeypatch.setattr(email, "enviar", lambda para, assunto, texto, html=None: caixa.append((para, assunto, texto)) or "<id>")
    return caixa


@pytest.fixture
def sql(banco_lab):
    from sqlalchemy import text

    def rodar(comando, **p):
        with banco_lab.begin() as con:
            r = con.execute(text(comando), p)
            return [dict(x._mapping) for x in r] if r.returns_rows else r.rowcount

    return rodar


class Pessoa:
    """Uma sessão de navegador no A0."""

    def __init__(self, app, login):
        from fastapi.testclient import TestClient

        self.c = TestClient(app, base_url="http://192.168.51.104:8000")
        self.c.get("/entrar")
        r = self.c.post("/entrar", data={"login": login, "senha": "1234", "csrf": self.c.cookies.get("sinergia_csrf"), "proximo": "/"},
                        follow_redirects=False)
        assert r.status_code == 303, r.text[:300]
        self.csrf = re.search(r'name="csrf-token" content="([^"]+)"', self.c.get("/").text).group(1)

    def post(self, url, **dados):
        return self.c.post(url, data=dados, headers={"X-CSRF-Token": self.csrf}, follow_redirects=False)

    def diz(self, texto="", botao=""):
        """Manda a mensagem e devolve só o HTML do que apareceu de novo."""
        antes = self._ultimo()
        r = self.post("/chat/mensagem", texto=texto, botao=botao)
        assert r.status_code == 200, r.text[:300]
        return self.novas(antes)

    def _ultimo(self):
        from a0 import bd

        return bd.valor("""SELECT COALESCE(max(id_mensagem), 0) FROM orquestracao.mensagem m JOIN orquestracao.conversa v USING (id_conversa)
                           WHERE v.id_usuario = :u""", u=self.u["id_usuario"])

    def novas(self, antes):
        return self.c.get(f"/chat/novas?depois={antes}").text


_usados: list[int] = []


@pytest.fixture
def pessoa(mundo, sql):
    """Colaborador novo a cada teste, com e-mail confirmado."""
    def criar(email=True):
        u = sql("""SELECT u.* FROM cadastro.usuario u JOIN cadastro.colaborador c USING (id_colaborador) WHERE c.situacao = 'ATIVO'
                   AND u.ativo AND u.perfil = 'COLABORADOR' AND NOT c.id_colaborador = ANY(:i)
                   AND NOT EXISTS (SELECT 1 FROM orquestracao.conversa v WHERE v.id_usuario = u.id_usuario)
                   ORDER BY u.id_usuario DESC LIMIT 1""", i=_usados)[0]
        _usados.append(u["id_colaborador"])
        sql("UPDATE cadastro.usuario SET trocar_senha = false, aceitou_privacidade_em = now() WHERE id_usuario = :u", u=u["id_usuario"])
        sql("""UPDATE cadastro.colaborador SET email = 'pessoa@horizonte.example', preferencia_aviso = :p,
               email_confirmado_em = now() WHERE id_colaborador = :c""", p="PAINEL_EMAIL" if email else "PAINEL", c=u["id_colaborador"])
        p = Pessoa(mundo.app, u["login"])
        p.u = u
        return p

    return criar


@pytest.fixture
def interno(mundo):
    return lambda login: Pessoa(mundo.app, login)
