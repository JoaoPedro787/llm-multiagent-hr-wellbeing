"""Gerar atestado de teste (PDF fictício) no portal do funcionário — só em desenvolvimento e homologação.

GET /atestado-teste mostra o nome do colaborador da sessão (somente leitura) e o período (único campo editável).
POST /atestado-teste/pdf valida o período no servidor, busca o nome de novo pela sessão (ignora qualquer outro
campo enviado) e devolve o PDF para download. Não abre caso nem chama agente: o envio é feito depois, à mão,
pelo fluxo normal. Fora desses ambientes as rotas respondem 404 e o botão não aparece.
Tabelas: cadastro.colaborador (lê, por atestado_teste.dados_da_sessao).
"""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import Response
from sinergia_comum import tempo

from .. import atestado_teste as at
from ..autenticacao.permissoes import csrf, exigir
from .visual import pagina, templates

rotas = APIRouter(dependencies=[Depends(csrf)])
FUNC = exigir("COLABORADOR")
templates.env.globals["atestado_teste_habilitado"] = at.habilitado


def _exigir_habilitado() -> None:
    if not at.habilitado():
        raise HTTPException(status_code=404)


def _tela(request: Request, u: dict, f: dict, erro: str | None = None, status_code: int = 200):
    return pagina(request, "paginas/atestado_teste.html", {"dados": at.dados_da_sessao(u["id_colaborador"]), "f": f, "erro": erro,
                                                           "carimbo": at.CARIMBO, "emissor": at.EMISSOR}, status_code=status_code)


@rotas.get("/atestado-teste", dependencies=[Depends(_exigir_habilitado)])
def tela_atestado_teste(request: Request, u: dict = Depends(FUNC)):
    hoje = tempo.hoje()
    return _tela(request, u, {"inicio": hoje.isoformat(), "fim": (hoje + timedelta(days=2)).isoformat()})


@rotas.post("/atestado-teste/pdf", dependencies=[Depends(_exigir_habilitado)])
def baixar_atestado_teste(request: Request, inicio: str = Form(""), fim: str = Form(""), u: dict = Depends(FUNC)):
    try:
        periodo = at.validar_periodo(inicio, fim)
    except at.DatasInvalidas as exc:
        return _tela(request, u, {"inicio": inicio, "fim": fim}, str(exc), status_code=400)
    dados = at.dados_da_sessao(u["id_colaborador"])  # de novo, a cada geração: nada do formulário identifica a pessoa
    return Response(at.gerar_pdf(dados["nome"], periodo), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{at.NOME_ARQUIVO}"', "Cache-Control": "no-store"})
