"""Templates Jinja2 do A0: filtros, menu por perfil e a função `pagina()` que monta o contexto comum.

Quem chama: todas as rotas de páginas (web/*.py).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import Request
from fastapi.templating import Jinja2Templates
from sinergia_comum.json_html import json_colorido
from sinergia_comum.tempo import FUSO

from .. import bd

BASE = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=BASE / "templates")

MENU = {
    "COLABORADOR": [("Início", "/", "casa"), ("Conversar", "/chat", "chat"), ("Registrar ausência", "/ausencia", "arquivo_mais"),
                    ("Meus atestados", "/atestados", "prancheta"), ("Mensagens", "/mensagens", "caixa"),
                    ("Meus dados", "/meus-dados", "usuario")],
    "RH": [("Início", "/rh", "casa"), ("Fila de validação", "/rh/fila", "prancheta"), ("Casos", "/rh/casos", "lista"),
           ("Alertas", "/rh/alertas", "alerta"), ("Chat de dados", "/rh/chat", "chat"), ("Mensagens", "/rh/mensagens", "caixa"), ("Acompanhamento", "/acompanhamento", "coracao"),
           ("Médicos e clínicas", "/rh/referencias", "estetoscopio"), ("Modelos de mensagem", "/rh/modelos", "texto"),
           ("Colaboradores", "/rh/colaboradores", "usuarios"), ("Dashboard", "/dashboard", "grafico"),
           ("Tráfego entre agentes", "/admin/trafego", "atividade")],
    "GESTOR": [("Dashboard", "/dashboard", "grafico"), ("Mensagens ao RH", "/mensagens", "caixa")],
    "TST": [("Dashboard", "/dashboard", "grafico"), ("Acompanhamento", "/acompanhamento", "coracao"), ("Mensagens ao RH", "/mensagens", "caixa")],
    "AUDITOR": [("Dashboard", "/dashboard", "grafico"), ("Mensagens ao RH", "/mensagens", "caixa")],
    "ADMIN": [("Usuários", "/admin/usuarios", "usuarios"), ("Assuntos", "/admin/assuntos", "lista"),
              ("Agentes", "/admin/agentes", "robo"), ("Tráfego entre agentes", "/admin/trafego", "atividade"),
              ("Proteção de dados", "/admin/protecao", "escudo"),
              ("Integrações", "/admin/integracoes", "tomada"), ("Parâmetros", "/admin/parametros", "ajustes"),
              ("Agendamentos", "/admin/agendamentos", "relogio"), ("Saúde do sistema", "/admin/saude", "coracao"),
              ("Monitoramento", "/admin/monitoramento", "grafico"),
              ("Histórico de alterações", "/admin/historico", "historico"), ("Restaurar demonstração", "/admin/restaurar", "restaurar")],
}
PERFIL_NOME = {"COLABORADOR": "Funcionário", "RH": "RH", "GESTOR": "Gestor", "TST": "Técnico de Segurança", "AUDITOR": "Auditor",
               "ADMIN": "Administrador"}
INICIO = {"COLABORADOR": "/", "RH": "/rh", "GESTOR": "/dashboard", "TST": "/dashboard", "AUDITOR": "/dashboard", "ADMIN": "/admin/agentes"}


def _dt(v) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    if isinstance(v, datetime):
        return v.astimezone(FUSO) if v.tzinfo else v
    return None


def data_br(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, str):
        v = date.fromisoformat(v[:10])
    if isinstance(v, datetime):
        v = _dt(v)
    return v.strftime("%d/%m/%Y")


def data_hora_br(v) -> str:
    d = _dt(v)
    return d.strftime("%d/%m/%Y %H:%M") if d else "—"


def hora(v) -> str:
    d = _dt(v)
    return d.strftime("%H:%M:%S") if d else "—"


def relativo(v) -> str:
    d = _dt(v)
    if not d:
        return "—"
    seg = (datetime.now(FUSO) - d).total_seconds()
    if seg < 0:
        seg = -seg
        pre = "em "
        suf = ""
    else:
        pre, suf = "há ", ""
    for lim, nome, div in ((60, "s", 1), (3600, "min", 60), (86400, "h", 3600), (10**12, "d", 86400)):
        if seg < lim:
            return f"{pre}{int(seg // div)} {nome}{suf}"
    return data_hora_br(d)


def mascara_cpf(cpf: str | None) -> str:
    return f"***.{cpf[3:6]}.{cpf[6:9]}-**" if cpf and len(cpf) == 11 else "—"


NOMES_TIPO = {"ATESTADO_MEDICO": "atestado médico", "ATESTADO_ODONTOLOGICO": "atestado odontológico",
              "DECLARACAO_COMPARECIMENTO": "declaração de comparecimento", "ACOMPANHAMENTO_FAMILIAR": "acompanhamento familiar"}


def nome_tipo(v) -> str:
    return NOMES_TIPO.get(v or "", (v or "—").replace("_", " ").lower())


def menu_ativo(menu: list, caminho: str) -> str | None:
    """O item mais específico do menu que corresponde ao caminho (para não destacar 'Início' junto)."""
    candidatos = [h for _, h, _ in menu if caminho == h or (h != "/" and caminho.startswith(h + "/"))]
    return max(candidatos, key=len) if candidatos else None


templates.env.filters.update(nome_tipo=nome_tipo, data_br=data_br, data_hora_br=data_hora_br, hora=hora, relativo=relativo,
                             json_colorido=json_colorido, mascara_cpf=mascara_cpf)
templates.env.globals.update(PERFIL_NOME=PERFIL_NOME)


def contadores(u: dict) -> dict:
    """Números do menu (não lidas)."""
    if u["perfil"] == "RH":
        return {"/rh/mensagens": bd.valor("SELECT count(*) FROM orquestracao.conversa_humana WHERE NOT lida_rh AND status <> 'FECHADA'"),
                "/rh/fila": bd.valor("SELECT count(*) FROM orquestracao.caso WHERE estado = 'EM_VALIDACAO_RH'")}
    n = bd.valor("""SELECT count(*) FROM orquestracao.entrega WHERE destinatario = :u AND canal = 'PAINEL'
                    AND status IN ('ENTREGUE', 'ENVIADA')""", u=u["id_usuario"])
    n += bd.valor("""SELECT count(*) FROM orquestracao.conversa_humana WHERE id_solicitante = :u AND NOT lida_solicitante""",
                  u=u["id_usuario"])
    return {"/mensagens": n}


def com_aviso(resposta, tipo: str, texto: str):
    """Aviso (toast) que aparece na próxima página — usado depois de um redirecionamento."""
    resposta.set_cookie("sinergia_aviso", quote(json.dumps([tipo, texto], ensure_ascii=False)), max_age=60, httponly=True,
                        samesite="lax")
    return resposta


def pagina(request: Request, nome: str, contexto: dict | None = None, status_code: int = 200):
    u = getattr(request.state, "usuario", None)
    ctx = {"usuario": u, "csrf": u["csrf"] if u else request.cookies.get("sinergia_csrf", ""),
           "menu": MENU.get(u["perfil"], []) if u else [], "caminho": request.url.path,
           "menu_ativo": menu_ativo(MENU.get(u["perfil"], []) if u else [], request.url.path),
           "contadores": contadores(u) if u and not u.get("trocar_senha") else {}}
    aviso = request.cookies.get("sinergia_aviso")
    if aviso:
        try:
            ctx["toast"] = json.loads(unquote(aviso))
        except ValueError:
            pass
    ctx.update(contexto or {})
    r = templates.TemplateResponse(request, nome, ctx, status_code=status_code)
    if aviso:
        r.delete_cookie("sinergia_aviso")
    return r


def parcial(request: Request, nome: str, contexto: dict | None = None, status_code: int = 200, headers: dict | None = None):
    u = getattr(request.state, "usuario", None)
    ctx = {"usuario": u, "csrf": u["csrf"] if u else ""}
    ctx.update(contexto or {})
    r = templates.TemplateResponse(request, nome, ctx, status_code=status_code)
    for k, v in (headers or {}).items():
        r.headers[k] = v
    return r
