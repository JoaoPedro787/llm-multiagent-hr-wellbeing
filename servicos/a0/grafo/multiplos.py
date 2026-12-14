"""Mensagem com vários pedidos: uma subtarefa por pedido, cada uma pelo roteamento de sempre, e uma resposta única.

Quem chama: grafo/conversa.py. `planejar()` roda no nó `classificar`; os nós `executar_subtarefa`,
`aguardar_subtarefas` e `montar_resposta` entram no grafo da conversa:

    classificar ─(MULTIPLO)→ executar_subtarefa ⟲ (uma por execução do nó, cada uma com checkpoint)
                             → montar_resposta ─(alguma esperando agente)→ aguardar_subtarefas → montar_resposta …
                                               └→ END

Cada subtarefa reaproveita os nós da conversa (responder_a0, abrir_ou_carregar_caso, preparar_a2, despachar,
aplicar_resultado, tratar_eventos, acompanhamento.acompanhar), então valem as mesmas regras de permissão,
caso, confirmação, eventos e proteção de dados (o cliente dos agentes examina cada TAREFA e RESULTADO).
O que esses nós publicariam é coletado (`mensagens.coletar`) e vira uma seção da resposta, na ordem dos pedidos.
Uma subtarefa que falha ou pede confirmação não impede as outras. Se um agente responde 202, a resposta sai com
o que já há e a seção dele mostra a espera; `aguardar_subtarefas` começa pelo interrupt (sem efeito antes dele),
então a retomada não repete chamadas: o estado de cada subtarefa (status, saídas, despacho) fica no checkpoint.
Tabelas: orquestracao.mensagem (pela publicação); as demais pelos nós reaproveitados.
"""

from __future__ import annotations

import json
import logging
import uuid

from langgraph.types import interrupt
from sinergia_comum import tempo
from sinergia_comum.protecao import remover_dados_sensiveis

from .. import bd, llm
from ..roteamento import acompanhamento as rot
from ..roteamento import assuntos, classificar, segmentar
from . import acompanhamento, mensagens

log = logging.getLogger("a0.multiplos")
MAXIMO_PEDIDOS = 5
TITULOS = {"A3": "Acompanhamento", "A3_ESCLARECER": "Acompanhamento", "RH": "Falar com o RH", "FORA_ESCOPO": "Fora do meu alcance",
           "MENU": "Pedido sem assunto identificado", "LLM_INDISPONIVEL": "Pedido sem assunto identificado"}
FALHA_GERAL = "Não consegui concluir este pedido agora. Tente de novo em alguns minutos ou fale com o RH."
# Títulos dos blocos, na língua de quem usa o chat (intenção do assunto → título). Sem par aqui, vale o nome do assunto.
TITULO_POR_INTENCAO = {"ATESTADO": "Envio de atestado", "F5": "Equipamentos de proteção", "F5:avaria": "Troca de EPI danificado",
                       "F2": "Férias e benefícios", "F3": "Treinamentos e procedimentos", "F4": "Saúde ocupacional",
                       "F1": "Pausas e ergonomia", "RH": "Assunto com o RH", "FORA_ESCOPO": "Fora do meu alcance"}
TITULO_POR_ROTA = {"A3": "Estresse e apoio", "A3_ESCLARECER": "Estresse e apoio", "MENU": "Pedido sem assunto identificado",
                   "LLM_INDISPONIVEL": "Pedido sem assunto identificado"}
# Botões de resposta que pertencem a um bloco: chegam com o id da subtarefa e só valem enquanto o bloco espera resposta.
BOTOES_DO_BLOCO = {"rh_sim": "Você pediu para abrir a conversa com o RH. A confirmação está logo abaixo.",
                   "rh_nao": "Você preferiu não abrir a conversa com o RH agora.",
                   "confirmar_atestado": "Você conferiu os dados do documento. A resposta do A1 está logo abaixo."}


# ------------------------------------------------------------------ planejamento (nó classificar)
def planejar(s: dict) -> dict | None:
    """Saída do nó `classificar` para uma mensagem com dois ou mais pedidos; None segue o fluxo de intenção única."""
    e = s.get("entrada") or {}
    texto = s.get("texto") or ""
    anexo = bool(e.get("id_arquivo"))
    if e.get("botao") or s.get("assunto_escolhido") or s.get("a3_esperando"):
        return None
    if _sensivel(texto):
        return None
    frags = segmentar.fragmentos(texto)
    oferta = None
    candidatos = segmentar.fragmentos(texto, candidatos=True)
    rotas_candidatas = None
    # Vírgulas e conjunções sem abertura só separam pedidos quando todos os trechos têm rota e há assuntos distintos.
    if len(candidatos) > len(frags):
        oferta = acompanhamento.oferta_aberta(s["id_usuario"])
        rotas = [rotear(s, trecho, oferta, usar_llm=False) for trecho in candidatos]
        chaves = {segmentar.chave(r) for r in rotas}
        if len(chaves) > 1 and all(r["tipo_rota"] not in (*segmentar.SEM_ASSUNTO, "SENSIVEL") for r in rotas):
            frags, rotas_candidatas = candidatos, rotas
    # Sem anexo, só há o que separar com dois trechos; com anexo, basta um trecho de texto (o anexo é o outro pedido).
    if len(frags) < (1 if anexo else 2):
        return None
    if oferta is None:
        oferta = acompanhamento.oferta_aberta(s["id_usuario"])
    pelo_llm = None
    if len(frags) >= 2 and rotas_candidatas is None:
        try:
            pelo_llm = llm.segmentar_pedidos(texto)
        except llm.LLMIndisponivel:
            pelo_llm = None
    # As regras conferem o LLM: assuntos diferentes reconhecidos por regra (palavra-chave, acompanhamento) em trechos
    # separados são pedidos diferentes, mesmo que o LLM os junte; sem essa evidência, vale o significado (LLM).
    rotas = rotas_candidatas or [rotear(s, f, oferta, usar_llm=pelo_llm is None) for f in frags]
    pelas_regras = segmentar.pedidos_das_regras(frags, rotas)
    assuntos_por_regra = {segmentar.chave(p.rota) for p in pelas_regras if p.rota["tipo_rota"] not in segmentar.SEM_ASSUNTO}
    if pelo_llm is not None and len(assuntos_por_regra) <= len(pelo_llm):
        if len(pelo_llm) < 2 and not anexo:
            return None
        pedidos = [segmentar.Pedido(p.trecho.strip() or p.pedido, p.pedido.strip() or p.trecho, p.contexto.strip()) for p in pelo_llm]
        for p in pedidos:
            p.rota = rotear(s, p.pedido, oferta)
        como = "llm"
    else:
        pedidos = pelas_regras
        for p in pedidos:  # pedido sem palavra-chave: agora sim, o roteamento completo (com LLM, se houver)
            if pelo_llm is not None and p.rota["tipo_rota"] in segmentar.SEM_ASSUNTO:
                p.rota = rotear(s, p.pedido, oferta)
        como = "regras" if pelo_llm is None else "regras_conferindo_llm"
    if any(p.rota["tipo_rota"] == "SENSIVEL" for p in pedidos):
        return None  # risco ou mensagem sensível: o fluxo de segurança vale para a mensagem inteira
    pedidos = _um_so_acompanhamento(pedidos)
    if anexo:
        pedidos = _com_anexo(pedidos, e)
    if len(pedidos) < 2:
        return None
    if acompanhamento.entregar_pendentes(s["id_usuario"], s["id_colaborador"]):  # o resultado acabou de aparecer: não repete
        for p in pedidos:
            if p.rota.get("a3_itens"):
                p.rota["a3_itens"] = [i for i in p.rota["a3_itens"] if i["intencao"] not in ("teste_preenchido", "recusa_teste")]
    subtarefas = [_subtarefa(n, p, e) for n, p in enumerate(pedidos, 1)]
    resumo = "; ".join(f"{x['n']}. {x['titulo']}" for x in subtarefas)
    return {"tipo_rota": "MULTIPLO", "subtarefas": subtarefas, "id_resposta": None, "assunto_escolhido": None,
            "rota": {"como": f"segmentacao_{como}", "assunto": None, "usou_llm": como != "regras",
                     "motivo": f"{len(subtarefas)} pedidos na mesma mensagem: {resumo}"}}


def _com_anexo(pedidos: list[segmentar.Pedido], e: dict) -> list[segmentar.Pedido]:
    """O anexo vai só para o pedido de atestado (o primeiro; outros pedidos de atestado entram nele, porque o A1 trata o
    documento numa tarefa só). Sem pedido de atestado no texto, o anexo vira o seu próprio pedido, antes dos outros."""
    rota_anexo = {"tipo_rota": "ATESTADO", "rota": classificar.classificar("", anexo=True).resumo()}
    do_atestado = [p for p in pedidos if p.rota["tipo_rota"] == "ATESTADO"]
    if not do_atestado:
        nome = e.get("nome_arquivo") or "anexo"
        return [segmentar.Pedido(f"[anexo: {nome}]", "Envio do documento anexado", "", rota_anexo, anexo=True), *pedidos]
    primeiro = do_atestado[0]
    for p in do_atestado[1:]:
        primeiro.trecho, primeiro.pedido = f"{primeiro.trecho} {p.trecho}", f"{primeiro.pedido} {p.pedido}"
    primeiro.rota, primeiro.anexo = rota_anexo, True
    return [p for p in pedidos if p is primeiro or p.rota["tipo_rota"] != "ATESTADO"]


def _sensivel(texto: str) -> bool:
    achou = assuntos.por_palavra(texto)
    return bool(achou and achou[0]["intencao"] == "SENSIVEL") or bool(rot.RISCO.search(assuntos.normalizar(texto)))


def rotear(s: dict, texto: str, oferta_aberta: bool, usar_llm: bool = True) -> dict:
    """O mesmo roteamento da mensagem inteira, aplicado a um pedido: acompanhamento (A3) primeiro, depois os assuntos."""
    from .conversa import _tipo

    d = rot.detectar(texto, tempo.hoje(), oferta_aberta=oferta_aberta, esperando_data=None)
    if d.tipo == "SENSIVEL":
        return {"tipo_rota": "SENSIVEL", "rota": {"como": d.como, "motivo": d.motivo}}
    if d.tipo is not None:
        return {"tipo_rota": "A3" if d.tipo == "A3" else "A3_ESCLARECER", "a3_itens": [{**i, "id_evento": str(uuid.uuid4())} for i in d.itens],
                "rota": {"como": d.como, "motivo": d.motivo, "usou_llm": d.como == "llm", "assunto": None}}
    r = classificar.classificar(texto, plural=True, usar_llm=usar_llm)
    return {"tipo_rota": _tipo(r), "rota": r.resumo()}


def _um_so_acompanhamento(pedidos: list[segmentar.Pedido]) -> list[segmentar.Pedido]:
    """O A3 trata várias intenções numa chamada: pedidos dele viram uma subtarefa só (na posição do primeiro)."""
    saida: list[segmentar.Pedido] = []
    primeiro = None
    for p in pedidos:
        if p.rota["tipo_rota"] not in ("A3", "A3_ESCLARECER"):
            saida.append(p)
        elif primeiro is None:
            primeiro = p
            saida.append(p)
        else:
            primeiro.trecho, primeiro.pedido = f"{primeiro.trecho} {p.trecho}", f"{primeiro.pedido} {p.pedido}"
            vistas = {i["intencao"] for i in primeiro.rota.get("a3_itens") or []}
            primeiro.rota["a3_itens"] = (primeiro.rota.get("a3_itens") or []) + [i for i in p.rota.get("a3_itens") or [] if i["intencao"] not in vistas]
            if p.rota["tipo_rota"] == "A3":
                primeiro.rota["tipo_rota"] = "A3"
    return saida


def titulo(tipo: str, rota: dict) -> str:
    a = assuntos.por_id((rota.get("assunto") or {}).get("id_assunto") or 0)
    return TITULO_POR_INTENCAO.get((a or {}).get("intencao") or "") or TITULO_POR_ROTA.get(tipo) or (a or {}).get("nome") or "Pedido"


def _subtarefa(n: int, p: segmentar.Pedido, e: dict | None = None) -> dict:
    tipo, rota = p.rota["tipo_rota"], p.rota.get("rota") or {}
    nome = ((rota.get("assunto") or {}).get("nome")) or TITULOS.get(tipo, "Pedido")
    excedente = n > MAXIMO_PEDIDOS
    anexo = {k: (e or {}).get(k) for k in ("id_arquivo", "nome_arquivo", "mime")} if p.anexo else None
    return {"id": uuid.uuid4().hex[:12], "n": n, "intencao": nome, "titulo": titulo(tipo, rota), "anexo": anexo, "id_caso": None,
            "trecho": p.trecho, "pedido": p.pedido, "contexto": p.contexto, "tipo_rota": tipo, "rota": rota,
            "a3_itens": p.rota.get("a3_itens"), "status": "NAO_ATENDIDO" if excedente else "PENDENTE",
            "saidas": [{"autor": "A0", "tipo": "TEXTO", "dados": {}, "conteudo": "Recebi muitos pedidos de uma vez. Mande este de novo, "
                        "por favor, numa mensagem separada."}] if excedente else [],
            "agentes": [], "id_tarefa": None, "retomar": None, "efeitos": {}}


# ------------------------------------------------------------------ execução (um nó por subtarefa)
def _sub_estado(s: dict, sub: dict) -> dict:
    """Estado de uma execução de intenção única, só com o pedido desta subtarefa (e o contexto que ela precisa)."""
    return {**{k: s.get(k) for k in ("id_conversa", "thread_id", "id_usuario", "id_colaborador", "nome", "perfil")},
            "entrada": {"texto": sub["pedido"], **(sub.get("anexo") or {})}, "texto": sub["pedido"], "tipo_rota": sub["tipo_rota"], "rota": sub["rota"],
            "a3_itens": sub["a3_itens"], "id_caso": None, "acao": None, "payload": {}, "registro_inicial": None, "despacho": None,
            "resultado": None, "resumo": None, "pendente_rh": None, "a3_pendente": None, "a3_esperando": None, "assunto_escolhido": None,
            "contexto_pedido": sub["contexto"], "rastro": {"agentes": [], "rota": sub["rota"]}}


def _rodar(ss: dict) -> dict:
    """Percorre os nós da conversa como o grafo faria para uma mensagem só, até o fim ou até a espera do agente."""
    from . import conversa as c

    destino = c.depois_de_classificar(ss)
    if destino == "acompanhar":
        ss.update(acompanhamento.acompanhar(ss) or {})
        return ss
    if destino == "abrir_ou_carregar_caso":
        ss.update(c.abrir_ou_carregar_caso(ss))
        if not ss.get("acao"):
            ss.update(c.responder_a0(ss) or {})
            return ss
    elif destino == "preparar_a2":
        ss.update(c.preparar_a2(ss))
    else:
        ss.update(c.responder_a0(ss) or {})
        return ss
    ss.update(c.despachar(ss))
    if (ss.get("despacho") or {}).get("status") == "RESPONDIDA":
        _aplicar(ss)
    return ss


def _aplicar(ss: dict) -> None:
    from . import conversa as c

    ss.update(c.aplicar_resultado(ss))
    ss.update(c.tratar_eventos(ss))


def _status(ss: dict) -> str:
    d, r = ss.get("despacho") or {}, ss.get("resultado") or {}
    if d.get("status") == "AGUARDANDO" and not r:
        return "AGUARDANDO"
    if d.get("status") == "ERRO" or r.get("status") == "ERRO" or ss.get("tipo_rota") == "LLM_INDISPONIVEL":
        return "FALHOU"
    if ss.get("pendente_rh") or ss.get("a3_pendente") or ss.get("tipo_rota") == "A3_ESCLARECER":
        return "CONFIRMACAO"
    if ss.get("acao") == "a1.processar_documento" and (ss.get("resumo") or {}).get("estado") == "RECEBIDO":
        return "CONFIRMACAO"  # dados lidos do documento esperando a conferência da pessoa
    return "CONCLUIDA"


def _registrar(sub: dict, ss: dict, caixa: list[dict]) -> None:
    sub["saidas"] = [x for x in sub["saidas"] if x["tipo"] != "AGUARDANDO"] + caixa
    vistos = {a.get("id_tarefa") for a in sub["agentes"]}
    for a in (ss.get("rastro") or {}).get("agentes", []) + [a for m in caixa for a in ((m.get("rastro") or {}).get("agentes") or [])]:
        if a.get("id_tarefa") not in vistos:
            sub["agentes"].append(a)
            vistos.add(a.get("id_tarefa"))
    sub["status"] = _status(ss)
    sub["id_caso"] = ss.get("id_caso") or sub.get("id_caso")
    sub["efeitos"] = {k: ss[k] for k in ("pendente_rh", "a3_pendente") if ss.get(k)}
    d = ss.get("despacho") or {}
    sub["id_tarefa"] = d.get("id_mensagem") or sub.get("id_tarefa")
    sub["retomar"] = {k: ss.get(k) for k in ("acao", "id_caso", "despacho", "registro_inicial", "rastro")} if sub["status"] == "AGUARDANDO" else None


def _falhou(sub: dict, exc: Exception) -> None:
    log.exception("subtarefa %s (%s) falhou: %s", sub["n"], sub["intencao"], exc)
    sub["saidas"] = [x for x in sub["saidas"] if x["tipo"] != "AGUARDANDO"] + [
        {"autor": "A0", "tipo": "TEXTO", "dados": {}, "conteudo": FALHA_GERAL, "rastro": None}]
    sub["status"], sub["retomar"] = "FALHOU", None


def executar_subtarefa(s: dict) -> dict:
    """Nó: executa a próxima subtarefa PENDENTE. Uma por execução do nó, para cada uma ter o seu checkpoint."""
    subs = [dict(x) for x in s["subtarefas"]]
    sub = next(x for x in subs if x["status"] == "PENDENTE")
    ss = _sub_estado(s, sub)
    with mensagens.coletar() as caixa:
        try:
            _rodar(ss)
            _registrar(sub, ss, caixa)
        except Exception as exc:  # noqa: BLE001 — a falha de um pedido não pode derrubar os outros
            _falhou(sub, exc)
    return {"subtarefas": subs, **_efeitos(s, subs)}


def aguardar_subtarefas(s: dict) -> dict:
    """Nó: espera o RESULTADO assíncrono de alguma subtarefa. O interrupt vem antes de tudo: retomar não repete nada."""
    r = interrupt({"pendentes": ids_aguardando(s)}) or {}
    id_tarefa = str(r.get("em_resposta_a") or "")
    subs = [dict(x) for x in s["subtarefas"]]
    sub = next((x for x in subs if x["status"] == "AGUARDANDO" and x["id_tarefa"] == id_tarefa), None)
    if sub is None:
        return {}
    ss = _sub_estado(s, sub) | (sub["retomar"] or {})
    nome = _nome_agente((ss.get("despacho") or {}).get("destino"))
    with mensagens.coletar() as caixa:
        try:
            if r.get("expirada"):
                mensagens.publicar(s["id_conversa"], "A0", f"O {nome} não respondeu a tempo. Tente de novo mais tarde.")
                ss["resultado"] = {"status": "ERRO"}
            else:
                ss["resultado"] = r
                _aplicar(ss)
            _registrar(sub, ss, caixa)
        except Exception as exc:  # noqa: BLE001
            _falhou(sub, exc)
    return {"subtarefas": subs, **_efeitos(s, subs)}


def _efeitos(s: dict, subs: list[dict]) -> dict:
    """O que as subtarefas deixam para a próxima mensagem: pedidos esperando o "sim" do RH e a data pedida pelo A3."""
    rh = {x["id"]: x["efeitos"]["pendente_rh"] for x in subs if x["efeitos"].get("pendente_rh")}
    a3 = [x["efeitos"]["a3_pendente"] for x in subs if x["efeitos"].get("a3_pendente")]
    saida: dict = {}
    if rh:  # cada "sim" do RH vale para o seu bloco (pelo id da subtarefa); pendente_rh fica para quem responde fora do bloco
        saida["pendentes_rh"] = {**(s.get("pendentes_rh") or {}), **rh}
        saida["pendente_rh"] = "\n".join(dict.fromkeys(rh.values()))
    if a3:
        saida["a3_pendente"] = a3[-1]
    return saida


def ids_aguardando(s: dict) -> list[str]:
    return [x["id_tarefa"] for x in s.get("subtarefas") or [] if x["status"] == "AGUARDANDO" and x.get("id_tarefa")]


def _nome_agente(destino: str | None) -> str:
    from .conversa import NOME_AGENTE

    return NOME_AGENTE.get(destino or "", destino or "agente")


# ------------------------------------------------------------------ resposta única
ROTULO_STATUS = {"FALHOU": "não concluído", "CONFIRMACAO": "precisa da sua resposta", "AGUARDANDO": "aguardando o agente",
                 "NAO_ATENDIDO": "não atendido"}


def secao(sub: dict) -> dict:
    textos, botoes, fontes = [], [], []
    extras: dict = {}
    for m in sub["saidas"]:
        d = m.get("dados") or {}
        t = (m.get("conteudo") or "").strip()
        if d.get("titulo") and d["titulo"] not in t:
            t = f"{d['titulo']}\n{t}"
        if t:
            textos.append(t)
        botoes += [b for b in d.get("botoes") or [] if b not in botoes]
        fontes += [f for f in d.get("fontes") or [] if f not in fontes]
        for k in ("menu", "link", "link_teste", "manual", "campos", "id_caso"):
            if d.get(k):
                extras[k] = d[k]
        if d.get("a3") == "oferta":
            extras |= {"a3": "oferta", "id_oferta": d.get("id_oferta")}
    autores = [m["autor"] for m in sub["saidas"] if m.get("autor") not in (None, "A0")]
    return {"id": sub["id"], "n": sub["n"], "titulo": sub["titulo"], "intencao": sub["intencao"], "trecho": sub["trecho"], "status": sub["status"],
            "rotulo_status": ROTULO_STATUS.get(sub["status"]), "texto": remover_dados_sensiveis("\n\n".join(textos) or "—"),
            "botoes": botoes, "fontes": fontes, "autor": autores[0] if autores else "A0", "id_tarefa": sub.get("id_tarefa"), **extras}


def _texto_plano(intro: str, secoes: list[dict]) -> str:
    return "\n\n".join([intro] + [f"{x['n']}. {x['titulo']}" + (f" ({x['rotulo_status']})" if x["rotulo_status"] else "")
                                  + f"\n{x['texto']}" for x in secoes])


def montar(subs: list[dict]) -> tuple[str, dict]:
    secoes = [secao(x) for x in subs]
    intro = f"Você fez {len(secoes)} pedidos nesta mensagem. Respondo cada um abaixo, na ordem."
    conteudo = _texto_plano(intro, secoes)
    dados: dict = {"multiplos": True, "intro": intro, "secoes": secoes, "aguardando": any(x["status"] == "AGUARDANDO" for x in secoes)}
    oferta = next((x for x in secoes if x.get("a3") == "oferta"), None)
    if oferta:  # a oferta do teste do A3 é procurada pela mensagem (acompanhamento.oferta_aberta)
        dados |= {"a3": "oferta", "id_oferta": oferta["id_oferta"]}
    return conteudo, dados


def montar_resposta(s: dict) -> dict:
    """Nó: publica a resposta única (ou a atualiza, quando um agente que estava sendo esperado responde)."""
    subs = s["subtarefas"]
    conteudo, dados = montar(subs)
    rastro = {"rota": s.get("rota"), "agentes": [a for x in subs for a in x["agentes"]],
              "subtarefas": [{"id": x["id"], "n": x["n"], "titulo": x["titulo"], "intencao": x["intencao"], "tipo_rota": x["tipo_rota"],
                              "status": x["status"], "anexo": bool(x.get("anexo")), "destinos": [a.get("agente") for a in x["agentes"]]}
                             for x in subs]}
    if s.get("id_resposta"):
        mensagens.atualizar(s["id_resposta"], conteudo, dados, rastro)
        return {"rastro": rastro}
    id_caso = next((x["id_caso"] for x in subs if x.get("anexo") and x.get("id_caso")), None)  # o caso do documento (conferência)
    return {"id_resposta": mensagens.publicar(s["id_conversa"], "A0", conteudo, "TEXTO", dados, id_caso=id_caso, rastro=rastro), "rastro": rastro}


# ------------------------------------------------------------------ arestas
def depois_de_executar(s: dict) -> str:
    return "executar_subtarefa" if any(x["status"] == "PENDENTE" for x in s["subtarefas"]) else "montar_resposta"


def depois_de_montar(s: dict) -> str:
    return "aguardar_subtarefas" if ids_aguardando(s) else "fim"


# ------------------------------------------------------------------ fora do grafo (a pessoa já mandou outra mensagem)
def resolver_fora_do_grafo(id_conversa: int, id_tarefa: str, texto: str) -> None:
    """A resposta única ainda mostrava a espera deste agente: troca a seção por uma nota (a resposta saiu à parte)."""
    m = bd.linha("""SELECT * FROM orquestracao.mensagem WHERE id_conversa = :c AND (dados ->> 'aguardando')::boolean
                    AND dados -> 'secoes' @> CAST(:f AS jsonb) ORDER BY id_mensagem DESC LIMIT 1""",
                 c=id_conversa, f=json.dumps([{"id_tarefa": id_tarefa}]))
    if not m:
        return
    dados = m["dados"]
    for x in dados["secoes"]:
        if x.get("id_tarefa") == id_tarefa and x["status"] == "AGUARDANDO":
            x |= {"status": "CONCLUIDA", "rotulo_status": None, "texto": texto}
    dados["aguardando"] = any(x["status"] == "AGUARDANDO" for x in dados["secoes"])
    mensagens.atualizar(m["id_mensagem"], m["conteudo"], dados)


# ------------------------------------------------------------------ respostas a um bloco (confirmação pelo id da subtarefa)
def _bloco(id_conversa: int, id_subtarefa: str) -> tuple[dict | None, dict | None]:
    m = bd.linha("""SELECT * FROM orquestracao.mensagem WHERE id_conversa = :c AND dados -> 'secoes' @> CAST(:f AS jsonb)
                    ORDER BY id_mensagem DESC LIMIT 1""", c=id_conversa, f=json.dumps([{"id": id_subtarefa}]))
    if not m:
        return None, None
    return m, next(x for x in m["dados"]["secoes"] if x.get("id") == id_subtarefa)


def espera_resposta(id_conversa: int, id_subtarefa: str) -> bool:
    """O bloco ainda espera a resposta da pessoa (confirmação do RH, conferência do documento)?"""
    _, x = _bloco(id_conversa, id_subtarefa)
    return bool(x and x["status"] == "CONFIRMACAO")


def responder_bloco(id_conversa: int, id_subtarefa: str, botao: str) -> None:
    """A pessoa respondeu no bloco: só ele avança (vira concluído, sem os botões); os outros ficam como estão."""
    m, x = _bloco(id_conversa, id_subtarefa)
    if not x or x["status"] != "CONFIRMACAO" or botao not in BOTOES_DO_BLOCO:
        return
    x |= {"status": "CONCLUIDA", "rotulo_status": None, "botoes": [], "respondido": botao,
          "texto": f"{x['texto']}\n\n{BOTOES_DO_BLOCO[botao]}"}
    dados = m["dados"]
    mensagens.atualizar(m["id_mensagem"], _texto_plano(dados["intro"], dados["secoes"]), dados)
