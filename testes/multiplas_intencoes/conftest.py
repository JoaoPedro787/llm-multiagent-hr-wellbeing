"""Várias intenções na mesma mensagem, pela entrada normal do chat (POST /chat/mensagem).

O A0 roda em memória (grafo com MemorySaver) sobre o banco do núcleo (precisa de `make up`); os agentes são
falsos, no transporte do cliente, para controlar resposta, queda e 202. Cada teste usa um colaborador sem conversa.
Grava conversas, mensagens e casos de teste no banco, como os testes de ponta a ponta.
"""

import json
import os
import re
import tempfile

import httpx
import pytest

os.environ.update(A0_FUNDO_SINCRONO="1", AGENDADOR_ATIVO="0", PROTECAO_DADOS="0", PASTA_ARQUIVOS=tempfile.mkdtemp())
EXTRAIDO = {"tipo": "ATESTADO_MEDICO", "inicio": "2026-12-09", "fim": "2026-12-11", "dias": 3, "data_emissao": "2026-12-09",
            "nome_no_documento": "Pessoa de Teste", "profissional": {"conselho": None, "numero": None, "uf": None}}


@pytest.fixture(scope="session")
def banco():
    from a0 import bd

    try:
        bd.valor("SELECT 1")
    except Exception:  # noqa: BLE001
        pytest.skip("banco fora do ar: rode `make up`")
    return bd


class Agentes(httpx.BaseTransport):
    """A1/A2/A3 falsos: `modo[destino]` = ok | fora | assincrono. Guarda cada TAREFA recebida."""

    def __init__(self):
        self.modo: dict[str, str] = {}
        self.tarefas: list[dict] = []

    def handle_request(self, req):
        tarefa = json.loads(req.read())
        self.tarefas.append(tarefa)
        modo = self.modo.get(tarefa["destino"], "ok")
        if modo == "fora":
            raise httpx.ConnectError("fora do ar")
        if modo == "assincrono":
            return httpx.Response(202, json={"aceita": True})
        return httpx.Response(200, json=resultado(tarefa))


def resultado(tarefa: dict, texto: str | None = None) -> dict:
    from sinergia_contratos import Tarefa
    from sinergia_contratos.envelope import resultado_para

    t = Tarefa.model_validate(tarefa)
    p = tarefa["payload"]
    para = {"perfil": "COLABORADOR", "id_colaborador": tarefa["contexto"]["id_colaborador"]}
    extra: dict = {}
    if tarefa["acao"] == "a2.responder":
        saida = {"para": para, "titulo": p["assunto"], "texto": texto or f"[A2] {p['pergunta']}", "fontes": ["Política interna"]}
    elif tarefa["acao"] == "a1.processar_documento":
        saida = {"para": para, "titulo": "Atestado", "texto": texto or "[A1] Li seu atestado de 09/12 a 11/12. Os dados estão corretos?"}
        extra = {"estado_proposto": "RECEBIDO", "payload": {"atestado_extraido": EXTRAIDO}}
    elif tarefa["acao"] == "a1.confirmar":
        saida = {"para": para, "titulo": "Atestado", "texto": texto or "[A1] Atestado enviado para revisão do RH."}
        extra = {"estado_proposto": "EM_VALIDACAO_RH", "status": "PRECISA_HUMANO",
                 "payload": {"atestado": p["atestado_confirmado"], "situacao_validacao": "EM_VALIDACAO_RH"}}
    elif tarefa["acao"] == "a3.acompanhar":
        acao = {"tipo": "mensagem", "texto": f"[A3] {p['intencao']}",
                "opcoes": [{"botao": "a3:contato", "rotulo": "Conversar com alguém"}]}
        if p["intencao"] == "estresse_relatado":
            acao.update(tipo="abrir_formulario", id_oferta=1, url="/chat/teste/1", rotulo="Fazer o teste de estresse laboral")
        return json.loads(resultado_para(t, payload={"acoes": [acao]}).model_dump_json())
    else:
        saida = {"para": para, "titulo": "Atestado", "texto": texto or f"[A1] {p.get('texto')}"}
    status = extra.pop("status", "OK")
    return json.loads(resultado_para(t, status=status, saidas=[saida], **extra).model_dump_json())


@pytest.fixture(scope="session")
def mundo(banco):
    from a0 import principal
    from a0.agentes import cliente
    from a0.grafo import conversa
    from langgraph.checkpoint.memory import MemorySaver

    agentes = Agentes()
    antes = cliente.transporte
    cliente.transporte = agentes
    conversa._grafo = conversa.construir(MemorySaver())
    yield type("Mundo", (), {"app": principal.app, "agentes": agentes})()
    cliente.transporte = antes


class Pessoa:
    def __init__(self, app, u):
        from fastapi.testclient import TestClient

        self.u = u
        self.c = TestClient(app, base_url="http://192.168.51.104:8000")
        self.c.get("/entrar")
        r = self.c.post("/entrar", data={"login": u["login"], "senha": "1234", "csrf": self.c.cookies.get("sinergia_csrf"), "proximo": "/"},
                        follow_redirects=False)
        assert r.status_code == 303, r.text[:300]
        self.csrf = re.search(r'name="csrf-token" content="([^"]+)"', self.c.get("/chat").text).group(1)

    def diz(self, texto: str = "", botao: str = "", arquivo: tuple | None = None, **campos) -> list[dict]:
        """Manda pela entrada normal do chat (texto, botão, anexo, campos do formulário) e devolve as mensagens novas."""
        antes = self.ultima()
        r = self.c.post("/chat/mensagem", data={"texto": texto, "botao": botao, **campos}, files={"arquivo": arquivo} if arquivo else None,
                        headers={"X-CSRF-Token": self.csrf}, follow_redirects=False)
        assert r.status_code == 200, r.text[:300]
        return self.mensagens(antes)

    def ultima(self) -> int:
        from a0 import bd

        return bd.valor("""SELECT COALESCE(max(id_mensagem), 0) FROM orquestracao.mensagem m JOIN orquestracao.conversa v USING (id_conversa)
                           WHERE v.id_usuario = :u""", u=self.u["id_usuario"])

    def mensagens(self, depois: int = 0) -> list[dict]:
        from a0 import bd

        return bd.linhas("""SELECT m.* FROM orquestracao.mensagem m JOIN orquestracao.conversa v USING (id_conversa)
                            WHERE v.id_usuario = :u AND m.id_mensagem > :d ORDER BY m.id_mensagem""", u=self.u["id_usuario"], d=depois)

    def html(self) -> str:
        return self.c.get("/chat").text


_usados: list[int] = []


@pytest.fixture
def pessoa(mundo, banco, monkeypatch):
    """Colaborador ativo, pronto para entrar, sem conversa e sem caso; LLM em modo falso e agentes respondendo."""
    monkeypatch.setenv("SINERGIA_LLM_FALSO", "1")
    mundo.agentes.modo.clear()
    mundo.agentes.tarefas.clear()

    def criar():
        u = banco.linha("""SELECT u.* FROM cadastro.usuario u JOIN cadastro.colaborador c USING (id_colaborador)
            WHERE c.situacao = 'ATIVO' AND u.ativo AND u.perfil = 'COLABORADOR' AND NOT u.trocar_senha
              AND u.aceitou_privacidade_em IS NOT NULL AND NOT u.id_usuario = ANY(:i)
              AND NOT EXISTS (SELECT 1 FROM orquestracao.conversa v WHERE v.id_usuario = u.id_usuario)
              AND NOT EXISTS (SELECT 1 FROM orquestracao.caso k WHERE k.id_colaborador = c.id_colaborador)
            ORDER BY u.id_usuario DESC LIMIT 1""", i=_usados)
        if not u:
            pytest.skip("sem colaborador livre no banco (rode `make reset && make up`)")
        _usados.append(u["id_usuario"])
        return Pessoa(mundo.app, u)

    return criar
