"""Portal do funcionário (pensado primeiro para o celular): início, chat, registrar ausência, meus atestados e
meus dados. As mensagens ficam em web/mensagens.py (compartilhadas com gestor, TST e auditor).

Tabelas: orquestracao.conversa/mensagem/caso/arquivo/verificacao_contato, cadastro.colaborador (só contato),
afastamento.atestado (histórico, leitura).
"""

from __future__ import annotations

import json
import secrets
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sinergia_comum import tempo
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as ArquivoRecebido

from .. import arquivos, auditoria, bd, modelos_mensagem, seguranca
from ..agentes import cliente
from ..autenticacao.permissoes import csrf, exigir
from ..casos import estados, processador
from ..entrega import email as smtp
from ..grafo import acompanhamento, mensagens
from ..grafo import conversa as grafo
from ..roteamento import assuntos
from .visual import com_aviso, pagina, parcial

rotas = APIRouter(dependencies=[Depends(csrf)])
FUNC = exigir("COLABORADOR")
TIPOS_AUSENCIA = [
    ("ATESTADO_MEDICO", "Atestado médico", "Consulta ou tratamento com médico."),
    ("ATESTADO_ODONTOLOGICO", "Atestado odontológico", "Dentista."),
    ("DECLARACAO_COMPARECIMENTO", "Declaração de comparecimento", "Ficou só parte do dia em consulta ou exame."),
    ("ACOMPANHAMENTO_FAMILIAR", "Acompanhamento familiar", "Acompanhou filho, cônjuge ou dependente."),
]


def _colaborador(u: dict) -> dict:
    return bd.linha("""SELECT c.*, s.nome AS setor, a.nome AS area, g.nome AS cargo FROM cadastro.colaborador c
                       JOIN cadastro.setor s USING (id_setor) JOIN cadastro.area a USING (id_area)
                       JOIN cadastro.cargo g USING (id_cargo) WHERE c.id_colaborador = :c""", c=u["id_colaborador"])


# ------------------------------------------------------------------ início
def tela_inicio(request: Request, u: dict):
    c = _colaborador(u)
    avisos = bd.linhas("""SELECT * FROM orquestracao.entrega WHERE destinatario = :u AND canal = 'PAINEL'
                          AND status IN ('ENTREGUE', 'ENVIADA', 'LIDA') ORDER BY entregue_em DESC NULLS LAST, id_entrega DESC LIMIT 5""",
                       u=u["id_usuario"])
    casos = bd.linhas("""SELECT * FROM orquestracao.caso WHERE id_colaborador = :c AND estado <> 'ENCERRADO'
                         ORDER BY aberto_em DESC LIMIT 3""", c=u["id_colaborador"])
    hora = tempo.agora().hour
    saudacao = "Bom dia" if hora < 12 else ("Boa tarde" if hora < 18 else "Boa noite")
    return pagina(request, "paginas/func_inicio.html", {"c": c, "avisos": avisos, "casos": casos, "saudacao": saudacao})


# ------------------------------------------------------------------ chat
@rotas.get("/chat")
def tela_chat(request: Request, u: dict = Depends(FUNC)):
    conv = mensagens.conversa_ativa(u["id_usuario"])
    acompanhamento.entregar_pendentes(u["id_usuario"], u["id_colaborador"])
    msgs = mensagens.ultimas(conv["id_conversa"])
    if not msgs:
        nome = (_colaborador(u)["nome"] or "").split()[0]
        mensagens.publicar(conv["id_conversa"], "A0", f"Olá, {nome}! Eu sou o SinergIA. Como posso ajudar?", "BOTOES", {"menu": True})
        msgs = mensagens.ultimas(conv["id_conversa"])
    acompanhamento.mostrar_resultados(msgs, u["id_usuario"])
    return pagina(request, "paginas/chat.html", _ctx_chat(conv, msgs))


def _ctx_chat(conv: dict, msgs: list[dict]) -> dict:
    ids = {m["id_caso"] for m in msgs if m["id_caso"]}
    estados_caso = {r["id_caso"]: r["estado"] for r in bd.linhas(
        "SELECT id_caso, estado FROM orquestracao.caso WHERE id_caso = ANY(:i)", i=list(ids))} if ids else {}
    ultimo_campos = max((m["id_mensagem"] for m in msgs if m["tipo"] == "CAMPOS" or _tem_campos(m)), default=None)
    return {"conversa": conv, "msgs": msgs, "estados_caso": estados_caso, "menu_assuntos": assuntos.menu(), "ultimo_campos": ultimo_campos,
            "depois": msgs[-1]["id_mensagem"] if msgs else 0, "tipos_ausencia": TIPOS_AUSENCIA,
            "esperando": esperando(msgs, estados_caso)}


def esperando(msgs: list[dict], estados_caso: dict) -> list[int]:
    """Mensagens que podem mudar sozinhas: 'aguardando o agente', campos lidos ainda sem conferência e a resposta
    única de vários pedidos com algum agente ainda respondendo."""
    return [m["id_mensagem"] for m in msgs if m["tipo"] == "AGUARDANDO"
            or ((m["tipo"] == "CAMPOS" or _tem_campos(m)) and estados_caso.get(m["id_caso"]) == "RECEBIDO")
            or (m["dados"] or {}).get("aguardando")]


def _tem_campos(m: dict) -> bool:
    """Resposta a vários pedidos com um bloco de dados lidos do documento (conferência do atestado)."""
    return any(x.get("campos") for x in (m["dados"] or {}).get("secoes") or [])


@rotas.get("/chat/novas")
def chat_novas(request: Request, depois: int = 0, esperando_ids: str = "", u: dict = Depends(FUNC)):
    conv = mensagens.conversa_ativa(u["id_usuario"])
    todas = mensagens.ultimas(conv["id_conversa"])
    ctx = _ctx_chat(conv, todas)
    ids_esperando = {int(x) for x in esperando_ids.split(",") if x.isdigit()}
    agora_esperando = set(esperando(todas, ctx["estados_caso"]))
    ctx["atualizar"] = [m for m in todas if m["id_mensagem"] in ids_esperando - agora_esperando and m["id_mensagem"] <= depois]
    ctx["msgs"] = acompanhamento.mostrar_resultados([m for m in todas if m["id_mensagem"] > depois], u["id_usuario"])
    ctx["depois"] = max(depois, todas[-1]["id_mensagem"] if todas else 0)
    return parcial(request, "parciais/chat_novas.html", ctx)


@rotas.post("/chat/mensagem")
async def chat_mensagem(request: Request, u: dict = Depends(FUNC)):
    form = await request.form()
    texto = str(form.get("texto") or "").strip()[:2000]
    botao = str(form.get("botao") or "")
    entrada: dict = {"texto": texto, "botao": botao or None, "rotulo": str(form.get("rotulo") or "") or None,
                     "subtarefa": str(form.get("subtarefa") or "")[:40] or None}  # botão de um bloco da resposta a vários pedidos
    arquivo = form.get("arquivo")
    if isinstance(arquivo, ArquivoRecebido) and arquivo.filename:
        a = arquivos.salvar(arquivo, u["id_usuario"])
        entrada.update(id_arquivo=a["id_arquivo"], nome_arquivo=a["nome_original"], mime=a["mime"])
    if botao == "confirmar_atestado":
        campos = {}
        for k in ("inicio", "dias", "data_emissao", "clinica"):
            v = str(form.get(f"campo_{k}") or "").strip()
            if v:
                campos[k] = int(v) if k == "dias" and v.isdigit() else v
        prof = {k: str(form.get(f"campo_prof_{k}") or "").strip() for k in ("nome", "conselho", "numero", "uf")}
        if any(prof.values()):
            campos["profissional"] = {k: v for k, v in prof.items() if v}
        if "inicio" in campos and "dias" in campos:
            try:
                campos["fim"] = (date.fromisoformat(campos["inicio"]) + timedelta(days=int(campos["dias"]) - 1)).isoformat()
            except ValueError:
                pass
        entrada["campos"] = campos
        entrada["rotulo"] = "Corrigi os dados" if campos else "Confirmo os dados"
    if not (texto or botao or entrada.get("id_arquivo")):
        return HTMLResponse("", status_code=204)
    await run_in_threadpool(grafo.conversar, u, entrada)
    return HTMLResponse("", headers={"HX-Trigger": "novas"})


@rotas.post("/chat/nova")
def chat_nova(u: dict = Depends(FUNC)):
    mensagens.nova_conversa(u["id_usuario"])
    return RedirectResponse("/chat", status_code=303)


@rotas.get("/chat/arquivo/{id_arquivo}")
def chat_arquivo(id_arquivo: int, u: dict = Depends(exigir("COLABORADOR", "RH"))):
    if u["perfil"] == "COLABORADOR":
        dono = bd.valor("SELECT enviado_por FROM orquestracao.arquivo WHERE id_arquivo = :i", i=id_arquivo)
        caso_dono = bd.valor("SELECT id_colaborador FROM orquestracao.caso WHERE id_arquivo = :i LIMIT 1", i=id_arquivo)
        if dono != u["id_usuario"] and caso_dono != u["id_colaborador"]:
            raise HTTPException(403, "Este arquivo não é seu.")
    return arquivos.servir(id_arquivo)


# ------------------------------------------------------------------ registrar ausência (formulário)
@rotas.get("/ausencia")
def tela_ausencia(request: Request, u: dict = Depends(FUNC)):
    return pagina(request, "paginas/ausencia.html", {"tipos": TIPOS_AUSENCIA, "hoje": tempo.hoje().isoformat(), "erro": None, "f": {}})


@rotas.post("/ausencia")
def registrar_ausencia(request: Request, tipo: str = Form(...), inicio: str = Form(...), dias: int = Form(...),
                       data_emissao: str = Form(""), prof_nome: str = Form(""), prof_conselho: str = Form("CRM"),
                       prof_numero: str = Form(""), prof_uf: str = Form("SP"), clinica: str = Form(""),
                       arquivo: UploadFile | None = File(None), u: dict = Depends(FUNC)):
    f = {"tipo": tipo, "inicio": inicio, "dias": dias, "data_emissao": data_emissao, "prof_nome": prof_nome,
         "prof_conselho": prof_conselho, "prof_numero": prof_numero, "prof_uf": prof_uf, "clinica": clinica}
    erro = None
    try:
        d_inicio = date.fromisoformat(inicio)
        d_emissao = date.fromisoformat(data_emissao) if data_emissao else d_inicio
    except ValueError:
        erro = "Informe as datas no formato dia/mês/ano."
    if not erro and tipo not in {t for t, _, _ in TIPOS_AUSENCIA}:
        erro = "Escolha o tipo da ausência."
    if not erro and not 1 <= dias <= 365:
        erro = "Os dias precisam estar entre 1 e 365."
    if not erro and abs((d_inicio - tempo.hoje()).days) > 400:
        erro = "A data de início está muito longe de hoje. Confira o ano."
    if erro:
        return pagina(request, "paginas/ausencia.html", {"tipos": TIPOS_AUSENCIA, "hoje": tempo.hoje().isoformat(), "erro": erro, "f": f},
                      status_code=400)
    arq = arquivos.salvar(arquivo, u["id_usuario"]) if arquivo is not None and arquivo.filename else None
    c = _colaborador(u)
    formulario = {"tipo": tipo, "inicio": d_inicio.isoformat(), "dias": dias, "data_emissao": d_emissao.isoformat(),
                  "profissional": {"nome": prof_nome.strip(), "conselho": prof_conselho, "numero": prof_numero.strip(),
                                   "uf": prof_uf.strip().upper()[:2]}, "clinica": clinica.strip()}
    registro = {"nome": c["nome"], "canal": "portal", "origem": "FORMULARIO", "aberto_por": "colaborador", "tipo_informado": tipo,
                "inicio_informado": formulario["inicio"], "dias_informados": dias}
    with bd.transacao() as con:
        id_caso = estados.abrir(con, u["id_colaborador"], "FORMULARIO", registro, id_arquivo=arq["id_arquivo"] if arq else None)
        bd.executar("UPDATE orquestracao.caso SET dados_atestado = CAST(:d AS jsonb) WHERE id_caso = :c", con,
                    d=json.dumps({**formulario, "fim": (d_inicio + timedelta(days=dias - 1)).isoformat()}), c=id_caso)
    payload = {"formulario": formulario, "arquivo": None}
    if arq:
        from ..api.agentes import link_arquivo

        payload["arquivo"] = {"url": link_arquivo(arq["id_arquivo"]), "mime": arq["mime"], "sha256": arq["sha256"]}
    d = cliente.despachar("a1.registrar_formulario", contexto={"id_colaborador": u["id_colaborador"], "perfil": "COLABORADOR"},
                          payload=payload, id_caso=id_caso, registro_inicial=registro)
    if d.status == "RESPONDIDA" and d.resultado:
        processador.aplicar(processador.tarefa(d.id_mensagem), d.resultado)
        texto = next((s["texto"] for s in d.resultado.get("saidas") or []), f"Caso {id_caso} registrado.")
        aviso = ("erro", d.resultado["erro"]["mensagem"]) if d.resultado["status"] == "ERRO" else ("ok", texto)
    elif d.status == "AGUARDANDO":
        aviso = ("info", f"Recebido (caso {id_caso})! O A1 está respondendo em modo manual; você recebe um aviso quando ele terminar.")
    else:
        aviso = ("erro", f"Seu registro ficou salvo (caso {id_caso}), mas o A1 está indisponível agora. Tente de novo mais tarde.")
    return com_aviso(RedirectResponse(f"/atestados#caso-{id_caso}", status_code=303), *aviso)


# ------------------------------------------------------------------ meus atestados
@rotas.get("/atestados")
def tela_atestados(request: Request, u: dict = Depends(FUNC)):
    casos = bd.linhas("""SELECT k.*, (SELECT ocorrido_em FROM orquestracao.caso_transicao t WHERE t.id_caso = k.id_caso
                         ORDER BY id_transicao DESC LIMIT 1) AS ultima_mudanca,
                         EXISTS (SELECT 1 FROM orquestracao.tarefa_agente t WHERE t.id_caso = k.id_caso AND t.status = 'AGUARDANDO') AS aguardando
                         FROM orquestracao.caso k WHERE id_colaborador = :c ORDER BY aberto_em DESC""", c=u["id_colaborador"])
    linhas = {c["id_caso"]: [] for c in casos}
    if linhas:
        for t in bd.linhas("""SELECT * FROM orquestracao.caso_transicao WHERE id_caso = ANY(:i) AND aceita ORDER BY ocorrido_em, id_transicao""",
                           i=list(linhas)):
            linhas[t["id_caso"]].append(t)
    historico = bd.linhas("""SELECT a.*, (b.id_atestado IS NOT NULL) AS original_entregue FROM afastamento.atestado a
                             LEFT JOIN afastamento.baixa_fisica b USING (id_atestado)
                             WHERE a.id_colaborador = :c AND a.origem_registro = 'CARGA' ORDER BY a.inicio DESC LIMIT 20""", c=u["id_colaborador"])
    return pagina(request, "paginas/atestados.html", {"casos": casos, "linhas": linhas, "historico": historico,
                                                       "tipos": {t: n for t, n, _ in TIPOS_AUSENCIA}})


# ------------------------------------------------------------------ meus dados
def _ctx_dados(u: dict, **extra) -> dict:
    c = _colaborador(u)
    pend = bd.linha("""SELECT * FROM orquestracao.verificacao_contato WHERE id_usuario = :u AND confirmado_em IS NULL
                       AND expira_em > now() ORDER BY id_verificacao DESC LIMIT 1""", u=u["id_usuario"])
    return {"c": c, "pendente": pend, **extra}


@rotas.get("/meus-dados")
def tela_dados(request: Request, u: dict = Depends(FUNC)):
    return pagina(request, "paginas/meus_dados.html", _ctx_dados(u))


@rotas.post("/meus-dados/contato")
def salvar_contato(request: Request, telefone: str = Form(""), preferencia_aviso: str = Form("PAINEL"), u: dict = Depends(FUNC)):
    if preferencia_aviso not in ("PAINEL", "PAINEL_EMAIL"):
        raise HTTPException(400, "Preferência inválida.")
    tel = "".join(ch for ch in telefone if ch.isdigit() or ch in "()+- ").strip()[:20]
    antes = bd.linha("SELECT telefone, preferencia_aviso FROM cadastro.colaborador WHERE id_colaborador = :c", c=u["id_colaborador"])
    bd.executar("UPDATE cadastro.colaborador SET telefone = :t, preferencia_aviso = :p WHERE id_colaborador = :c",
                t=tel or None, p=preferencia_aviso, c=u["id_colaborador"])
    auditoria.acesso("CONTATO_ALTERADO", id_usuario=u["id_usuario"], login=u["login"],
                     detalhe={"antes": antes, "depois": {"telefone": tel, "preferencia_aviso": preferencia_aviso}})
    return parcial(request, "parciais/dados_contato.html", _ctx_dados(u),
                   headers={"HX-Trigger": json.dumps({"aviso": {"tipo": "ok", "texto": "Contato salvo."}})})


@rotas.post("/meus-dados/email")
def pedir_troca_email(request: Request, email_novo: str = Form(...), u: dict = Depends(FUNC)):
    email_novo = email_novo.strip().lower()
    if "@" not in email_novo or "." not in email_novo.split("@")[-1] or len(email_novo) > 120:
        return parcial(request, "parciais/dados_email.html", _ctx_dados(u, erro_email="E-mail inválido."))
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    bd.executar("""INSERT INTO orquestracao.verificacao_contato (id_usuario, email_novo, codigo_hash, expira_em)
                   VALUES (:u, :e, :h, now() + interval '30 minutes')""", u=u["id_usuario"], e=email_novo,
                h=seguranca.sha256(f"{u['id_usuario']}:{codigo}"))
    titulo, texto = modelos_mensagem.texto("email_confirmacao_codigo", codigo=codigo)
    try:
        smtp.enviar(email_novo, titulo, texto)
    except OSError:
        return parcial(request, "parciais/dados_email.html", _ctx_dados(u, erro_email="Não foi possível enviar o código agora. Tente de novo."))
    auditoria.acesso("EMAIL_CODIGO_ENVIADO", id_usuario=u["id_usuario"], login=u["login"], detalhe={"email_novo": email_novo})
    return parcial(request, "parciais/dados_email.html", _ctx_dados(u),
                   headers={"HX-Trigger": json.dumps({"aviso": {"tipo": "info", "texto": f"Enviamos um código para {email_novo}."}})})


@rotas.post("/meus-dados/email/confirmar")
def confirmar_email(request: Request, codigo: str = Form(...), u: dict = Depends(FUNC)):
    v = bd.linha("""SELECT * FROM orquestracao.verificacao_contato WHERE id_usuario = :u AND confirmado_em IS NULL
                    AND expira_em > now() ORDER BY id_verificacao DESC LIMIT 1""", u=u["id_usuario"])
    if not v:
        return parcial(request, "parciais/dados_email.html", _ctx_dados(u, erro_email="O código venceu. Peça um novo."))
    if v["tentativas"] >= 5:
        return parcial(request, "parciais/dados_email.html", _ctx_dados(u, erro_email="Muitas tentativas. Peça um código novo."))
    if seguranca.sha256(f"{u['id_usuario']}:{codigo.strip()}") != v["codigo_hash"]:
        bd.executar("UPDATE orquestracao.verificacao_contato SET tentativas = tentativas + 1 WHERE id_verificacao = :i", i=v["id_verificacao"])
        return parcial(request, "parciais/dados_email.html", _ctx_dados(u, erro_email="Código errado."))
    c = _colaborador(u)
    antigo = c["email"]
    with bd.transacao() as con:
        bd.executar("UPDATE orquestracao.verificacao_contato SET confirmado_em = now() WHERE id_verificacao = :i", con, i=v["id_verificacao"])
        bd.executar("UPDATE cadastro.colaborador SET email = :e, email_confirmado_em = now() WHERE id_colaborador = :c", con,
                    e=v["email_novo"], c=u["id_colaborador"])
        auditoria.acesso("EMAIL_ALTERADO", id_usuario=u["id_usuario"], login=u["login"], detalhe={"antes": antigo, "depois": v["email_novo"]},
                         con=con)
    if antigo:
        titulo, texto = modelos_mensagem.texto("email_alterado", nome=c["nome"].split()[0], email=v["email_novo"],
                                               data=tempo.agora().strftime("%d/%m/%Y %H:%M"))
        try:
            smtp.enviar(antigo, titulo, texto)
        except OSError:
            pass
    return parcial(request, "parciais/dados_email.html", _ctx_dados(u),
                   headers={"HX-Trigger": json.dumps({"aviso": {"tipo": "ok", "texto": "E-mail confirmado e alterado."}})})


@rotas.post("/meus-dados/pedir-rh")
def pedir_ao_rh(request: Request, campo: str = Form(...), texto: str = Form(""), u: dict = Depends(FUNC)):
    with bd.transacao() as con:
        idch = bd.valor("""INSERT INTO orquestracao.conversa_humana (id_solicitante, assunto, origem, lida_rh)
                           VALUES (:u, :a, 'PESSOA', false) RETURNING id_conversa_humana""", con, u=u["id_usuario"],
                        a=f"Correção de dados cadastrais: {campo[:40]}")
        bd.executar("INSERT INTO orquestracao.mensagem_humana (id_conversa_humana, id_autor, do_rh, texto) VALUES (:i, :u, false, :t)",
                    con, i=idch, u=u["id_usuario"], t=f"Peço a correção de \"{campo}\". {texto.strip()}".strip())
    return com_aviso(RedirectResponse(f"/mensagens?conversa={idch}", status_code=303), "ok", f"Pedido enviado ao RH (conversa nº {idch}).")
