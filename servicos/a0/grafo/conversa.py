"""Grafo da conversa do funcionário (LangGraph, seção 10.4), com checkpoint no PostgreSQL (schema langgraph).

Nós: receber → proteger → classificar → (responder_a0 | abrir_ou_carregar_caso → despachar | despachar)
→ aguardar_resultado (interrupt, quando o agente responde 202) → aplicar_resultado → tratar_eventos →
enfileirar_entrega. Cada mensagem da pessoa é uma execução; o thread_id é o da conversa.
Mensagem com vários pedidos (grafo/multiplos.py): classificar → executar_subtarefa (uma por pedido, pelos
mesmos nós acima) → montar_resposta (resposta única, uma seção por pedido) ⇄ aguardar_subtarefas.

Quando um RESULTADO assíncrono chega (POST /agentes/resultados), `retomar_se_esperando()` retoma o grafo
com Command(resume=resultado). A resposta do agente vai à pessoa sem ser reescrita, mas passa pelo A0
(proteção de CPF/senha e registro). Tabelas: orquestracao.conversa, mensagem, caso; langgraph.*.
Observabilidade (opcional): cada execução do grafo vira uma trace no Langfuse (nós e arestas pelo callback do
LangChain, estado mascarado); a sessão é um pseudônimo do thread_id.
"""

from __future__ import annotations

import json
import logging
import threading
from typing import TypedDict

import sinergia_observabilidade as obs
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sinergia_comum.bd import url_psycopg
from sinergia_comum.config import carregar
from sinergia_comum.protecao import remover_dados_sensiveis

from .. import bd, llm, modelos_mensagem
from ..agentes import cliente
from ..casos import estados, processador
from ..entrega import servico as entrega
from ..roteamento import assuntos, classificar
from . import acompanhamento, mensagens, multiplos

log = logging.getLogger("a0.grafo")
_grafo = None
_pool = None
_travas: dict[str, threading.Lock] = {}
_trava_global = threading.Lock()
NOME_AGENTE = {"A1": "A1 (atestados)", "A2": "A2 (orientação)", "A3": "A3 (apoio)"}


class Estado(TypedDict, total=False):
    id_conversa: int
    thread_id: str
    id_usuario: int
    id_colaborador: int | None
    nome: str
    perfil: str
    entrada: dict
    texto: str
    tipo_rota: str | None
    rota: dict | None
    id_caso: int | None
    acao: str | None
    payload: dict
    registro_inicial: dict | None
    despacho: dict | None
    resultado: dict | None
    resumo: dict | None
    pendente_rh: str | None
    assunto_escolhido: int | None
    a3_itens: list | None  # intenções do acompanhamento (A3) nesta mensagem
    a3_pendente: str | None  # o A3 perguntou a data do retorno: "previsto" ou "confirmado"
    a3_esperando: str | None  # a mesma pergunta, vista pela mensagem seguinte
    subtarefas: list | None  # mensagem com vários pedidos: um item por pedido (grafo/multiplos.py)
    id_resposta: int | None  # a resposta única já publicada (é atualizada quando um agente esperado responde)
    contexto_pedido: str | None  # numa subtarefa: o que o pedido precisa do resto da mensagem
    pendentes_rh: dict | None  # id da subtarefa → pedido que espera o "sim" do RH (continua de uma mensagem para a outra)
    rastro: dict


# ============================================================================ nós
def receber(s: Estado) -> dict:
    """Zera os campos de uma execução (pendente_rh e assunto_escolhido continuam de uma mensagem para a outra)."""
    e = s.get("entrada") or {}
    return {"texto": (e.get("texto") or "").strip(), "tipo_rota": None, "rota": None, "id_caso": None, "acao": None,
            "payload": {}, "registro_inicial": None, "despacho": None, "resultado": None, "resumo": None,
            "a3_itens": None, "a3_esperando": s.get("a3_pendente"), "a3_pendente": None,
            "subtarefas": None, "id_resposta": None, "contexto_pedido": None, "rastro": {"agentes": [], "rota": None}}


def proteger(s: Estado) -> dict:
    """Troca CPF e senha antes de qualquer LLM ou gravação; grava a mensagem da pessoa."""
    e = s["entrada"]
    texto = remover_dados_sensiveis(s["texto"])
    if e.get("id_arquivo"):
        mensagens.publicar(s["id_conversa"], "PESSOA", e.get("nome_arquivo") or "anexo", "ANEXO",
                           {"id_arquivo": e["id_arquivo"], "mime": e.get("mime")})
        if texto:
            mensagens.publicar(s["id_conversa"], "PESSOA", texto)
    else:
        mensagens.publicar(s["id_conversa"], "PESSOA", e.get("rotulo") or texto)
    return {"texto": texto}


INTENCAO_PARA_ROTA = {"SENSIVEL": "SENSIVEL", "ATESTADO": "ATESTADO", "RH": "RH", "FORA_ESCOPO": "FORA_ESCOPO"}


def _tipo(rota: classificar.Rota) -> str:
    if rota.como == "llm_indisponivel":
        return "LLM_INDISPONIVEL"
    i = rota.intencao
    if not i:
        return "MENU"
    return INTENCAO_PARA_ROTA.get(i, "A2" if i.startswith("F") else "MENU")


def no_classificar(s: Estado) -> dict:
    e = s["entrada"]
    sub, botao_bloco = e.get("subtarefa"), (e.get("botao") or "")
    if sub and botao_bloco in multiplos.BOTOES_DO_BLOCO and not multiplos.espera_resposta(s["id_conversa"], sub):
        # resposta a um bloco que já foi atendido (clique repetido, página antiga): não repete a ação
        return {"tipo_rota": "JA_ATENDIDO", "rota": {"como": "botao", "motivo": f"bloco {sub} já atendido"}}
    varios = multiplos.planejar(s)  # dois ou mais pedidos independentes; senão, o roteamento de intenção única
    if varios is not None:
        return varios
    do_a3 = acompanhamento.rotear(s)
    if do_a3 is not None:
        return do_a3
    botao = e.get("botao") or ""
    especiais = {"confirmar_atestado": "CONFIRMAR", "rh_sim": "RH_SIM", "rh_nao": "RH_NAO", "menu": "MENU"}
    if botao in especiais:
        return {"tipo_rota": especiais[botao], "rota": {"como": "botao", "motivo": f"botão {botao}"}}
    if botao.startswith("assunto:"):
        rota = classificar.classificar("", id_assunto_botao=int(botao.split(":")[1]))
        tipo = _tipo(rota)
        extra = {}
        if tipo == "A2":  # pergunta ainda não veio: guarda o assunto para a próxima mensagem
            tipo, extra = "ESCOLHEU_ASSUNTO", {"assunto_escolhido": rota.assunto["id_assunto"]}
        if tipo == "ATESTADO":
            extra = {"texto": "Quero enviar um atestado"}
        return {"tipo_rota": tipo, "rota": rota.resumo(), **extra}
    rota = classificar.classificar(s["texto"], anexo=bool(e.get("id_arquivo")))
    # Assunto escolhido no menu vale para a pergunta seguinte, mas mensagem sensível sempre tem prioridade.
    if s.get("assunto_escolhido") and rota.intencao != "SENSIVEL" and rota.como != "anexo":
        a = assuntos.por_id(s["assunto_escolhido"])
        if a:
            rota = classificar.Rota("menu", a, motivo=f"Assunto escolhido no menu: {a['nome']}")
    return {"tipo_rota": _tipo(rota), "rota": rota.resumo(), "assunto_escolhido": None}


def _menu(s: Estado, texto: str = "Posso ajudar em mais alguma coisa?") -> None:
    mensagens.publicar(s["id_conversa"], "A0", texto, "BOTOES", {"menu": True}, rastro={"rota": s.get("rota")})


CUMPRIMENTOS = frozenset({
    "oi", "ola", "bom dia", "boa tarde", "boa noite", "tudo bem", "como vai",
    "oi tudo bem", "ola tudo bem", "oi como vai", "ola como vai",
})


def responder_a0(s: Estado) -> dict:
    """Respostas do próprio A0 (sem agente): sensível, RH, fora do escopo, menu."""
    tipo, conv = s["tipo_rota"], s["id_conversa"]
    rastro = {"rota": s.get("rota"), "agentes": []}
    entrada = s.get("entrada") or {}
    texto = s.get("texto") or ""
    if (tipo in ("MENU", "FORA_ESCOPO") and not entrada.get("botao")
            and not entrada.get("id_arquivo") and assuntos.normalizar(texto) in CUMPRIMENTOS):
        try:
            resposta = llm.responder_cumprimento(texto)
        except llm.LLMIndisponivel:
            resposta = None
        if resposta is not None:
            conteudo, modelo = resposta
            if conteudo.texto.strip():
                mensagens.publicar(conv, "A0", conteudo.texto.strip(),
                                   rastro=rastro | {"resposta_llm": {"modelo": modelo}})
                return {}
    if tipo == "SENSIVEL":
        _, texto = modelos_mensagem.texto("acolhimento_sensivel", nome=s["nome"])
        with bd.transacao() as con:
            idch = bd.valor("""INSERT INTO orquestracao.conversa_humana (id_solicitante, assunto, prioridade, origem, lida_rh)
                               VALUES (:u, 'Mensagem sensível no chat', 'ALTA', 'SENSIVEL', false) RETURNING id_conversa_humana""",
                            con, u=s["id_usuario"])
            bd.executar("""INSERT INTO orquestracao.mensagem_humana (id_conversa_humana, id_autor, do_rh, texto)
                           VALUES (:i, NULL, false, :t)""", con, i=idch,
                        t=f"Mensagem recebida no chat do SinergIA: \"{s['texto']}\". O SinergIA respondeu com o acolhimento e abriu esta conversa.")
            entrega.avisar_perfil("RH", "Mensagem sensível — prioridade alta", f"Conversa nº {idch} aberta automaticamente. Responda o quanto antes.",
                                  origem=f"sensivel:{idch}", con=con)
            em_acomp = bd.linhas("""SELECT id_caso FROM orquestracao.caso WHERE id_colaborador = :c AND estado = 'EM_ACOMPANHAMENTO'""",
                                 con, c=s["id_colaborador"])
            for k in em_acomp:
                estados.mover(con, k["id_caso"], "ESCALADO", "A0", "Mensagem sensível no chat")
        mensagens.publicar(conv, "A0", texto, rastro=rastro | {"conversa_rh": idch, "casos_escalados": [k["id_caso"] for k in em_acomp]})
    elif tipo == "RH":
        mensagens.publicar(conv, "A0", "Esse assunto é com o RH. Quer que eu abra uma conversa com o RH?", "BOTOES",
                           {"botoes": [{"botao": "rh_sim", "rotulo": "Sim, abrir conversa"}, {"botao": "rh_nao", "rotulo": "Agora não"}]},
                           rastro=rastro)
        return {"pendente_rh": s["texto"] or "Quero falar com o RH"}
    elif tipo == "RH_SIM":
        sub = entrada.get("subtarefa")
        pendentes = dict(s.get("pendentes_rh") or {})
        pergunta = pendentes.pop(sub, None) if sub else None
        pergunta = pergunta or s.get("pendente_rh") or "Quero falar com o RH"
        with bd.transacao() as con:
            idch = bd.valor("""INSERT INTO orquestracao.conversa_humana (id_solicitante, assunto, origem, lida_rh)
                               VALUES (:u, :a, 'PESSOA', false) RETURNING id_conversa_humana""", con,
                            u=s["id_usuario"], a=pergunta[:80])
            bd.executar("""INSERT INTO orquestracao.mensagem_humana (id_conversa_humana, id_autor, do_rh, texto)
                           VALUES (:i, :u, false, :t)""", con, i=idch, u=s["id_usuario"], t=pergunta)
        mensagens.publicar(conv, "A0", f"Pronto! Abri a conversa nº {idch} com o RH. Você acompanha a resposta em Mensagens.",
                           dados={"link": "/mensagens"}, rastro=rastro | {"conversa_rh": idch})
        return _restantes_rh(pendentes if sub else {})
    elif tipo == "RH_NAO":
        _menu(s, "Tudo bem! Posso ajudar em mais alguma coisa?")
        pendentes = dict(s.get("pendentes_rh") or {})
        pendentes.pop(entrada.get("subtarefa"), None)
        return _restantes_rh(pendentes if entrada.get("subtarefa") else {})
    elif tipo == "JA_ATENDIDO":
        _menu(s, "Esse pedido já foi atendido. Posso ajudar em mais alguma coisa?")
    elif tipo == "FORA_ESCOPO":
        _, texto = modelos_mensagem.texto("fora_escopo", nome=s["nome"])
        mensagens.publicar(conv, "A0", texto, rastro=rastro)
        _menu(s, "Escolha um assunto:")
    elif tipo == "ESCOLHEU_ASSUNTO":
        a = assuntos.por_id(s["assunto_escolhido"])
        mensagens.publicar(conv, "A0", f"Certo: {a['nome'].lower()}. Qual é a sua dúvida?", rastro=rastro)
    elif tipo == "LLM_INDISPONIVEL":
        _menu(s, "O assistente está indisponível agora; use o menu ou o formulário \"Registrar ausência\".")
    elif tipo == "CONFIRMAR":
        mensagens.publicar(conv, "A0", "Não encontrei um atestado esperando a sua conferência nesta conversa.", rastro=rastro)
    else:
        _menu(s, "Não entendi bem. Escolha um assunto ou fale com o RH:")
    return {}


def _restantes_rh(pendentes: dict) -> dict:
    """Outros blocos que ainda esperam o "sim" do RH continuam esperando; o resto é zerado."""
    return {"pendentes_rh": pendentes or None, "pendente_rh": "\n".join(pendentes.values()) or None}


def abrir_ou_carregar_caso(s: Estado) -> dict:
    """Atestado pelo chat: usa o caso aberto desta conversa (NOVO/RECEBIDO) ou abre um novo."""
    e = s["entrada"]
    aberto = bd.linha("""SELECT * FROM orquestracao.caso WHERE id_colaborador = :c AND id_conversa = :v AND origem = 'CHAT'
                         AND estado IN ('NOVO', 'RECEBIDO') ORDER BY id_caso DESC LIMIT 1""", c=s["id_colaborador"], v=s["id_conversa"])
    if s["tipo_rota"] == "CONFIRMAR":
        if not aberto or aberto["estado"] != "RECEBIDO":
            return {"acao": None, "tipo_rota": "CONFIRMAR"}
        lidos = aberto["dados_atestado"] or {}
        corrigidos = {k: v for k, v in (e.get("campos") or {}).items() if v not in (None, "")}
        confirmado = {**{k: lidos.get(k) for k in ("tipo", "inicio", "dias", "fim", "data_emissao", "profissional", "clinica",
                                                   "nome_no_documento")}, **corrigidos}
        if "profissional" in corrigidos and isinstance(lidos.get("profissional"), dict) and isinstance(corrigidos["profissional"], dict):
            confirmado["profissional"] = {**lidos["profissional"], **corrigidos["profissional"]}
        mudou = [k for k, v in corrigidos.items() if lidos.get(k) != v]
        return {"id_caso": aberto["id_caso"], "acao": "a1.confirmar", "registro_inicial": aberto["registro_inicial"],
                "payload": {"atestado_confirmado": confirmado, "campos_corrigidos": mudou, "atestado_extraido": lidos}}
    if aberto:
        caso = aberto
    else:
        registro = {"nome": s["nome"], "canal": "portal", "origem": "CHAT", "aberto_por": "colaborador"}
        with bd.transacao() as con:
            id_caso = estados.abrir(con, s["id_colaborador"], "CHAT", registro, id_conversa=s["id_conversa"])
        caso = processador.caso(id_caso)
    if e.get("id_arquivo"):
        from ..api.agentes import link_arquivo

        arq = bd.linha("SELECT * FROM orquestracao.arquivo WHERE id_arquivo = :i", i=e["id_arquivo"])
        bd.executar("UPDATE orquestracao.caso SET id_arquivo = :a WHERE id_caso = :c", a=arq["id_arquivo"], c=caso["id_caso"])
        return {"id_caso": caso["id_caso"], "acao": "a1.processar_documento", "registro_inicial": caso["registro_inicial"],
                "payload": {"arquivo": {"url": link_arquivo(arq["id_arquivo"]), "mime": arq["mime"], "sha256": arq["sha256"],
                                        "nome": arq["nome_original"]}}}
    historico = [m["conteudo"] for m in mensagens.ultimas(s["id_conversa"])[-6:] if m["autor"] == "PESSOA"]
    if s.get("contexto_pedido") is not None:  # subtarefa: sem a mensagem inteira (que traz os outros pedidos), com o contexto dela
        historico = historico[:-1] + ([s["contexto_pedido"]] if s["contexto_pedido"] else [])
    return {"id_caso": caso["id_caso"], "acao": "a1.conversar", "registro_inicial": caso["registro_inicial"],
            "payload": {"texto": s["texto"], "historico_resumo": " | ".join(historico)[-500:]}}


def preparar_a2(s: Estado) -> dict:
    a = assuntos.por_id(s["rota"]["assunto"]["id_assunto"])
    intencao, _, subtipo = (a["intencao"] or "F2").partition(":")
    return {"acao": "a2.responder", "registro_inicial": {"nome": s["nome"]},
            "payload": {"pergunta": s["texto"], "intencao": intencao, "subtipo": subtipo or None, "perfil": s["perfil"],
                        "historico_resumo": s.get("contexto_pedido") or "", "nome": s["nome"], "assunto": a["nome"]}}


def despachar(s: Estado) -> dict:
    if not s.get("acao"):
        return {"despacho": None}
    d = cliente.despachar(s["acao"], contexto={"id_colaborador": s["id_colaborador"], "perfil": s["perfil"], "canal": "portal"},
                          payload=s["payload"], id_caso=s.get("id_caso"), thread_id=s["thread_id"],
                          registro_inicial=s.get("registro_inicial"))
    rastro = s["rastro"] | {"rota": s.get("rota"), "agentes": s["rastro"]["agentes"] + [
        {"agente": d.destino, "acao": d.acao, "modo": d.modo, "status": d.status, "duracao_ms": d.duracao_ms, "id_tarefa": d.id_mensagem}]}
    nome = NOME_AGENTE.get(d.destino, d.destino)
    if d.status == "AGUARDANDO":
        mensagens.publicar(s["id_conversa"], "A0", f"Aguardando o {nome}…", "AGUARDANDO",
                           {"id_tarefa": d.id_mensagem, "agente": d.destino, "manual": d.manual}, id_caso=s.get("id_caso"))
    elif d.status == "ERRO":
        dica = " Use o formulário \"Registrar ausência\" ou tente de novo em alguns minutos." if d.destino == "A1" else \
            " Tente de novo em alguns minutos ou fale com o RH."
        mensagens.publicar(s["id_conversa"], "A0", f"O {nome} está indisponível agora.{dica}", id_caso=s.get("id_caso"),
                           rastro=rastro | {"erro": d.erro})
    return {"despacho": {"id_mensagem": d.id_mensagem, "status": d.status, "destino": d.destino, "manual": d.manual},
            "resultado": d.resultado, "rastro": rastro}


def aguardar_resultado(s: Estado) -> dict:
    """Para o grafo até o RESULTADO assíncrono chegar (ou a tarefa expirar)."""
    r = interrupt({"id_tarefa": s["despacho"]["id_mensagem"], "agente": s["despacho"]["destino"]})
    nome = NOME_AGENTE.get(s["despacho"]["destino"], s["despacho"]["destino"])
    if not r or r.get("expirada"):
        mensagens.concluir_espera(s["id_conversa"], s["despacho"]["id_mensagem"], f"O {nome} não respondeu a tempo.")
        mensagens.publicar(s["id_conversa"], "A0", f"O {nome} não respondeu a tempo. Tente de novo mais tarde"
                           + (" ou use o formulário \"Registrar ausência\"." if s["despacho"]["destino"] == "A1" else "."),
                           id_caso=s.get("id_caso"))
        return {"resultado": None}
    mensagens.concluir_espera(s["id_conversa"], s["despacho"]["id_mensagem"], f"Resposta do {nome} recebida.")
    return {"resultado": r}


def publicar_resultado(id_conversa: int, acao: str, resultado: dict, resumo: dict, id_caso: int | None, rastro: dict) -> None:
    """Mostra na conversa o que o agente devolveu para a pessoa (sem reescrever)."""
    autor = resultado.get("origem", "A0")
    if resultado.get("status") == "ERRO":
        erro = resultado.get("erro") or {}
        mensagens.publicar(id_conversa, "A0", f"O {NOME_AGENTE.get(autor, autor)} não conseguiu concluir: {erro.get('mensagem', 'erro')}"
                           + (" Tente de novo daqui a pouco." if erro.get("reprocessavel") else ""), id_caso=id_caso, rastro=rastro)
        return
    for sd in resumo.get("saidas_chat") or []:
        mensagens.publicar(id_conversa, autor, sd.get("texto") or sd.get("titulo") or "", "TEXTO",
                           {"titulo": sd.get("titulo"), "fontes": sd.get("fontes") or []}, id_caso=id_caso, rastro=rastro)
    extraido = (resultado.get("payload") or {}).get("atestado_extraido")
    if acao == "a1.processar_documento" and extraido and resumo.get("estado") == "RECEBIDO":
        mensagens.publicar(id_conversa, "A0", "Confira os dados lidos do documento:", "CAMPOS", {"campos": extraido, "id_caso": id_caso},
                           id_caso=id_caso)
    if not resumo.get("estado_aceito", True):
        mensagens.publicar(id_conversa, "A0", f"O A0 recusou o estado proposto ({resultado.get('estado_proposto')}); o caso ficou como estava.",
                           "SISTEMA", id_caso=id_caso)


def aplicar_resultado(s: Estado) -> dict:
    resultado = s["resultado"]
    t = processador.tarefa(s["despacho"]["id_mensagem"])
    resumo = processador.aplicar(t, resultado, chat={"id_conversa": s["id_conversa"], "id_colaborador": s["id_colaborador"],
                                                     "perfil": s["perfil"]})
    publicar_resultado(s["id_conversa"], s["acao"], resultado, resumo, s.get("id_caso"), s["rastro"])
    return {"resumo": {k: resumo.get(k) for k in ("estado", "estado_aceito", "seguintes")}}


def tratar_eventos(s: Estado) -> dict:
    """Os eventos já viraram ações no processador; aqui decide o próximo passo da conversa."""
    resultado, resumo = s.get("resultado") or {}, s.get("resumo") or {}
    if s["acao"] in ("a1.confirmar",) and resumo.get("estado") not in (None, "NOVO", "RECEBIDO"):
        _menu(s)
    if s["acao"] == "a2.responder" and (resultado.get("payload") or {}).get("encaminhar_rh"):
        mensagens.publicar(s["id_conversa"], "A0", "Quer que eu abra uma conversa com o RH sobre isso?", "BOTOES",
                           {"botoes": [{"botao": "rh_sim", "rotulo": "Sim, abrir conversa"}, {"botao": "rh_nao", "rotulo": "Agora não"}]})
        return {"pendente_rh": s["texto"]}
    return {}


def enfileirar_entrega(s: Estado) -> dict:
    """As entregas (painel/e-mail) foram gravadas junto com o resultado; aqui fecha o rastro da última resposta."""
    rastro = s.get("rastro") or {}
    rastro["seguintes"] = (s.get("resumo") or {}).get("seguintes")
    bd.executar("""UPDATE orquestracao.mensagem SET rastro = COALESCE(rastro, '{}'::jsonb) || CAST(:r AS jsonb)
                   WHERE id_mensagem = (SELECT max(id_mensagem) FROM orquestracao.mensagem WHERE id_conversa = :c AND autor <> 'PESSOA')""",
                r=json.dumps(rastro, default=str), c=s["id_conversa"])
    return {}


# ============================================================================ arestas
def depois_de_classificar(s: Estado) -> str:
    if s["tipo_rota"] in ("ATESTADO", "CONFIRMAR"):
        return "abrir_ou_carregar_caso"
    if s["tipo_rota"] == "A2":
        return "preparar_a2"
    if s["tipo_rota"] in ("A3", "A3_ESCLARECER"):
        return "acompanhar"
    if s["tipo_rota"] == "MULTIPLO":
        return "executar_subtarefa"
    return "responder_a0"


def depois_de_abrir(s: Estado) -> str:
    return "despachar" if s.get("acao") else "responder_a0"


def depois_de_despachar(s: Estado) -> str:
    d = s.get("despacho") or {}
    if d.get("status") == "RESPONDIDA":
        return "aplicar_resultado"
    if d.get("status") == "AGUARDANDO":
        return "aguardar_resultado"
    return END


def depois_de_aguardar(s: Estado) -> str:
    return "aplicar_resultado" if s.get("resultado") else END


def construir(checkpointer=None):
    g = StateGraph(Estado)
    for nome, fn in [("receber", receber), ("proteger", proteger), ("classificar", no_classificar), ("responder_a0", responder_a0),
                     ("abrir_ou_carregar_caso", abrir_ou_carregar_caso), ("preparar_a2", preparar_a2),
                     ("acompanhar", acompanhamento.acompanhar), ("despachar", despachar),
                     ("aguardar_resultado", aguardar_resultado), ("aplicar_resultado", aplicar_resultado),
                     ("tratar_eventos", tratar_eventos), ("enfileirar_entrega", enfileirar_entrega),
                     ("executar_subtarefa", multiplos.executar_subtarefa), ("montar_resposta", multiplos.montar_resposta),
                     ("aguardar_subtarefas", multiplos.aguardar_subtarefas)]:
        g.add_node(nome, fn)
    g.add_edge(START, "receber")
    g.add_edge("receber", "proteger")
    g.add_edge("proteger", "classificar")
    g.add_conditional_edges("classificar", depois_de_classificar,
                            ["abrir_ou_carregar_caso", "preparar_a2", "acompanhar", "responder_a0", "executar_subtarefa"])
    g.add_conditional_edges("executar_subtarefa", multiplos.depois_de_executar, ["executar_subtarefa", "montar_resposta"])
    g.add_conditional_edges("montar_resposta", multiplos.depois_de_montar, {"aguardar_subtarefas": "aguardar_subtarefas", "fim": END})
    g.add_edge("aguardar_subtarefas", "montar_resposta")
    g.add_conditional_edges("abrir_ou_carregar_caso", depois_de_abrir, ["despachar", "responder_a0"])
    g.add_edge("preparar_a2", "despachar")
    g.add_conditional_edges("despachar", depois_de_despachar, ["aplicar_resultado", "aguardar_resultado", END])
    g.add_conditional_edges("aguardar_resultado", depois_de_aguardar, ["aplicar_resultado", END])
    g.add_edge("aplicar_resultado", "tratar_eventos")
    g.add_edge("tratar_eventos", "enfileirar_entrega")
    g.add_edge("enfileirar_entrega", END)
    g.add_edge("responder_a0", END)
    g.add_edge("acompanhar", END)
    obs.permitir_valores(*g.nodes)  # nomes dos nós podem aparecer nas traces (decisões das arestas)
    return g.compile(checkpointer=checkpointer)


# ============================================================================ ciclo de vida e uso
def _configurar_conexao_langgraph(con) -> None:
    con.execute("SET search_path TO langgraph, public")


def iniciar() -> None:
    global _grafo, _pool
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    cfg = carregar()
    kwargs = {"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}
    pool_kw: dict = {"min_size": 1, "max_size": cfg.langgraph_pool_max, "open": True, "kwargs": kwargs}
    if cfg.banco_gerenciado:
        # Neon Pooler e alguns poolers gerenciados rejeitam `options=-c search_path=...` no startup packet.
        pool_kw["configure"] = _configurar_conexao_langgraph
    else:
        kwargs["options"] = "-c search_path=langgraph"

    _pool = ConnectionPool(conninfo=url_psycopg("a0_orquestrador", direta=True), **pool_kw)
    saver = PostgresSaver(_pool)
    saver.setup()
    _grafo = construir(saver)
    log.info("grafo da conversa pronto (checkpoint no PostgreSQL)")


def encerrar() -> None:
    if _pool:
        _pool.close()


def diagrama() -> str:
    return construir().get_graph().draw_mermaid()


def _trava(thread_id: str) -> threading.Lock:
    with _trava_global:
        return _travas.setdefault(thread_id, threading.Lock())


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def conversar(u: dict, entrada: dict, conversa: dict | None = None) -> dict:
    """Uma mensagem da pessoa (texto, anexo ou botão) passa pelo grafo inteiro."""
    conversa = conversa or mensagens.conversa_ativa(u["id_usuario"])
    nome = bd.valor("SELECT nome FROM cadastro.colaborador WHERE id_colaborador = :c", c=u["id_colaborador"]) or u["nome_exibicao"]
    with _trava(conversa["thread_id"]), _rastrear("A0 · conversa", conversa["thread_id"], {
            "tem_anexo": bool(entrada.get("id_arquivo")), "botao": entrada.get("botao"),
            "caracteres": len(entrada.get("texto") or "")}) as op:
        final = _grafo.invoke({"entrada": entrada, "id_conversa": conversa["id_conversa"], "thread_id": conversa["thread_id"],
                               "id_usuario": u["id_usuario"], "id_colaborador": u["id_colaborador"], "nome": nome, "perfil": u["perfil"]},
                              _config(conversa["thread_id"]))
        _status_final(op, final)
        sub, botao = entrada.get("subtarefa"), entrada.get("botao")
        if sub and isinstance(final, dict) and final.get("tipo_rota") != "JA_ATENDIDO":
            multiplos.responder_bloco(conversa["id_conversa"], sub, botao)  # só o bloco respondido avança
    return conversa


def _rastrear(nome: str, thread_id: str, entrada: dict):
    return obs.operacao(nome, tipo="chain", entrada=entrada, metrica="a0.grafo_conversa",
                        sessao=obs.pseudonimo(thread_id), nome_trace="sinergia.conversa")


def _status_final(op, final) -> None:
    """Resumo técnico do fim da execução (rota, ação, despacho, estado do caso) para a trace."""
    if not isinstance(final, dict):
        return
    despacho, resumo = final.get("despacho") or {}, final.get("resumo") or {}
    op.registrar({"tipo_rota": final.get("tipo_rota"), "acao": final.get("acao"), "status": despacho.get("status"),
                  "destino": despacho.get("destino"), "estado": resumo.get("estado"),
                  "interrompido": bool(final.get("__interrupt__"))},
                 resultado="aguardando" if final.get("__interrupt__") else None)


def esperados(thread_id: str) -> list[str]:
    """ids das tarefas que o grafo desta conversa está esperando (uma, ou várias numa mensagem com vários pedidos)."""
    if _grafo is None:
        return []
    st = _grafo.get_state(_config(thread_id))
    if "aguardar_resultado" in (st.next or ()):
        return [x for x in [(st.values.get("despacho") or {}).get("id_mensagem")] if x]
    if "aguardar_subtarefas" in (st.next or ()):
        return multiplos.ids_aguardando(st.values)
    return []


def esperando(thread_id: str) -> str | None:
    """id da (primeira) tarefa que o grafo desta conversa está esperando (ou None)."""
    return next(iter(esperados(thread_id)), None)


def retomar_se_esperando(thread_id: str, id_mensagem: str, resultado: dict) -> bool:
    with _trava(thread_id):
        if id_mensagem not in esperados(thread_id):
            return False
        with _rastrear("A0 · retomada do grafo", thread_id, {"expirada": bool(resultado.get("expirada"))}) as op:
            _status_final(op, _grafo.invoke(Command(resume=resultado), _config(thread_id)))
        return True


def aplicar_fora_do_grafo(t: dict, resultado: dict) -> None:
    """O grafo já seguiu (a pessoa mandou outra mensagem): aplica e mostra o resultado na conversa mesmo assim."""
    conv = mensagens.por_thread(t["thread_id"])
    if not conv:
        processador.aplicar(t, resultado)
        return
    if conv["tipo"] == "RH":  # chat de dados do RH: tabela, alertas ou texto
        from ..chat_rh import servico as chat_rh

        processador.aplicar(t, resultado, chat={"id_conversa": conv["id_conversa"], "perfil": "RH"})
        mensagens.concluir_espera(conv["id_conversa"], str(t["id_mensagem"]), f"Resposta do {t['destino']} recebida.")
        chat_rh.publicar_resultado(conv["id_conversa"], t["acao"], resultado, {"agentes": [
            {"agente": t["destino"], "acao": t["acao"], "modo": "ASSINCRONO", "status": "RESPONDIDA", "id_tarefa": str(t["id_mensagem"])}]})
        return
    ctx = (t.get("tarefa") or {}).get("contexto") or {}
    resumo = processador.aplicar(t, resultado, chat={"id_conversa": conv["id_conversa"], "id_colaborador": ctx.get("id_colaborador"),
                                                     "perfil": ctx.get("perfil")})
    mensagens.concluir_espera(conv["id_conversa"], str(t["id_mensagem"]), f"Resposta do {t['destino']} recebida.")
    multiplos.resolver_fora_do_grafo(conv["id_conversa"], str(t["id_mensagem"]), f"A resposta do {NOME_AGENTE.get(t['destino'], t['destino'])} "
                                     "chegou depois e está logo abaixo.")
    publicar_resultado(conv["id_conversa"], t["acao"], resultado, resumo, t.get("id_caso"), {"agentes": [
        {"agente": t["destino"], "acao": t["acao"], "modo": "ASSINCRONO", "status": "RESPONDIDA", "id_tarefa": str(t["id_mensagem"])}]})


def avisar_expirada(t: dict) -> None:
    if not retomar_se_esperando(t["thread_id"], str(t["id_mensagem"]), {"expirada": True, "em_resposta_a": str(t["id_mensagem"])}):
        conv = mensagens.por_thread(t["thread_id"])
        if conv:
            mensagens.concluir_espera(conv["id_conversa"], str(t["id_mensagem"]), f"O {t['destino']} não respondeu a tempo.")
            multiplos.resolver_fora_do_grafo(conv["id_conversa"], str(t["id_mensagem"]), f"O {t['destino']} não respondeu a tempo. "
                                             "Tente de novo mais tarde.")
            mensagens.publicar(conv["id_conversa"], "A0", f"O {t['destino']} não respondeu a tempo. Tente de novo mais tarde.",
                               id_caso=t.get("id_caso"))
