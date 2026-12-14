"""Cadastro dos agentes (decisão D6): registro com código, aprovação pelo admin, sinal de vida, token.

Tabelas: configuracao.agente (conexão, token cifrado, cartão), configuracao.codigo_registro,
configuracao.historico. O token só é devolvido ao agente uma vez; aqui fica cifrado (Fernet).
"""

from __future__ import annotations

import hmac
import json
from datetime import timedelta

from sinergia_comum import tempo
from sinergia_comum.cifra import cifrar, decifrar, mascarar

from .. import auditoria, bd, seguranca


class CadastroRecusado(Exception):
    pass


def listar() -> list[dict]:
    return bd.linhas("SELECT * FROM configuracao.vw_agente ORDER BY agente")


def obter(agente: str) -> dict | None:
    return bd.linha("SELECT * FROM configuracao.vw_agente WHERE agente = :a", a=agente)


def _codigo_valido(codigo: str, agente: str, con) -> dict | None:
    return bd.linha("""SELECT * FROM configuracao.codigo_registro WHERE codigo_hash = :h
                       AND (agente IS NULL OR agente = :a) AND (expira_em IS NULL OR expira_em > now())
                       AND (reutilizavel OR usado_em IS NULL)""", con, h=seguranca.sha256(codigo), a=agente)


def _validar_prefixo(bruto: str | None) -> str:
    prefixo = (bruto or "").strip().rstrip("/")
    if not prefixo:
        return ""
    if not prefixo.startswith("/") or ".." in prefixo or any(c in prefixo for c in (" ", "?", "#")):
        raise CadastroRecusado("prefixo de endereço inválido")
    return prefixo


def registrar(codigo: str, cartao: dict, endereco: dict) -> dict:
    agente = str(cartao.get("agente", ""))
    if agente not in ("A1", "A2", "A3"):
        raise CadastroRecusado("cartão sem agente válido (A1, A2 ou A3)")
    host, porta = endereco.get("host"), endereco.get("porta")
    esquema = endereco.get("esquema", "http")
    prefixo = _validar_prefixo(endereco.get("prefixo"))
    if not host or not isinstance(porta, int) or esquema not in ("http", "https"):
        raise CadastroRecusado("endereço incompleto: {esquema, host, porta}")
    with bd.transacao() as con:
        atual = bd.linha("SELECT * FROM configuracao.agente WHERE agente = :a FOR UPDATE", con, a=agente)
        if atual and atual["situacao"] == "DESATIVADO":
            raise CadastroRecusado("agente desativado pelo admin")
        cod = _codigo_valido(codigo, agente, con)
        if not cod:
            raise CadastroRecusado("código de registro inválido, vencido ou já usado")
        token = seguranca.aleatorio(32)
        bd.executar("""UPDATE configuracao.agente SET situacao = 'AGUARDANDO_APROVACAO', esquema = :e, host = :h, porta = :p,
                       prefixo = :px, token_cifrado = :t, cartao = CAST(:c AS jsonb), versao_agente = :v, ultimo_sinal = now(),
                       cadastrado_em = now(), aprovado_por = NULL, aprovado_em = NULL, nome = COALESCE(:n, nome)
                       WHERE agente = :a""", con, e=esquema, h=host, p=porta, px=prefixo, t=cifrar(token),
                    c=json.dumps(cartao, ensure_ascii=False), v=cartao.get("versao"), n=cartao.get("nome"), a=agente)
        if not cod["reutilizavel"]:
            bd.executar("UPDATE configuracao.codigo_registro SET usado_em = now(), usado_por = :a WHERE id_codigo = :i", con,
                        a=agente, i=cod["id_codigo"])
        auditoria.historico(f"agente:{agente}", "agente", "cadastro", chave=agente, con=con,
                            antes={"situacao": atual["situacao"] if atual else None},
                            depois={"situacao": "AGUARDANDO_APROVACAO", "host": host, "porta": porta, "token": mascarar(token)})
    return {"id_agente": agente, "situacao": "AGUARDANDO_APROVACAO", "token": token}


def agente_do_token(token: str | None, agente: str | None = None) -> str | None:
    """Descobre qual agente é dono do token (comparação em tempo constante)."""
    if not token:
        return None
    filtro = "WHERE agente = :a" if agente else ""
    for r in bd.linhas(f"SELECT agente, token_cifrado FROM configuracao.agente {filtro}", a=agente):
        if r["token_cifrado"] and hmac.compare_digest(decifrar(r["token_cifrado"]), token):
            return r["agente"]
    return None


def sinal(agente: str, dados: dict) -> str:
    cartao_extra = {"modo": dados.get("modo"), "tarefas_pendentes": dados.get("tarefas_pendentes")}
    bd.executar("""UPDATE configuracao.agente SET ultimo_sinal = now(), versao_agente = COALESCE(:v, versao_agente),
                   cartao = COALESCE(cartao, '{}'::jsonb) || CAST(:c AS jsonb) WHERE agente = :a""",
                v=dados.get("versao"), c=json.dumps(cartao_extra), a=agente)
    return bd.valor("SELECT situacao FROM configuracao.agente WHERE agente = :a", a=agente)


def aprovar(agente: str, quem: str) -> None:
    with bd.transacao() as con:
        n = bd.executar("""UPDATE configuracao.agente SET situacao = 'APROVADO', aprovado_por = :q, aprovado_em = now()
                           WHERE agente = :a AND token_cifrado IS NOT NULL""", con, q=quem, a=agente)
        if not n:
            raise CadastroRecusado("o agente ainda não se cadastrou")
        auditoria.historico(quem, "agente", "aprovar", chave=agente, depois={"situacao": "APROVADO"}, con=con)


def desativar(agente: str, quem: str) -> None:
    with bd.transacao() as con:
        bd.executar("UPDATE configuracao.agente SET situacao = 'DESATIVADO' WHERE agente = :a", con, a=agente)
        auditoria.historico(quem, "agente", "desativar", chave=agente, depois={"situacao": "DESATIVADO"}, con=con)


def reativar(agente: str, quem: str) -> None:
    with bd.transacao() as con:
        bd.executar("UPDATE configuracao.agente SET situacao = 'AGUARDANDO_APROVACAO' WHERE agente = :a", con, a=agente)
        auditoria.historico(quem, "agente", "reativar", chave=agente, depois={"situacao": "AGUARDANDO_APROVACAO"}, con=con)


CAMPOS_EDITAVEIS = ("modo", "esquema", "host", "porta", "prefixo", "verificar_certificado", "caminho_certificado",
                    "tempo_limite_s", "tempo_limite_assincrono_min", "tentativas")


def editar(agente: str, campos: dict, quem: str) -> None:
    campos = {k: v for k, v in campos.items() if k in CAMPOS_EDITAVEIS}
    with bd.transacao() as con:
        antes = bd.linha(f"SELECT {', '.join(CAMPOS_EDITAVEIS)} FROM configuracao.agente WHERE agente = :a", con, a=agente)
        sets = ", ".join(f"{k} = :{k}" for k in campos)
        bd.executar(f"UPDATE configuracao.agente SET {sets} WHERE agente = :agente", con, agente=agente, **campos)
        auditoria.historico(quem, "agente", "editar", chave=agente, antes=antes, depois=campos, con=con)


def gerar_codigo(quem: str, agente: str | None, validade_h: int = 24) -> str:
    codigo = f"reg-{seguranca.aleatorio(9)}"
    with bd.transacao() as con:
        bd.executar("""INSERT INTO configuracao.codigo_registro (codigo_hash, agente, reutilizavel, expira_em, criado_por)
                       VALUES (:h, :a, false, :e, :q)""", con, h=seguranca.sha256(codigo), a=agente or None,
                    e=tempo.agora() + timedelta(hours=validade_h), q=quem)
        auditoria.historico(quem, "codigo_registro", "gerar", chave=agente or "qualquer",
                            depois={"codigo": mascarar(codigo), "validade_h": validade_h}, con=con)
    return codigo


def registrar_embutido(
    agente: str,
    cartao: dict,
    porta: int,
    prefixo: str,
    *,
    auto_aprovar: bool = True,
) -> str:
    """Registra (ou atualiza) um agente rodando embutido no mesmo processo ASGI do Backend."""
    px = _validar_prefixo(prefixo)
    token = seguranca.aleatorio(32)
    situacao_nova = "APROVADO" if auto_aprovar else "AGUARDANDO_APROVACAO"
    with bd.transacao() as con:
        atual = bd.linha("SELECT * FROM configuracao.agente WHERE agente = :a FOR UPDATE", con, a=agente)
        if atual and atual["situacao"] == "DESATIVADO":
            # Mantém desativado se o admin explicitamente desativou o agente no painel.
            situacao_nova = "DESATIVADO"
        elif atual and not auto_aprovar:
            situacao_nova = atual["situacao"]
        aprovado_por = "sistema:embutido" if situacao_nova == "APROVADO" else None
        bd.executar(
            """UPDATE configuracao.agente
               SET modo = 'EMBUTIDO', esquema = 'http', host = '127.0.0.1', porta = :p, prefixo = :px,
                   token_cifrado = :t, cartao = CAST(:c AS jsonb), versao_agente = :v,
                   situacao = :s, ultimo_sinal = now(), cadastrado_em = COALESCE(cadastrado_em, now()),
                   aprovado_por = COALESCE(:ap, aprovado_por),
                   aprovado_em = CASE WHEN :s = 'APROVADO' THEN COALESCE(aprovado_em, now()) ELSE aprovado_em END,
                   nome = COALESCE(:n, nome)
               WHERE agente = :a""",
            con,
            p=porta,
            px=px,
            t=cifrar(token),
            c=json.dumps(cartao, ensure_ascii=False),
            v=cartao.get("versao"),
            s=situacao_nova,
            ap=aprovado_por,
            n=cartao.get("nome"),
            a=agente,
        )
    return token


def renovar_sinais(agentes: list[str]) -> None:
    if not agentes:
        return
    bd.executar("UPDATE configuracao.agente SET ultimo_sinal = now() WHERE agente = ANY(:ags)", ags=list(agentes))


def token(agente: str) -> str:
    return decifrar(bd.valor("SELECT token_cifrado FROM configuracao.agente WHERE agente = :a", a=agente))


def url_base(ag: dict) -> str:
    esquema, host, porta = ag["esquema"], ag["host"], ag["porta"]
    padrao = (esquema == "http" and porta == 80) or (esquema == "https" and porta == 443)
    base = f"{esquema}://{host}" if padrao else f"{esquema}://{host}:{porta}"
    prefixo = (ag.get("prefixo") or "").rstrip("/")
    return f"{base}{prefixo}"
