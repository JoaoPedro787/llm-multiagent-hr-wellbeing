"""Modo com token: o teste aberto pelo chat do SinergIA.

Confere o token com o A3 ao abrir e ao enviar, executa a MLP existente e manda ao A3 só a classificação.
Respostas e escore não saem deste processo. Quem chama: main.py.
"""
import json
import logging
import os
import urllib.error
import urllib.request

from .avaliacao import ErroValidacao, avaliar

log = logging.getLogger("sinergia.estresse.chat")
CLASSIFICACAO = {0: "associado_estresse", 1: "nao_associado_estresse"}


class LinkInvalido(Exception):
    pass


class A3ForaDoAr(Exception):
    pass


def _a3(caminho, corpo):
    req = urllib.request.Request(
        os.environ.get("A3_API_URL", "http://agente-a3:8103").rstrip("/") + caminho, data=json.dumps(corpo).encode(),
        headers={"Content-Type": "application/json", "X-A3-Segredo": os.environ.get("A3_SEGREDO_FORMULARIO", "")})
    try:
        with urllib.request.urlopen(req, timeout=10):
            pass
    except urllib.error.HTTPError as exc:
        if exc.code in (410, 422):
            raise LinkInvalido from exc
        log.warning("o A3 respondeu HTTP %s", exc.code)
        raise A3ForaDoAr from exc
    except OSError as exc:
        log.warning("sem contato com o A3: %s", exc.__class__.__name__)
        raise A3ForaDoAr from exc


def validar(token):
    _a3("/formulario/validar", {"token": token})


def enviar(token, respostas, modo):
    """Valida as respostas, executa a MLP e conclui a oferta. ErroValidacao volta para a pessoa corrigir."""
    validar(token)
    try:
        registro, _ = avaliar(respostas, modo=modo)
        classificacao = CLASSIFICACAO[registro["classificacao"]["classe"]]
    except ErroValidacao:
        raise
    except Exception as exc:  # noqa: BLE001 — falha da MLP nunca vira resultado inventado
        log.error("inferência indisponível: %s", exc.__class__.__name__)
        classificacao = "indisponivel"
    _a3("/formulario/concluir", {"token": token, "classificacao": classificacao})


def url_chat(requisicao):
    """Endereço do chat: o configurado, relativo (quando montado sob prefixo) ou o host da requisição."""
    base = os.environ.get("SINERGIA_URL_PUBLICA", "").rstrip("/")
    if not base:
        if getattr(requisicao, "script_root", ""):
            return "/chat"
        nome = requisicao.host.rsplit(":", 1)[0] if not requisicao.host.endswith("]") else requisicao.host
        base = f"{requisicao.scheme}://{nome}:{os.environ.get('A0_PORTA_PUBLICA', '8000')}"
    return base + "/chat"
