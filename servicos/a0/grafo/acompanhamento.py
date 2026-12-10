"""Acompanhamento (A3) na conversa: nó do grafo, entrega do resultado do teste e a sua exibição.

O resultado nunca é gravado pelo A0: a conversa guarda só MARCADOR, e `mostrar_resultados()` busca o texto no A3
na hora de exibir. Assim, histórico do LLM, checkpoint, tráfego e traces ficam sem a classificação.
Tabelas: orquestracao.mensagem, conversa; cadastro.usuario (lê).
"""

from __future__ import annotations

import logging
import re
import uuid

from sinergia_comum import tempo
from sqlalchemy.exc import IntegrityError

from .. import bd, llm
from ..agentes import a3, cliente
from ..roteamento import acompanhamento as rot
from . import mensagens

log = logging.getLogger("a0.acompanhamento")
MARCADOR = "[resultado do teste enviado ao colaborador]"
ACOLHIMENTO = "Sinto muito que as coisas estejam pesando assim. Obrigado por me contar."
INDISPONIVEL = "O acompanhamento está indisponível agora. Se preferir, posso abrir uma conversa com o RH."
BOTOES_RH = [{"botao": "rh_sim", "rotulo": "Sim, abrir conversa"}, {"botao": "rh_nao", "rotulo": "Agora não"}]
OPCOES = [{"botao": "a3:contato", "rotulo": "Conversar com alguém"}, {"botao": "a3:psicologo", "rotulo": "Falar com um psicólogo"}]


# ------------------------------------------------------------------ classificação
def rotear(s: dict) -> dict | None:
    """Saída do nó `classificar` quando a mensagem é do acompanhamento; None segue o roteamento de sempre."""
    e = s["entrada"]
    botao = e.get("botao") or ""
    if e.get("id_arquivo") or (botao and not botao.startswith("a3:")):
        return None
    entregues = entregar_pendentes(s["id_usuario"], s["id_colaborador"])
    if botao:
        d = rot.do_botao(botao)
    else:
        d = rot.detectar(s["texto"], tempo.hoje(), oferta_aberta=bool(entregues) or oferta_aberta(s["id_usuario"]),
                         esperando_data=s.get("a3_esperando"))
    if d.tipo is None:
        return None
    rota = {"como": d.como, "motivo": d.motivo, "usou_llm": d.como == "llm"}
    if d.tipo == "SENSIVEL":
        return {"tipo_rota": "SENSIVEL", "rota": rota}
    if entregues:  # o resultado acabou de aparecer: não repete
        d.itens = [i for i in d.itens if i["intencao"] not in ("teste_preenchido", "recusa_teste")]
    itens = [{**i, "id_evento": str(uuid.uuid4())} for i in d.itens]
    return {"tipo_rota": "A3" if d.tipo == "A3" else "A3_ESCLARECER", "rota": rota, "a3_itens": itens, "assunto_escolhido": None}


# ------------------------------------------------------------------ nó do grafo
def acompanhar(s: dict) -> dict:
    conv, rastro = s["id_conversa"], {"rota": s.get("rota"), "agentes": []}
    if s["tipo_rota"] == "A3_ESCLARECER":
        mensagens.publicar(conv, "A0", "Você retomou suas atividades depois de um afastamento ou apenas chegou do trabalho hoje?", "BOTOES",
                           {"botoes": [{"botao": "a3:esclarece:afastamento", "rotulo": "Voltei de um afastamento"},
                                       {"botao": "a3:nao", "rotulo": "Só cheguei do trabalho"}]}, rastro=rastro)
        return {}
    saida: dict = {}
    itens = s.get("a3_itens") or []
    if not itens and (s["entrada"].get("botao") or ""):
        mensagens.publicar(conv, "A0", "Tudo bem! Posso ajudar em mais alguma coisa?", "BOTOES", {"menu": True}, rastro=rastro)
    for i in itens:
        saida.update(_tratar(s, i, rastro))
    return saida


def _tratar(s: dict, item: dict, rastro: dict) -> dict:
    conv, intencao = s["id_conversa"], item["intencao"]
    if intencao == "recusa_teste":
        mensagens.publicar(conv, "A0", "Tudo bem, sem problema. Se quiser, você pode conversar com alguém da equipe ou pedir uma "
                           "conversa com um psicólogo ocupacional.", "BOTOES", {"botoes": OPCOES}, rastro=rastro)
        return {}
    if intencao.startswith("outra_data_"):
        mensagens.publicar(conv, "A0", "Sem problema. Qual é a data certa? Pode escrever, por exemplo, \"dia 15\".", rastro=rastro)
        return {"a3_pendente": intencao.rsplit("_", 1)[1]}
    if intencao == "novo_teste":
        acolhida, intencao = "", "estresse_relatado"
    else:
        acolhida = _acolher(s) if intencao == "estresse_relatado" else ""
    d = cliente.despachar("a3.acompanhar", contexto={"id_colaborador": s["id_colaborador"], "perfil": s["perfil"], "canal": "portal"},
                          payload={"id_evento": item["id_evento"], "intencao": intencao, "id_colaborador": s["id_colaborador"],
                                   "id_conversa": conv, "ocorrido_em": tempo.iso(tempo.agora()),
                                   "dados": {k: v for k, v in item["dados"].items() if v is not None}},
                          thread_id=s["thread_id"])
    rastro["agentes"].append({"agente": d.destino, "acao": d.acao, "modo": d.modo, "status": d.status, "duracao_ms": d.duracao_ms,
                              "id_tarefa": d.id_mensagem})
    corpo = (d.resultado or {}).get("payload") or {}
    acoes = corpo.get("acoes") or []
    if not d.ok or not acoes:
        mensagens.publicar(conv, "A0", "\n\n".join(x for x in (acolhida, INDISPONIVEL) if x), "BOTOES", {"botoes": BOTOES_RH}, rastro=rastro)
        return {"pendente_rh": "Quero conversar com alguém"}
    saida: dict = {}
    for a in acoes:
        if a["tipo"] == "mostrar_resultado":
            try:
                publicar_resultado(a["id_oferta"], s["id_colaborador"], conv, repetir=True)
            except (a3.A3Indisponivel, a3.A3Recusou):
                mensagens.publicar(conv, "A0", INDISPONIVEL, "BOTOES", {"botoes": BOTOES_RH}, rastro=rastro)
                saida["pendente_rh"] = "Quero conversar com alguém"
            continue
        dados: dict = {"botoes": a.get("opcoes") or []}
        if a["tipo"] == "abrir_formulario":
            dados |= {"a3": "oferta", "id_oferta": a["id_oferta"], "link_teste": {"url": a["url"], "rotulo": a["rotulo"]}}
        texto = "\n\n".join(x for x in (acolhida, a.get("texto")) if x)
        mensagens.publicar(conv, "A0", texto, "BOTOES" if dados["botoes"] else "TEXTO", dados, rastro=rastro)
    _cuidar_saidas()
    if saida:
        return saida
    if acoes[0].get("modelo_mensagem") == "retorno_pedir_data":
        return {"a3_pendente": "previsto"}
    if acoes[0].get("modelo_mensagem") == "retorno_data_invalida":
        return {"a3_pendente": intencao.removeprefix("retorno_")}
    return {}


def _acolher(s: dict) -> str:
    """Uma ou duas frases do LLM; sem LLM (ou se ele sair da linha), o texto fixo."""
    anteriores = bd.linhas("""SELECT conteudo FROM orquestracao.mensagem WHERE id_conversa = :c AND autor = 'PESSOA' AND tipo = 'TEXTO'
                              ORDER BY id_mensagem DESC LIMIT 3""", c=s["id_conversa"])
    ja_fez = bd.valor("SELECT 1 FROM orquestracao.mensagem WHERE id_conversa = :c AND conteudo = :m LIMIT 1", c=s["id_conversa"], m=MARCADOR)
    historico = [m["conteudo"] for m in reversed(anteriores[1:]) if "consulta" not in m["conteudo"].lower()]
    try:
        texto = llm.acolher(s["texto"], ([MARCADOR] if ja_fez else []) + historico)
    except llm.LLMIndisponivel:
        texto = None
    if not texto or len(texto) > 320 or re.search(r"https?:|www\.|@|\d{3}|diagn[oó]stic|burnout|transtorno|depress|ansiedade", texto, re.I):
        return ACOLHIMENTO
    return texto


# ------------------------------------------------------------------ resultado do teste
def _ofertas(id_usuario: int) -> list[dict]:
    return bd.linhas("""SELECT m.dados ->> 'id_oferta' AS id_oferta FROM orquestracao.mensagem m JOIN orquestracao.conversa v USING (id_conversa)
                        WHERE v.id_usuario = :u AND m.dados ->> 'a3' = 'oferta' AND NOT EXISTS (
                          SELECT 1 FROM orquestracao.mensagem r WHERE r.dados ->> 'a3' = 'resultado'
                            AND r.dados ->> 'id_oferta' = m.dados ->> 'id_oferta') LIMIT 1""", u=id_usuario)


def oferta_aberta(id_usuario: int) -> bool:
    return bool(_ofertas(id_usuario))


def entregar_pendentes(id_usuario: int, id_colaborador: int | None) -> int:
    """A pessoa voltou ao chat: mostra o resultado que estiver pronto. Devolve quantos apareceram agora."""
    if not id_colaborador or not oferta_aberta(id_usuario):
        return 0
    try:
        prontas = a3.pedir("/ofertas/concluidas", {"id_colaborador": id_colaborador})
        conv = mensagens.conversa_ativa(id_usuario)["id_conversa"]
        return sum(publicar_resultado(o["id_oferta"], id_colaborador, conv) for o in prontas)
    except (a3.A3Indisponivel, a3.A3Recusou) as exc:
        log.warning("resultado do teste ainda não disponível: %s", exc)
        return 0


def publicar_resultado(id_oferta: int, id_colaborador: int, id_conversa: int, *, repetir: bool = False) -> bool:
    """Grava o marcador (uma vez por oferta) e avisa o A3, que registra o encaminhamento. `repetir`: a pessoa pediu de novo."""
    # Primeiro o A3 (idempotente): se falhar, nada aparece e a próxima visita ao chat tenta de novo.
    a3.pedir(f"/ofertas/{id_oferta}/resultado?enviar=true", {"id_colaborador": id_colaborador})
    dados = {"a3": "resultado", "id_oferta": id_oferta}
    novo = True
    try:
        mensagens.publicar(id_conversa, "A0", MARCADOR, "BOTOES", dados)
    except IntegrityError:
        novo = False
        if repetir:
            mensagens.publicar(id_conversa, "A0", MARCADOR, "BOTOES", dados | {"reenvio": True})
    _cuidar_saidas()
    return novo


def mostrar_resultados(msgs: list[dict], id_usuario: int) -> list[dict]:
    """Troca o marcador pelo texto aprovado, só na exibição para a própria pessoa."""
    alvo = [m for m in msgs if (m.get("dados") or {}).get("a3") == "resultado"]
    if not alvo:
        return msgs
    idc = bd.valor("SELECT id_colaborador FROM cadastro.usuario WHERE id_usuario = :u", u=id_usuario)
    for m in alvo:
        try:
            r = a3.pedir(f"/ofertas/{m['dados']['id_oferta']}/resultado", {"id_colaborador": idc})
            m["conteudo"], m["dados"] = r["texto"], {**m["dados"], "botoes": r["botoes"]}
        except (a3.A3Indisponivel, a3.A3Recusou):
            m["conteudo"] = "Não consegui carregar o resultado agora. Recarregue a página em alguns minutos."
    return msgs


def _cuidar_saidas() -> None:
    from .. import fundo
    from ..entrega import acompanhamento as saidas

    fundo.enviar(saidas.processar)
