"""Decide o assunto de uma mensagem: (1) anexo ou botão; (2) palavra-chave; (3) LLM rápido com a lista de
assuntos; (4) menu. Regras primeiro, LLM só quando é preciso critério.

Devolve uma Rota com o porquê (vai para o rastro e para "Testar roteamento" do admin).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from .. import llm
from . import assuntos

CONFIANCA_MINIMA = 0.5


@dataclass
class Rota:
    como: str  # anexo, botao, palavra, llm, menu, llm_indisponivel
    assunto: dict | None = None
    palavra: str | None = None
    confianca: float | None = None
    motivo: str = ""
    usou_llm: bool = False
    modelo: str | None = None

    @property
    def intencao(self) -> str | None:
        return (self.assunto or {}).get("intencao")

    def resumo(self) -> dict:
        d = asdict(self)
        d["assunto"] = {"id_assunto": self.assunto["id_assunto"], "nome": self.assunto["nome"]} if self.assunto else None
        return d


def classificar(texto: str, *, anexo: bool = False, id_assunto_botao: int | None = None, plural: bool = False,
                usar_llm: bool = True) -> Rota:
    if anexo:
        a = assuntos.por_intencao("ATESTADO")
        return Rota("anexo", a, motivo="Mensagem com anexo vai para o Atestado")
    if id_assunto_botao:
        a = assuntos.por_id(id_assunto_botao)
        if a and a["ativo"]:
            return Rota("botao", a, motivo=f"Botão do menu: {a['nome']}")
    achou = assuntos.por_palavra(texto, plural=plural)
    if achou:
        a, palavra = achou
        return Rota("palavra", a, palavra=palavra, confianca=1.0, motivo=f"Palavra-chave \"{palavra}\" do assunto {a['nome']}")
    if not (texto or "").strip():
        return Rota("menu", motivo="Mensagem vazia")
    if not usar_llm:
        return Rota("menu", motivo="Nenhuma palavra-chave (conferência só por regras)")
    try:
        r = llm.classificar_assunto(texto, assuntos.ativos())
    except llm.LLMIndisponivel as exc:
        return Rota("llm_indisponivel", motivo=f"O assistente está indisponível: {str(exc)[:120]}", usou_llm=True)
    if r is None:
        return Rota("menu", motivo="Nenhuma palavra-chave e o LLM está em modo falso: mostra o menu")
    c, modelo = r
    a = assuntos.por_id(c.id_assunto) if c.id_assunto else None
    if a and a["ativo"] and c.confianca >= CONFIANCA_MINIMA:
        return Rota("llm", a, confianca=c.confianca, motivo=f"LLM: {c.motivo}", usou_llm=True, modelo=modelo)
    return Rota("menu", confianca=c.confianca, motivo=f"LLM sem confiança suficiente ({c.confianca:.2f}): {c.motivo}",
                usou_llm=True, modelo=modelo)
