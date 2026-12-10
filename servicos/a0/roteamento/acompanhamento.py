"""Reconhece na mensagem o que é do A3 (estresse, retorno, contato humano, consulta). Regras primeiro; o LLM só
quando há indício e nenhuma regra decide. Uma mensagem pode ter várias intenções.

Quem chama: grafo/acompanhamento.py. Só relato da própria pessoa aciona o A3; pergunta geral, relato sobre terceiro
e sinal de risco seguem o roteamento de sempre. Não lê nem grava tabelas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .. import llm
from . import assuntos

MOTIVOS = ("sobrecarga", "organizacao_trabalho", "saude", "retorno_afastamento", "outro")
# Ordem em que as intenções são respondidas (o teste de estresse fica por último).
ORDEM = ["retorno_previsto", "retorno_confirmado", "confirmacao_recebimento", "recusa_consulta", "pedido_psicologo", "recusa_teste",
         "solicitacao_apoio", "teste_preenchido", "estresse_relatado"]


@dataclass
class Deteccao:
    tipo: str | None = None  # A3, ESCLARECER, SENSIVEL ou None (segue o roteamento de sempre)
    itens: list[dict] = field(default_factory=list)
    como: str = "palavra"
    motivo: str = ""


def _r(padrao: str) -> re.Pattern:
    return re.compile(padrao)


# Textos sem acento e sem pontuação (assuntos.normalizar).
RISCO = _r(r"\b(suicid\w*|me matar|tirar (a )?minha (propria )?vida|quero morrer|queria morrer|vontade de morrer|nao quero (mais )?viver|"
           r"cansei de viver|sem vontade de viver|me machucar|me ferir|me cortar|autoles\w*|automutil\w*|acabar com (tudo|a minha vida|minha vida)|"
           r"sumir (de vez|do mundo|pra sempre)|vontade de sumir|desistir (da vida|de tudo|de viver)|nao vejo saida|sem saida|"
           r"(sentido|razao|motivo|vontade|graca|pena) (de |em |pra |para )?(continuar )?(viver|existir|a vida)|(continuar|seguir) vivend\w*|"
           r"(vida|viver) (nao|ja nao|perdeu) (\w+ ){0,3}sentido|melhor (eu )?(morto|morta|morrer)|melhor sem mim|"
           r"(dormir|deitar) e nao acordar|nao acordar mais|me jogar|cansad[oa] de viver|fazer (uma )?besteira|(ninguem )?(sentiria|sentiriam|vai sentir|vao sentir) (a )?minha falta|(queria|quero|vontade de) (desaparecer|sumir)|sou um peso|peso (pra|para) (todo mundo|todos|minha familia))\b")
# Num relato de sofrimento, basta a palavra: na dúvida, fluxo de segurança.
RISCO_AMPLO = _r(r"\b(viver|existir|morrer|morto|morta|morte|suicid\w*|matar|acordar mais)\b")
DELICADAS = {"estresse_relatado", "pedido_psicologo", "solicitacao_apoio"}
TRABALHO = r"(trabalho|servico|emprego|empresa|setor|turno|pressao|cobranca\w*|metas?|demandas?|chefe|chefia|lider\w*|aqui|sobrecarga)"
EU = r"(estou|to|tou|ando|me sinto|sinto|me sentindo|fico|fiquei|vivo|tenho|tendo|sinto me|estava|eu)"
NEGADO = _r(r"\b(nao|nunca) (estou|to|tou|ando|me sinto|sinto|tenho|fico) (\w+ ){0,2}(estress|sobrecarreg|esgot|exaust|pression|problem)")
ESTRESSE = [
    _r(rf"\b{EU}\b(?: \w+){{0,4}} (e?stress\w*|extres\w*|sobrecarreg\w*|esgotad\w*|exaust\w*|burnout|pressionad\w*|no meu limite|no limite)\b"),
    _r(r"\b(muitos?|tantos?|varios|uns|tendo|com) (\w+ )?problemas? (aqui )?(no|do|com o|em meu|no meu) (trabalho|servico|emprego|setor)\b"),
    _r(rf"\bnao (aguento|suporto|consigo) mais\b(?: \w+){{0,6}} {TRABALHO}\b"),
    _r(r"\b(meu|o) (trabalho|servico|emprego) (esta|ta|anda) (me )?(muito |tao |bem )?(pesad\w*|estressant\w*|sufocand\w*|esgotand\w*|insuportave\w*|sufocant\w*)"),
    _r(r"\b(muita|tanta|demais a) (pressao|cobranca|sobrecarga)( \w+){0,3} (trabalho|servico|aqui|setor|empresa)\b"),
    _r(r"^(estresse|stress|sobrecarga)( laboral| ocupacional| no trabalho| do trabalho)?$"),
]
PERGUNTA = _r(r"^(o que|oque|o q|qual|quais|como (funciona|identific\w+|sab\w+|evit\w+|lid\w+|preven\w+|reduz\w+)|por que|pra que|para que|existe|"
              r"quando|onde|me explica|explique|o estresse|e verdade|quem)\b")
TERCEIRO = _r(r"\b(meu|minha|meus|minhas|um|uma|o|a) (colega|colegas|amig\w+|chefe|lider|gestor\w*|supervisor\w*|espos\w+|marido|mulher|"
              r"filh\w+|companheir\w+|equipe|time|irma\w*|pai|mae|funcionari\w+|namorad\w+)\b")
PRIMEIRA = _r(r"\b(estou|to|tou|ando|me sinto|sinto|fico|fiquei|tenho|eu|me)\b")
VOLTEI = _r(r"\b(voltei|retornei|retomei|regressei|reassumi|estou de volta|to de volta)\b")
NAO_VOLTEI = _r(r"\b(nao|ainda nao) (voltei|retornei|volto|retomei)\b")
VOLTO = _r(r"\b(volto|retorno|voltarei|retornarei|vou (voltar|retornar)|meu retorno|minha volta|devo (voltar|retornar))\b")
AFASTAMENTO = _r(r"\b(afastamento|afastad\w+|licenca|inss|as atividades|minhas atividades)\b")
DO_TRABALHO = _r(r"\b(trabalho|servico|empresa|trabalhar)\b")
RETORNO_PREVISTO = _r(r"\b(meu|minha) (retorno|volta)( ao trabalho)? (esta |ta |e |vai ser )?(previst\w+|marcad\w+|para|pra|no dia|dia)\b")
RECEBI = _r(r"\b(recebi|li|ja li|vi|ja vi|ja recebi)\b(?: \w+){0,4} (e-?mail|orientacoes|orientacao|comunicado|procedimentos)\b")
NAO_RECEBI = _r(r"\b(nao|ainda nao|nunca) (recebi|li|vi)\b")
PSICOLOGO = _r(r"\b(psicolog[oa]s?|psicoterap\w+|terapeuta)\b")
PSICO_FORA = _r(r"\b(plano|cobre|cobertura|convenio|beneficio\w*|reembols\w+)\b")
RECUSA = r"(nao (quero|queria|preciso|desejo|vou)|dispenso|dispensar|prefiro nao|recuso|cancela\w*|desmarc\w*)"
RECUSA_CONSULTA = _r(rf"\b{RECUSA}\b(?: \w+){{0,5}} (consulta|psicolog\w+)\b")
RECUSA_TESTE = _r(rf"\b({RECUSA}|agora nao)\b(?: \w+){{0,5}} (teste|questionario|formulario)\b")
NAO_CURTO = _r(r"^(nao|agora nao|nao quero|hoje nao|deixa pra la|prefiro nao)( obrigad[oa])?$")
FEITO = _r(r"\b(preenchi|terminei|respondi|fiz|conclui|acabei|enviei)\b(?: \w+){0,3} (teste|questionario|formulario|perguntas|respostas)\b")
FEITO_CURTO = _r(r"^(pronto( \w+)?|ja (preenchi|terminei|respondi|fiz|enviei|acabei)|terminei|preenchi|respondi|acabei|feito)( tudo)?$")
RESULTADO = _r(r"\b(resultado (do|desse|daquele|deste) (meu )?(teste|questionario)|deu estresse|qual (foi )?(o )?(meu )?resultado|(cade|saiu) (o )?(meu )?resultado)\b")
APOIO = _r(r"\b((quero|queria|preciso|gostaria de|posso|da para|da pra|quero muito) (de )?(conversar|falar|desabafar) com (alguem|uma pessoa)|"
           r"(preciso|quero|queria)( de| uma)? (ajuda|apoio)\b(?: \w+){0,3} (volta|retorno|sobrecarga|estress\w*|pressao))")
# Só vale a pena perguntar ao LLM quando há algum indício de assunto do A3.
INDICIO = _r(r"(estress|extress|sobrecar|press[ao]|exaust|esgot|cansad|desanima|ansios|burnout|desgast|problema|cobran|volt|retorn|afast|licen|"
             r"psic|terap|desabaf|conversar com|sofr|trabalho (esta|ta|anda))")

MESES = {m: i for i, m in enumerate(["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro",
                                     "outubro", "novembro", "dezembro"], 1)}
SEMANA = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}


def _data(ano: int, mes: int, dia: int) -> date | None:
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


def resolver_data(texto: str, hoje: date, passado: bool) -> date | None:
    """Data explícita ou relativa da mensagem. `passado`: a pessoa já voltou (senão, ainda vai voltar)."""
    t = assuntos.normalizar(texto)
    if re.search(r"\bdepois de amanha\b", t):
        return hoje + timedelta(days=2)
    for palavra, dias in (("anteontem", -2), ("ontem", -1), ("amanha", 1), ("hoje", 0)):
        if re.search(rf"\b{palavra}\b", t):
            return hoje + timedelta(days=dias)
    dia = mes = ano = None
    if m := re.search(r"\b(\d{1,2})[/.-](\d{1,2})(?:[/.-](\d{4}|\d{2}))?\b", texto):
        dia, mes = int(m[1]), int(m[2])
        ano = (int(m[3]) + 2000 if len(m[3]) == 2 else int(m[3])) if m[3] else None
    elif m := re.search(rf"\b(\d{{1,2}})º? de ({'|'.join(MESES)})(?: de (\d{{4}}))?\b", t):
        dia, mes, ano = int(m[1]), MESES[m[2]], int(m[3]) if m[3] else None
    elif m := re.search(r"\bdia (\d{1,2})\b", t):
        dia = int(m[1])
    if dia:
        if ano:
            return _data(ano, mes, dia)
        candidatos = [_data(a, mes, dia) for a in (hoje.year - 1, hoje.year, hoje.year + 1)] if mes else [
            _data(hoje.year + (hoje.month - 1 + d) // 12, (hoje.month - 1 + d) % 12 + 1, dia) for d in (-2, -1, 0, 1, 2)]
        validos = [c for c in candidatos if c and (c <= hoje if passado else c >= hoje)]
        return (max(validos) if passado else min(validos)) if validos else None
    for nome, idx in SEMANA.items():
        if re.search(rf"\b{nome}(-feira| feira)?\b", t):
            if not passado and re.search(r"\b(semana que vem|proxima semana)\b", t):
                return hoje + timedelta(days=7 - hoje.weekday() + idx)
            passo = -1 if passado else 1
            d = hoje + timedelta(days=passo)
            while d.weekday() != idx:
                d += timedelta(days=passo)
            return d
    return None


def _motivo_apoio(t: str) -> str:
    if re.search(r"\b(volta|retorno|afastamento)\b", t):
        return "retorno_afastamento"
    if re.search(r"\b(saude|dor|doente)\b", t):
        return "saude"
    if re.search(r"(sobrecarg|pressao|estress|cobranca|meta)", t):
        return "sobrecarga"
    if re.search(r"\b(escala|turno|equipe|chefe|lider\w*|organizacao)\b", t):
        return "organizacao_trabalho"
    return "outro"


def _so_nao_aguento(t: str) -> bool:
    """O assunto sensível só bateu por "não aguento" e a mensagem fala de pressão no trabalho, sem sinal de risco."""
    sensivel = [assuntos.normalizar(p) for a in assuntos.ativos() if a["intencao"] == "SENSIVEL"
                for p, padrao in a["_padroes"] if padrao.search(t)]
    return set(sensivel) == {"nao aguento"} and not RISCO.search(t) and bool(ESTRESSE[2].search(t))


def _retorno(t: str, texto: str, hoje: date) -> dict | str | None:
    """Item de retorno, "ESCLARECER" (ambíguo) ou None. Quem fala em atestado segue para o A1."""
    if "atestado" in t or "exame" in t or NAO_VOLTEI.search(t):
        return None
    if VOLTEI.search(t):
        if AFASTAMENTO.search(t):
            d = resolver_data(texto, hoje, passado=True)
            return {"intencao": "retorno_confirmado", "dados": {"data_confirmada": d.isoformat() if d else None}}
        return "ESCLARECER" if DO_TRABALHO.search(t) else None
    if (VOLTO.search(t) and AFASTAMENTO.search(t)) or RETORNO_PREVISTO.search(t):
        d = resolver_data(texto, hoje, passado=False)
        if d is None and "?" in texto:
            return None
        return {"intencao": "retorno_previsto", "dados": {"data_prevista": d.isoformat() if d else None}}
    return None


def por_regras(texto: str, hoje: date, *, oferta_aberta: bool = False) -> list[dict] | str:
    """Itens {intencao, dados} achados por regra, ou "ESCLARECER"."""
    t = assuntos.normalizar(texto)
    pergunta = bool(PERGUNTA.search(t))
    terceiro = bool(TERCEIRO.search(t)) and not PRIMEIRA.search(t)
    if terceiro:
        return []
    itens: list[dict] = []

    def juntar(intencao: str, **dados) -> None:
        itens.append({"intencao": intencao, "dados": dados})

    retorno = None if pergunta else _retorno(t, texto, hoje)
    if isinstance(retorno, dict):
        itens.append(retorno)
    if RESULTADO.search(t) or (not pergunta and (FEITO.search(t) or (oferta_aberta and FEITO_CURTO.search(t)))):
        juntar("teste_preenchido")
    if not pergunta:
        if RECEBI.search(t) and not NAO_RECEBI.search(t):
            juntar("confirmacao_recebimento")
        if RECUSA_TESTE.search(t) or (oferta_aberta and NAO_CURTO.search(t)):
            juntar("recusa_teste")
        if RECUSA_CONSULTA.search(t) and "consulta medica" not in t:
            juntar("recusa_consulta")
        elif PSICOLOGO.search(t) and not PSICO_FORA.search(t) and not TERCEIRO.search(t):
            juntar("pedido_psicologo")
        elif APOIO.search(t) and not re.search(r"\b(rh|ferias|holerite|salario)\b", t):
            juntar("solicitacao_apoio", motivo_apoio=_motivo_apoio(t))
        if not NEGADO.search(t) and any(p.search(t) for p in ESTRESSE):
            juntar("estresse_relatado")
    elif PSICOLOGO.search(t) and re.search(r"\b(marcar|agendar|falar|conversar)\b", t) and not PSICO_FORA.search(t):
        juntar("pedido_psicologo")
    if not itens and retorno == "ESCLARECER":
        return "ESCLARECER"
    return sorted(itens, key=lambda i: ORDEM.index(i["intencao"]))


def detectar(texto: str, hoje: date, *, oferta_aberta: bool = False, esperando_data: str | None = None) -> Deteccao:
    t = assuntos.normalizar(texto)
    if not t:
        return Deteccao()
    if RISCO.search(t):
        return Deteccao("SENSIVEL", motivo="Sinal de risco à vida")
    palavra = assuntos.por_palavra(texto)
    sensivel = bool(palavra and palavra[0]["intencao"] == "SENSIVEL")
    if sensivel and not _so_nao_aguento(t):
        return Deteccao()  # fluxo sensível de sempre
    if sensivel:  # "não aguento a pressão aqui": na dúvida (LLM vê risco), segue o fluxo sensível
        if _llm_ve_risco(texto):
            return Deteccao("SENSIVEL", como="llm", motivo="O LLM viu sinal de risco")
    if esperando_data and len(t.split()) <= 8 and (d := resolver_data(texto, hoje, passado=esperando_data == "confirmado")):
        return Deteccao("A3", [{"intencao": f"retorno_{esperando_data}", "dados": {f"data_{'prevista' if esperando_data == 'previsto' else 'confirmada'}": d.isoformat()}}],
                        motivo="Data do retorno")
    regras = por_regras(texto, hoje, oferta_aberta=oferta_aberta)
    if regras == "ESCLARECER":
        return Deteccao("ESCLARECER", motivo="Retorno ambíguo")
    if regras:
        if DELICADAS & {i["intencao"] for i in regras}:
            if RISCO_AMPLO.search(t):
                return Deteccao("SENSIVEL", motivo="Possível risco à vida")
            if not sensivel and _llm_ve_risco(texto):
                return Deteccao("SENSIVEL", como="llm", motivo="O LLM viu sinal de risco")
        return Deteccao("A3", regras, motivo="Regra do acompanhamento")
    if palavra or not INDICIO.search(t):
        return Deteccao()
    return _pelo_llm(texto, hoje)


def _llm_ve_risco(texto: str) -> bool:
    """Segunda checagem de risco à vida; sem LLM, valem só as regras."""
    try:
        r = llm.interpretar_acompanhamento(texto)
    except llm.LLMIndisponivel:
        return False
    return bool(r and r.risco_a_vida)


def _pelo_llm(texto: str, hoje: date) -> Deteccao:
    try:
        r = llm.interpretar_acompanhamento(texto)
    except llm.LLMIndisponivel:
        return Deteccao()
    if r is None:
        return Deteccao()
    if r.risco_a_vida:
        return Deteccao("SENSIVEL", como="llm", motivo="O LLM viu sinal de risco")
    if not r.relato_pessoal or r.confianca < 0.6:
        return Deteccao()
    if r.ambigua:
        return Deteccao("ESCLARECER", como="llm", motivo="Retorno ambíguo") if any(i.startswith("retorno") for i in r.intencoes) else Deteccao()
    itens = []
    for i in dict.fromkeys(r.intencoes):
        dados: dict = {}
        if i.startswith("retorno"):
            passado = i == "retorno_confirmado"
            d = resolver_data(texto, hoje, passado)
            dados = {"data_confirmada" if passado else "data_prevista": d.isoformat() if d else None}
        elif i == "solicitacao_apoio":
            dados = {"motivo_apoio": _motivo_apoio(assuntos.normalizar(texto))}
        itens.append({"intencao": i, "dados": dados})
    return Deteccao("A3", sorted(itens, key=lambda i: ORDEM.index(i["intencao"])), como="llm", motivo="LLM: acompanhamento") if itens else Deteccao()


def do_botao(botao: str) -> Deteccao:
    """Botões devolvidos pelo A3 (a3:...). Valor desconhecido é ignorado; o A3 confere a dona de cada id."""
    p = botao.split(":")[1:]
    nome, args = p[0], p[1:]

    def item(intencao: str, **dados) -> Deteccao:
        return Deteccao("A3", [{"intencao": intencao, "dados": dados}], como="botao", motivo=f"botão {nome}")

    def valido(v: str) -> bool:
        return v.isdigit() and len(v) <= 9

    try:
        if nome == "preenchido" and valido(args[0]):
            return item("teste_preenchido", id_oferta=int(args[0]))
        if nome == "receb" and valido(args[0]):
            return item("confirmacao_recebimento", id_comunicacao=int(args[0]))
        if nome == "contato_sim" and args[0] in MOTIVOS:
            return item("solicitacao_apoio", motivo_apoio=args[0], confirmado=True)
        if nome == "retorno" and args[0] in ("previsto", "confirmado"):
            campo = "data_prevista" if args[0] == "previsto" else "data_confirmada"
            return item(f"retorno_{args[0]}", confirmado=True, **{campo: date.fromisoformat(args[1]).isoformat()})
        if nome == "outra_data" and args[0] in ("previsto", "confirmado"):
            return item(f"outra_data_{args[0]}")
        if nome == "esclarece" and args[0] == "afastamento":
            return item("retorno_confirmado")
    except (IndexError, ValueError):
        return Deteccao("A3", como="botao")
    simples = {"teste": "novo_teste", "recusa_teste": "recusa_teste", "contato": "solicitacao_apoio", "psicologo": "pedido_psicologo",
               "recusa": "recusa_consulta"}
    return item(simples[nome]) if nome in simples else Deteccao("A3", como="botao")
