"""Link autenticado do teste e o resultado da oferta.

Token: assinado (HMAC), curto, de uso único e preso ao colaborador, à conversa e à oferta. O banco guarda só o
sha256 do último token; gerar outro invalida o anterior. Quem chama: api.py. Tabelas: apoio.a3_oferta_teste.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime

from sinergia_comum import tempo

from . import banco, config, regras
from .config import mensagem

MODELO = {"associado_estresse": "resultado_com_estresse", "nao_associado_estresse": "resultado_sem_estresse",
          "indisponivel": "resultado_indisponivel", None: "resultado_expirado"}
BOTOES = {
    "resultado_sem_estresse": [("Conversar com alguém", "a3:contato"), ("Voltar ao início", "menu")],
    "resultado_com_estresse": [("Quero falar com alguém agora", "a3:contato"), ("Prefiro não ter a consulta", "a3:recusa")],
    "resultado_indisponivel": [("Quero falar com alguém", "a3:contato"), ("Tentar de novo", "a3:teste")],
    "resultado_expirado": [("Fazer um novo teste", "a3:teste")],
}


class LinkInvalido(Exception):
    pass


def _sha(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()


def _assinatura(corpo: str) -> str:
    chave = hashlib.sha256(b"a3-token:" + config.SEGREDO_FORMULARIO.encode()).digest()
    return base64.urlsafe_b64encode(hmac.new(chave, corpo.encode(), hashlib.sha256).digest()).decode().rstrip("=")


def gerar_link(id_oferta: int, id_colaborador: int) -> str:
    """Token novo para a oferta pendente desta pessoa (o anterior deixa de valer)."""
    if not config.SEGREDO_FORMULARIO:
        raise LinkInvalido("A3_SEGREDO_FORMULARIO não configurado")
    with banco.do_colaborador(id_colaborador) as con:
        o = banco.linha(con, "SELECT * FROM apoio.a3_oferta_teste WHERE id_oferta = :o AND id_colaborador = :c", o=id_oferta, c=id_colaborador)
        if not o or o["estado"] != "pendente":
            raise LinkInvalido("esta oferta não está mais pendente")
        expira = int(time.time()) + config.LINK_MINUTOS * 60
        corpo = base64.urlsafe_b64encode(json.dumps({"o": id_oferta, "c": id_colaborador, "v": o["id_conversa"], "e": expira,
                                                     "n": secrets.token_urlsafe(9)}).encode()).decode().rstrip("=")
        token = f"{corpo}.{_assinatura(corpo)}"
        banco.executar(con, "UPDATE apoio.a3_oferta_teste SET token_hash = :h, token_expira_em = :e WHERE id_oferta = :o",
                       h=_sha(token), e=datetime.fromtimestamp(expira, tempo.FUSO), o=id_oferta)
    return token


def _ler(token: str) -> dict:
    corpo, _, assinatura = token.partition(".")
    if not config.SEGREDO_FORMULARIO or not hmac.compare_digest(assinatura.encode(), _assinatura(corpo).encode()):
        raise LinkInvalido("link inválido")
    d = json.loads(base64.urlsafe_b64decode(corpo + "=" * (-len(corpo) % 4)))
    if d["e"] < time.time():
        raise LinkInvalido("link vencido")
    return d


def _conferir(con, d: dict, token: str) -> dict:
    o = banco.linha(con, """SELECT o.* FROM apoio.a3_oferta_teste o JOIN cadastro.colaborador c USING (id_colaborador)
                            WHERE o.id_oferta = :o AND o.id_colaborador = :c AND o.id_conversa = :v AND o.estado = 'pendente'
                              AND o.token_hash = :h AND c.situacao = 'ATIVO' FOR UPDATE OF o""",
                    o=d["o"], c=d["c"], v=d["v"], h=_sha(token))
    if not o:
        raise LinkInvalido("link já usado ou substituído")
    return o


def validar(token: str) -> None:
    """Ao abrir o formulário: confere sem gastar o token."""
    d = _ler(token)
    with banco.transacao() as con:
        _conferir(con, d, token)


def concluir(token: str, classificacao: str) -> dict:
    """Ao enviar: gasta o token e guarda só a classificação."""
    d = _ler(token)
    with banco.do_colaborador(d["c"]) as con:
        o = _conferir(con, d, token)
        banco.executar(con, """UPDATE apoio.a3_oferta_teste SET estado = 'concluida', classificacao = :k, concluida_em = now(),
                               token_hash = NULL, token_expira_em = NULL WHERE id_oferta = :o""", k=classificacao, o=o["id_oferta"])
        banco.transicao(con, "oferta", o["id_oferta"], "pendente", "concluida", "formulario")
    return {"id_oferta": o["id_oferta"], "id_colaborador": o["id_colaborador"], "id_conversa": o["id_conversa"]}


def concluidas(id_colaborador: int) -> list[dict]:
    """Concluídas desta pessoa; o A0 só mostra as que ainda não apareceram (índice único na conversa)."""
    with banco.transacao() as con:
        return banco.linhas(con, """SELECT id_oferta, id_conversa FROM apoio.a3_oferta_teste WHERE id_colaborador = :c
                                    AND estado = 'concluida' ORDER BY id_oferta DESC LIMIT 5""", c=id_colaborador)


def resultado(id_oferta: int, id_colaborador: int, *, enviar: bool) -> dict:
    """Mensagem aprovada do resultado. `enviar`: o A0 vai mostrar agora; na primeira vez, registra o encaminhamento."""
    with banco.do_colaborador(id_colaborador) as con:
        o = banco.linha(con, "SELECT * FROM apoio.a3_oferta_teste WHERE id_oferta = :o AND id_colaborador = :c", o=id_oferta, c=id_colaborador)
        if not o or o["estado"] != "concluida":
            raise LinkInvalido("oferta sem resultado")
        if enviar and o["resultado_enviado_em"] is None:
            banco.executar(con, "UPDATE apoio.a3_oferta_teste SET resultado_enviado_em = now() WHERE id_oferta = :o", o=id_oferta)
            if o["classificacao"] == "associado_estresse":
                regras.encaminhar(con, id_colaborador)
    modelo = MODELO[o["classificacao"]]
    return {"id_conversa": o["id_conversa"], "texto": mensagem(modelo),
            "botoes": [{"rotulo": r, "botao": b} for r, b in BOTOES[modelo]]}


def apagar_antigos() -> int:
    """Retenção: apaga a classificação depois do prazo configurado."""
    with banco.transacao() as con:
        return banco.executar(con, """UPDATE apoio.a3_oferta_teste SET classificacao = NULL WHERE classificacao IS NOT NULL
                                      AND concluida_em < now() - make_interval(days => :d)""", d=config.RETENCAO_DIAS)
