"""Separa uma mensagem do chat em pedidos independentes (múltiplas intenções na mesma mensagem).

Quem chama: grafo/multiplos.py (no nó `classificar`). Não lê nem grava tabelas (usa o cache de assuntos).

Como decide, regras primeiro:
1. `fragmentos()` corta a mensagem só onde pode começar outro pedido: fim de frase (? ! . ;) ou conjunção
   ("e", "e também", "além disso"…) seguida de uma ABERTURA de pedido ("como", "quais", "posso", "quero"…).
   O planejador também testa vírgulas e conjunções sem abertura quando os trechos podem ter rotas distintas.
   "Quero mandar o atestado e a declaração" continua um pedido só.
2. Com o LLM ligado, ele decide pelo significado (`llm.segmentar_pedidos`): devolve cada pedido com o trecho
   original, a versão autônoma e o contexto compartilhado (datas, "esse documento").
3. Sem LLM (modo falso ou fora do ar), `agrupar()` junta pelo roteamento: fragmento sem assunto próprio é
   contexto do vizinho, e fragmentos vizinhos do mesmo assunto são o mesmo pedido ("Faltei ontem e quero
   mandar o atestado" → um pedido só). Na dúvida, junta: dividir um pedido em dois é pior do que o contrário.
O contexto de cada pedido (`contexto_compartilhado`) leva só o que ele precisa: a data dita em outro trecho
e, quando há referência ("esse documento", "isso"), o trecho anterior.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Regras como dados: o que pode abrir um pedido novo depois de uma conjunção (texto já dobrado: minúsculo, sem acento).
ABERTURAS = (
    "como", "quando", "qual", "quais", "onde", "quanto", "quantos", "quantas", "o que", "oque", "por que", "porque", "pra que",
    "posso", "pode", "podem", "poderia", "preciso", "precisa", "quero", "queria", "gostaria", "tem como", "tem", "existe",
    "existem", "devo", "da para", "da pra", "e possivel", "tenho direito", "me diga", "me diz", "me explica", "me explique",
    "me fala", "me informa", "me ajuda", "me ajude", "me mande", "me manda", "vou", "cade",
)
CONJUNCOES = ("e tambem", "e ainda", "alem disso", "e", "tambem")
FIM_DE_FRASE = re.compile(r"(?<=[?!.;])\s+")
DATA = re.compile(r"\b(ontem|anteontem|hoje|amanha|semana (passada|que vem)|mes passado|segunda|terca|quarta|quinta|sexta|sabado|domingo|"
                  r"dia \d{1,2}|\d{1,2}/\d{1,2}(/\d{2,4})?)\b")
REFERENCIA = re.compile(r"\b(esse|essa|esses|essas|isso|desse|dessa|disso|nesse|nessa|nisso|dele|dela|nele|nela|o mesmo|a mesma|ele|ela)\b")

_ABRE = "|".join(re.escape(a) for a in sorted(ABERTURAS, key=len, reverse=True))
_CONJ = "|".join(re.escape(c) for c in sorted(CONJUNCOES, key=len, reverse=True))
CORTE = re.compile(rf"\s*,?\s+(?:{_CONJ})\s*,?\s+(?=(?:{_ABRE})\b)")
CORTE_CANDIDATO = re.compile(rf"\s*,?\s+(?:{_CONJ})\s*,?\s+|\s*,\s+(?!\d)")


def dobrar(texto: str) -> str:
    """Minúsculas e sem acento, caractere a caractere: as posições continuam as do texto original."""
    return "".join((unicodedata.normalize("NFKD", c)[:1] or c).lower() for c in texto)


@dataclass
class Pedido:
    """Um pedido independente: o trecho original, o texto que vai ao agente e o contexto compartilhado."""
    trecho: str
    pedido: str
    contexto: str = ""
    rota: dict = field(default_factory=dict)  # preenchida pelo grafo (tipo_rota, rota, a3_itens)
    anexo: bool = False  # só a subtarefa de atestado recebe o anexo da mensagem


def fragmentos(texto: str, *, candidatos: bool = False) -> list[str]:
    """Trechos em ordem. Com candidatos, inclui cortes que ainda precisam ser confirmados pelo roteamento."""
    corte = CORTE_CANDIDATO if candidatos else CORTE
    saida: list[str] = []
    for frase in FIM_DE_FRASE.split((texto or "").strip()):
        pos = 0
        for m in corte.finditer(dobrar(frase)):
            saida.append(frase[pos:m.start()])
            pos = m.end()
        saida.append(frase[pos:])
    return [t.strip() for t in saida if t.strip()]


def pode_ter_varios(texto: str) -> bool:
    """Indício barato: só vale a pena segmentar (e gastar LLM) se há pelo menos dois fragmentos."""
    return len(fragmentos(texto)) >= 2


def contexto_compartilhado(trechos: list[str], i: int) -> str:
    """O que o pedido `i` precisa dos outros trechos, e nada além (proteção de dados: um agente não recebe o
    pedido feito a outro). Referência ("esse documento") → o trecho anterior; sem data própria → só as datas
    citadas nos outros trechos (a expressão, não a frase)."""
    meu = dobrar(trechos[i])
    partes: list[str] = []
    if REFERENCIA.search(meu) and i > 0:
        partes.append(f"Antes, na mesma mensagem: {trechos[i - 1]}")
    if not DATA.search(meu):
        datas: list[str] = []
        for j, t in enumerate(trechos):
            if j != i and not (partes and j == i - 1):
                datas += [t[m.start():m.end()] for m in DATA.finditer(dobrar(t)) if t[m.start():m.end()] not in datas]
        if datas:
            partes.append(f"Data citada na mensagem: {', '.join(datas)}")
    return " | ".join(partes)


def chave(rota: dict) -> tuple:
    """Dois fragmentos com a mesma chave são o mesmo pedido (mesmo assunto, ou o mesmo acompanhamento do A3)."""
    tipo = rota.get("tipo_rota")
    if tipo in ("A3", "A3_ESCLARECER"):
        return ("A3",)
    return (tipo, ((rota.get("rota") or {}).get("assunto") or {}).get("id_assunto"))


SEM_ASSUNTO = ("MENU", "LLM_INDISPONIVEL")


def eh_pedido(fragmento: str) -> bool:
    """Começa como pedido ("Quais…", "Como…", "Posso…") ou é pergunta: não é só contexto de outro trecho."""
    d = dobrar(fragmento).strip()
    return d.endswith("?") or bool(re.match(rf"(?:e\s+)?(?:{_ABRE})\b", d))


def agrupar(frags: list[str], rotas: list[dict]) -> list[tuple[str, dict]]:
    """Junta fragmentos pelo roteamento (modo sem LLM). Devolve [(trecho, rota)] na ordem original.

    Fragmento sem assunto que é só relato ("Bom dia", "faltei ontem") vira contexto do vizinho; fragmento sem assunto
    que é um pedido ("Quais … ?") fica separado: aparece como pedido sem assunto identificado, nunca some.
    Vizinhos do mesmo assunto são o mesmo pedido ("Faltei ontem e quero enviar o atestado")."""
    grupos: list[list] = []  # [texto, rota, tem_assunto, eh_pedido]
    for f, r in zip(frags, rotas, strict=True):
        tem, pedido = r.get("tipo_rota") not in SEM_ASSUNTO, eh_pedido(f)
        if grupos:
            g = grupos[-1]
            so_contexto = not tem and not pedido
            anterior_so_contexto = not g[2] and not g[3]
            if so_contexto or anterior_so_contexto or (tem and g[2] and chave(g[1]) == chave(r)):
                g[0] = f"{g[0]} {f}"
                if tem and not g[2]:  # o grupo era só contexto: herda o assunto deste fragmento
                    g[1], g[2] = r, True
                g[3] = g[3] or pedido
                continue
        grupos.append([f, r, tem, pedido])
    return [(t, r) for t, r, _, _ in grupos]


def pedidos_das_regras(frags: list[str], rotas: list[dict]) -> list[Pedido]:
    grupos = agrupar(frags, rotas)
    trechos = [t for t, _ in grupos]
    return [Pedido(t, t, contexto_compartilhado(trechos, i), r) for i, (t, r) in enumerate(grupos)]
