"""Admin → Proteção de dados: o que o detector encontrou nas trocas com o A1, e a caixa de teste.

Tabelas: orquestracao.protecao_analise e protecao_ocorrencia (leitura, via protecao.py); orquestracao.log_acesso (grava).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request

from .. import auditoria, protecao
from ..autenticacao.permissoes import csrf, exigir
from .visual import pagina, parcial

rotas = APIRouter(dependencies=[Depends(csrf)])
ADMIN = exigir("ADMIN")
PERIODOS = (1, 7, 30, 90)


@rotas.get("/admin/protecao")
def tela(request: Request, dias: int = 7, tipo: str = "", u: dict = Depends(ADMIN)):
    dias = dias if dias in PERIODOS else 7
    auditoria.acesso("PROTECAO_VISTA", id_usuario=u["id_usuario"], login=u["login"])
    return pagina(request, "paginas/admin_protecao.html", {
        "dias": dias, "periodos": PERIODOS, "tipo": tipo, "no_ar": protecao.no_ar(), "resumo": protecao.resumo(dias),
        "tipos": protecao.por_tipo(dias), "ocorrencias": protecao.ocorrencias(dias, tipo), "nomes": protecao.NOMES})


@rotas.post("/admin/protecao/testar")
def testar(request: Request, texto: str = Form(..., max_length=5000), u: dict = Depends(ADMIN)):
    try:
        r = protecao.testar(texto)
    except protecao.Indisponivel:
        r = None
    return parcial(request, "parciais/admin_protecao_teste.html", {"r": r, "nomes": protecao.NOMES})
