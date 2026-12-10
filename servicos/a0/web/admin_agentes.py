"""Painel do admin: agentes (cadastro, aprovação, conexão, teste), tráfego entre agentes e saúde do sistema.

Tráfego também em leitura para o RH. Tabelas: configuracao.agente, codigo_registro, orquestracao.tarefa_agente.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sinergia_comum.config import carregar
from sinergia_contratos import ACOES

from .. import bd, llm
from ..agentes import cadastro, cliente
from ..autenticacao.permissoes import csrf, exigir
from ..entrega import email as smtp
from .visual import pagina, parcial

rotas = APIRouter(dependencies=[Depends(csrf)])
ADMIN = exigir("ADMIN")
LEITURA_TRAFEGO = exigir("ADMIN", "RH")


def _aviso(tipo: str, texto: str) -> dict:
    return {"HX-Trigger": json.dumps({"aviso": {"tipo": tipo, "texto": texto}})}


# ------------------------------------------------------------------ agentes
@rotas.get("/admin/agentes")
def tela_agentes(request: Request, u: dict = Depends(ADMIN)):
    return pagina(request, "paginas/admin_agentes.html", {"agentes": cadastro.listar(), "acoes": ACOES, "codigo_novo": None})


def _cartao(request: Request, agente: str, headers: dict | None = None, extra: dict | None = None):
    return parcial(request, "parciais/agente_cartao.html", {"a": cadastro.obter(agente), "acoes": ACOES, **(extra or {})},
                   headers=headers)


@rotas.get("/admin/agentes/{agente}/cartao")
def cartao_agente(request: Request, agente: str, u: dict = Depends(ADMIN)):
    return _cartao(request, agente)


@rotas.post("/admin/agentes/{agente}/aprovar")
def aprovar(request: Request, agente: str, u: dict = Depends(ADMIN)):
    try:
        cadastro.aprovar(agente, u["login"])
        return _cartao(request, agente, _aviso("ok", f"{agente} aprovado."))
    except cadastro.CadastroRecusado as exc:
        return _cartao(request, agente, _aviso("erro", str(exc)))


@rotas.post("/admin/agentes/{agente}/desativar")
def desativar(request: Request, agente: str, u: dict = Depends(ADMIN)):
    cadastro.desativar(agente, u["login"])
    return _cartao(request, agente, _aviso("info", f"{agente} desativado."))


@rotas.post("/admin/agentes/{agente}/reativar")
def reativar(request: Request, agente: str, u: dict = Depends(ADMIN)):
    cadastro.reativar(agente, u["login"])
    return _cartao(request, agente, _aviso("info", f"{agente} voltou para aguardando aprovação."))


@rotas.post("/admin/agentes/{agente}/editar")
def editar(request: Request, agente: str, modo: str = Form(...), esquema: str = Form(...), host: str = Form(...),
           porta: int = Form(...), tempo_limite_s: int = Form(...), tempo_limite_assincrono_min: int = Form(...),
           tentativas: int = Form(...), verificar_certificado: bool = Form(False), caminho_certificado: str = Form(""),
           u: dict = Depends(ADMIN)):
    if esquema not in ("http", "https") or modo not in ("DOCKER_LOCAL", "REDE") or not (1 <= porta <= 65535):
        return _cartao(request, agente, _aviso("erro", "Dados de conexão inválidos."))
    cadastro.editar(agente, {"modo": modo, "esquema": esquema, "host": host.strip(), "porta": porta,
                             "tempo_limite_s": max(1, tempo_limite_s), "tempo_limite_assincrono_min": max(1, tempo_limite_assincrono_min),
                             "tentativas": max(0, min(5, tentativas)), "verificar_certificado": verificar_certificado,
                             "caminho_certificado": caminho_certificado.strip() or None}, u["login"])
    return _cartao(request, agente, _aviso("ok", f"Conexão do {agente} salva."))


@rotas.post("/admin/agentes/{agente}/testar")
def testar(request: Request, agente: str, u: dict = Depends(ADMIN)):
    r = cliente.testar_conexao(agente)
    return _cartao(request, agente, _aviso("ok" if r["ok"] else "erro", r["mensagem"]), {"teste": r})


@rotas.post("/admin/agentes/{agente}/tarefa-teste")
def tarefa_teste(request: Request, agente: str, acao: str = Form(...), u: dict = Depends(ADMIN)):
    if acao not in ACOES or ACOES[acao][0] != agente:
        raise HTTPException(400, "Ação inválida para este agente.")
    d = cliente.despachar(acao, contexto={"id_colaborador": None, "perfil": "ADMIN", "canal": "painel"},
                          payload=ACOES[acao][2], thread_id=f"teste:{u['login']}", teste=True)
    msg = {"RESPONDIDA": ("ok", f"RESULTADO síncrono em {d.duracao_ms} ms ({(d.resultado or {}).get('status')})."),
           "AGUARDANDO": ("info", f"O {agente} respondeu 202: responda no console dele (modo manual)."),
           "ERRO": ("erro", d.erro or "erro")}[d.status]
    return _cartao(request, agente, _aviso(*msg))


@rotas.post("/admin/agentes/codigo")
def gerar_codigo(request: Request, agente: str = Form(""), validade_h: int = Form(24), u: dict = Depends(ADMIN)):
    codigo = cadastro.gerar_codigo(u["login"], agente or None, max(1, min(720, validade_h)))
    return parcial(request, "parciais/codigo_registro.html", {"codigo": codigo, "agente": agente, "validade_h": validade_h})


# ------------------------------------------------------------------ tráfego
FILTROS_TRAFEGO = ("destino", "acao", "status", "id_caso")


def _consulta_trafego(f: dict, limite: int = 100) -> list[dict]:
    where, p = [], {"lim": limite}
    if f.get("destino"):
        where.append("destino = :destino")
        p["destino"] = f["destino"]
    if f.get("acao"):
        where.append("acao = :acao")
        p["acao"] = f["acao"]
    if f.get("status"):
        where.append("status = :status")
        p["status"] = f["status"]
    if str(f.get("id_caso") or "").isdigit():
        where.append("id_caso = :id_caso")
        p["id_caso"] = int(f["id_caso"])
    sql = f"""SELECT id_tarefa_agente, id_mensagem, acao, destino, id_caso, modo, status, enviada_em, respondida_em, duracao_ms, erro,
                     resultado ->> 'status' AS status_resultado, thread_id
              FROM orquestracao.tarefa_agente {'WHERE ' + ' AND '.join(where) if where else ''}
              ORDER BY enviada_em DESC, id_tarefa_agente DESC LIMIT :lim"""
    return bd.linhas(sql, **p)


@rotas.get("/admin/trafego")
def tela_trafego(request: Request, u: dict = Depends(LEITURA_TRAFEGO)):
    f = {k: request.query_params.get(k, "") for k in FILTROS_TRAFEGO}
    abrir = request.query_params.get("abrir")
    if request.query_params.get("mensagem"):  # link do rastro do chat (id_mensagem da TAREFA)
        abrir = bd.valor("SELECT id_tarefa_agente FROM orquestracao.tarefa_agente WHERE id_mensagem::text = :m",
                         m=request.query_params["mensagem"])
    return pagina(request, "paginas/trafego.html", {"filtros": f, "linhas": _consulta_trafego(f), "acoes": sorted(ACOES),
                                                     "selecionada": abrir})


@rotas.get("/admin/trafego/lista")
def lista_trafego(request: Request, u: dict = Depends(LEITURA_TRAFEGO)):
    f = {k: request.query_params.get(k, "") for k in FILTROS_TRAFEGO}
    return parcial(request, "parciais/trafego_lista.html", {"linhas": _consulta_trafego(f)})


@rotas.get("/admin/trafego/{id_tarefa}")
def detalhe_trafego(request: Request, id_tarefa: int, u: dict = Depends(LEITURA_TRAFEGO)):
    t = bd.linha("SELECT * FROM orquestracao.tarefa_agente WHERE id_tarefa_agente = :i", i=id_tarefa)
    if not t:
        raise HTTPException(404, "Tarefa não encontrada.")
    if t["acao"] == "a3.acompanhar":  # saúde do colaborador: nem RH nem admin veem o conteúdo
        for k in ("tarefa", "resultado"):
            if t[k]:
                t[k] = {**t[k], "payload": {"oculto": "conteúdo reservado do acompanhamento"}}
                if "contexto" in t[k]:
                    t[k]["contexto"] = {**t[k]["contexto"], "id_colaborador": None}
    return parcial(request, "parciais/trafego_detalhe.html", {"t": t})


# ------------------------------------------------------------------ saúde
def verificar_saude() -> list[dict]:
    itens = []
    try:
        versao = bd.valor("SELECT version()")
        migr = bd.valor("SELECT count(*) FROM public.migracao_aplicada")
        itens.append({"nome": "Banco de dados", "ok": True, "detalhe": f"{versao.split(',')[0]} · {migr} migrações"})
    except Exception as exc:  # noqa: BLE001
        itens.append({"nome": "Banco de dados", "ok": False, "detalhe": str(exc)[:200]})
    for a in cadastro.listar():
        if a["situacao"] != "APROVADO":
            itens.append({"nome": a["nome"], "ok": False, "detalhe": f"situação: {a['situacao'].lower().replace('_', ' ')}"})
            continue
        r = cliente.testar_conexao(a["agente"])
        itens.append({"nome": a["nome"], "ok": r["ok"] and a["online"],
                      "detalhe": r["mensagem"] + ("" if a["online"] else " · sem sinal de vida recente")})
    ok, msg = smtp.testar()
    itens.append({"nome": "E-mail (Mailpit)", "ok": ok, "detalhe": msg})
    st = llm.estado()
    itens.append({"nome": "LLM (Groq)", "ok": not st["falso"], "aviso": st["falso"],
                  "detalhe": f"modo falso: {st['motivo']}" if st["falso"] else f"modelos {st['modelo_rapido']} / {st['modelo_principal']}"})
    fila = bd.linha("""SELECT count(*) FILTER (WHERE status = 'AGUARDANDO') AS aguardando,
                              count(*) FILTER (WHERE status = 'ERRO' AND enviada_em > now() - interval '1 day') AS erros
                       FROM orquestracao.tarefa_agente""")
    itens.append({"nome": "Tarefas dos agentes", "ok": True, "detalhe": f"{fila['aguardando']} aguardando · {fila['erros']} erro(s) nas últimas 24 h"})
    em = bd.valor("SELECT count(*) FROM orquestracao.entrega WHERE status = 'ERRO'")
    itens.append({"nome": "Entregas", "ok": em == 0, "aviso": em > 0, "detalhe": f"{em} entrega(s) com erro"})
    return itens


@rotas.get("/admin/monitoramento")
def tela_monitoramento(request: Request, u: dict = Depends(ADMIN)):
    return pagina(request, "paginas/monitoramento.html")


@rotas.get("/admin/saude")
def tela_saude(request: Request, u: dict = Depends(ADMIN)):
    return pagina(request, "paginas/saude.html", {"itens": verificar_saude(), "ambiente": carregar().ambiente,
                                                   "chamadas_llm": list(llm.CHAMADAS)[:15]})
