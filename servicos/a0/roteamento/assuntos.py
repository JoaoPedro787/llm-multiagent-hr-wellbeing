"""Assuntos (configuracao.assunto) em cache, normalização de texto e busca por palavra-chave.

O cache recarrega quando o admin salva (`recarregar()`) ou a cada 60 s.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata

from .. import bd

_cache: dict = {"quando": 0.0, "assuntos": []}
_trava = threading.Lock()
TTL = 60


def normalizar(texto: str) -> str:
    """minúsculas, sem acento, sem pontuação (mantém hífen e º), espaços simples."""
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^\w\s\-º]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def recarregar() -> None:
    with _trava:
        _cache["assuntos"] = bd.linhas("SELECT * FROM configuracao.assunto ORDER BY ordem, id_assunto")
        for a in _cache["assuntos"]:
            a["_padroes"] = [(p, _padrao(p)) for p in a["palavras_chave"] or [] if normalizar(p)]
            a["_padroes_plural"] = [(p, _padrao(p, plural=True)) for p in a["palavras_chave"] or [] if normalizar(p)]
        _cache["quando"] = time.monotonic()


def _padrao(palavra: str, plural: bool = False) -> re.Pattern:
    p = normalizar(palavra)
    fim = "" if p.endswith("-") else ((r"(?:s|es)?" if plural else "") + r"(?![\w])")
    return re.compile(r"(?<![\w])" + re.escape(p) + fim)


def todos() -> list[dict]:
    if time.monotonic() - _cache["quando"] > TTL or not _cache["assuntos"]:
        recarregar()
    return _cache["assuntos"]


def ativos() -> list[dict]:
    return [a for a in todos() if a["ativo"]]


def por_id(id_assunto: int) -> dict | None:
    return next((a for a in todos() if a["id_assunto"] == id_assunto), None)


def por_intencao(intencao: str) -> dict | None:
    return next((a for a in ativos() if a["intencao"] == intencao), None)


def menu() -> list[dict]:
    """Assuntos que aparecem como botões para o funcionário (sem 'sensível' e 'fora do escopo')."""
    return [a for a in ativos() if a["intencao"] not in ("SENSIVEL", "FORA_ESCOPO")]


def por_palavra(texto: str, plural: bool = False) -> tuple[dict, str] | None:
    """Primeiro assunto ativo (pela ordem) que tem uma palavra-chave no texto. `plural`: aceita "EPIs" para "epi"
    (usado só ao separar pedidos de uma mensagem; o roteamento de intenção única segue exato)."""
    t = normalizar(texto)
    for a in ativos():
        for palavra, padrao in a["_padroes_plural" if plural else "_padroes"]:
            if padrao.search(t):
                return a, palavra
    return None


def palavras_repetidas() -> dict[str, list[str]]:
    """Avisos para o admin: palavra-chave que aparece em mais de um assunto ativo."""
    vistas: dict[str, list[str]] = {}
    for a in ativos():
        for p in a["palavras_chave"] or []:
            vistas.setdefault(normalizar(p), []).append(a["nome"])
    return {p: nomes for p, nomes in vistas.items() if len(nomes) > 1}
