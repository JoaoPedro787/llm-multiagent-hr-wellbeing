"""Cliente REST dos agentes: envia a TAREFA (POST /tarefas) e registra tudo no monitor de tráfego.

Resposta 200 = síncrona (RESULTADO na hora); 202 = assíncrona (o RESULTADO chega depois em
POST /agentes/resultados). Repete só em erro de rede, até `tentativas` vezes, com o mesmo id_mensagem.
Observabilidade (opcional, sem mudar o fluxo): span "A0 → agente" no Langfuse, cabeçalho W3C traceparent na
chamada e métricas por agente/ação (sinergia_agente_*).
Tabelas: orquestracao.tarefa_agente (grava), configuracao.agente (lê).
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta

import httpx
import sinergia_observabilidade as obs
from pydantic import ValidationError
from sinergia_comum import tempo
from sinergia_contratos import ACOES, Contexto, Resultado, nova_tarefa

from .. import bd, protecao
from . import cadastro

log = logging.getLogger("a0.agentes")
transporte: httpx.BaseTransport | None = None  # os testes trocam por um transporte falso


@dataclass
class Despacho:
    id_mensagem: str
    acao: str
    destino: str
    status: str  # RESPONDIDA, AGUARDANDO, ERRO
    modo: str | None = None
    resultado: dict | None = None
    erro: str | None = None
    duracao_ms: int | None = None
    manual: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "RESPONDIDA" and bool(self.resultado) and self.resultado.get("status") != "ERRO"


def _registrar(tarefa: dict, id_caso, thread_id, **campos) -> None:
    bd.executar("""INSERT INTO orquestracao.tarefa_agente (id_mensagem, acao, destino, id_caso, thread_id, status, tarefa, erro)
                   VALUES (:i, :a, :d, :c, :t, :s, CAST(:j AS jsonb), :e)""",
                i=tarefa["id_mensagem"], a=tarefa["acao"], d=tarefa["destino"], c=id_caso, t=thread_id,
                s=campos.get("status", "ENVIADA"), j=json.dumps(tarefa, ensure_ascii=False), e=campos.get("erro"))


def _atualizar(id_mensagem: str, **campos) -> None:
    if "resultado" in campos and campos["resultado"] is not None:
        campos["resultado"] = json.dumps(campos["resultado"], ensure_ascii=False)
    sets = ", ".join(f"{k} = CAST(:{k} AS jsonb)" if k == "resultado" else f"{k} = :{k}" for k in campos)
    bd.executar(f"UPDATE orquestracao.tarefa_agente SET {sets} WHERE id_mensagem = :id_mensagem", id_mensagem=id_mensagem, **campos)


def despachar(acao: str, *, contexto: dict, payload: dict | None = None, id_caso: int | None = None,
              thread_id: str | None = None, registro_inicial: dict | None = None, teste: bool = False) -> Despacho:
    """Envia a TAREFA (ver _despachar) dentro de um span de observabilidade e registra as métricas."""
    destino = ACOES[acao][0]
    with obs.operacao(f"A0 → {destino} · {acao}", tipo="agent", metrica=None,
                      entrada={"agente": destino, "acao": acao, "modo": "teste" if teste else None}) as op:
        with obs.tarefa_em_andamento(destino):
            d = _despachar(acao, contexto=contexto, payload=payload, id_caso=id_caso, thread_id=thread_id,
                           registro_inicial=registro_inicial, teste=teste)
        resultado, motivo = _classificar(d)
        obs.registrar_tarefa_agente(destino, acao, resultado,
                                    d.duracao_ms / 1000 if d.duracao_ms is not None else None, motivo)
        op.registrar({"status": d.status, "modo": d.modo, "duracao_ms": d.duracao_ms, "resultado": resultado,
                      "status_agente": (d.resultado or {}).get("status"), "motivo_falha": motivo},
                     resultado=resultado, erro=f"{destino}: {motivo}" if motivo else None)
    return d


def _classificar(d: Despacho) -> tuple[str, str | None]:
    """(resultado, motivo da falha de comunicação) para métricas; não muda o Despacho."""
    if d.status == "AGUARDANDO":
        return "aguardando", None
    if d.status == "RESPONDIDA":
        return ("ok" if d.ok else "erro_agente"), None
    erro = d.erro or ""
    if "ainda não se cadastrou" in erro:
        return "falha", "nao_cadastrado"
    if "não está aprovado" in erro:
        return "falha", "nao_aprovado"
    if erro.startswith("Sem contato"):
        if erro.endswith(("(ConnectTimeout)", "(ReadTimeout)", "(WriteTimeout)", "(PoolTimeout)", "(TimeoutException)")):
            return "falha", "timeout"
        return "falha", "rede"
    if "respondeu HTTP" in erro:
        return "falha", "http"
    if erro.startswith("RESULTADO inválido"):
        return "falha", "resultado_invalido"
    return "falha", "outro"


def _despachar(acao: str, *, contexto: dict, payload: dict | None = None, id_caso: int | None = None,
               thread_id: str | None = None, registro_inicial: dict | None = None, teste: bool = False) -> Despacho:
    destino = ACOES[acao][0]
    ctx = Contexto(**{"canal": "portal", "data_hora": tempo.agora(), **contexto})
    t = nova_tarefa(acao, contexto=ctx, payload=payload or {}, id_caso=id_caso, thread_id=thread_id,
                    registro_inicial=registro_inicial)
    tarefa = json.loads(t.model_dump_json())
    ag = cadastro.obter(destino)
    manual = bool(ag and (ag.get("cartao") or {}).get("modo") == "manual")
    d = Despacho(id_mensagem=tarefa["id_mensagem"], acao=acao, destino=destino, status="ERRO", manual=manual)
    if not ag or not ag["host"]:
        d.erro = f"O {destino} ainda não se cadastrou no A0."
    elif ag["situacao"] != "APROVADO" and not teste:
        d.erro = f"O {destino} não está aprovado (situação: {ag['situacao'].lower().replace('_', ' ')})."
    if d.erro:
        _registrar(tarefa, id_caso, thread_id, status="ERRO", erro=d.erro)
        return d
    _registrar(tarefa, id_caso, thread_id)
    protecao.examinar(destino, acao, d.id_mensagem, "ENVIO", tarefa)
    headers = {"Authorization": f"Bearer {cadastro.token(destino)}"}
    if teste and ag["situacao"] != "APROVADO":
        headers["X-Sinergia-Teste"] = "1"
    verificar: bool | str = True
    if ag["esquema"] == "https":
        verificar = (ag["caminho_certificado"] or True) if ag["verificar_certificado"] else False
    inicio = time.monotonic()
    resposta = None
    for tentativa in range(1 + max(0, ag["tentativas"] or 0)):
        try:
            with obs.operacao(f"A0 · HTTP para {destino}", metrica=None,
                              entrada={"destino": destino, "tentativas": tentativa + 1}) as tentativa_obs:
                headers_tentativa = {**headers, **obs.cabecalhos_rastreamento()}
                with httpx.Client(timeout=ag["tempo_limite_s"] or 60, verify=verificar, transport=transporte) as cli:
                    resposta = cli.post(f"{cadastro.url_base(ag)}/tarefas", json=tarefa, headers=headers_tentativa)
                tentativa_obs.registrar({"status_http": resposta.status_code},
                                        erro=f"HTTP {resposta.status_code}" if resposta.status_code >= 400 else None)
            break
        except httpx.TransportError as exc:  # erro de rede: repete com o mesmo id_mensagem
            d.erro = f"Sem contato com o {destino} ({exc.__class__.__name__})"
            log.warning("tarefa %s para %s: tentativa %s falhou: %s", acao, destino, tentativa + 1, exc)
    d.duracao_ms = int((time.monotonic() - inicio) * 1000)
    if resposta is None:
        _atualizar(d.id_mensagem, status="ERRO", erro=d.erro, duracao_ms=d.duracao_ms)
        return d
    if resposta.status_code == 202:
        d.status, d.modo, d.erro = "AGUARDANDO", "ASSINCRONO", None
        d.manual = d.manual or (_json_seguro(resposta) or {}).get("modo") == "manual"
        expira = tempo.agora() + timedelta(minutes=ag["tempo_limite_assincrono_min"] or 120)
        _atualizar(d.id_mensagem, status="AGUARDANDO", modo="ASSINCRONO", expira_em=expira, duracao_ms=None)
        log.info("tarefa %s → %s: aguardando resposta assíncrona", acao, destino)
        return d
    if resposta.status_code != 200:
        d.erro = f"O {destino} respondeu HTTP {resposta.status_code}: {resposta.text[:300]}"
        _atualizar(d.id_mensagem, status="ERRO", erro=d.erro, duracao_ms=d.duracao_ms, modo="SINCRONO")
        return d
    try:
        res = Resultado.model_validate(resposta.json())
        if str(res.em_resposta_a) != d.id_mensagem:
            raise ValueError("em_resposta_a não corresponde à TAREFA")
    except (ValidationError, ValueError) as exc:
        d.erro = f"RESULTADO inválido do {destino}: {str(exc)[:300]}"
        _atualizar(d.id_mensagem, status="ERRO", erro=d.erro, duracao_ms=d.duracao_ms, modo="SINCRONO",
                   resultado=_json_seguro(resposta))
        return d
    d.status, d.modo, d.erro = "RESPONDIDA", "SINCRONO", None
    d.resultado = json.loads(res.model_dump_json())
    _atualizar(d.id_mensagem, status="RESPONDIDA", modo="SINCRONO", resultado=d.resultado, respondida_em=tempo.agora(),
               duracao_ms=d.duracao_ms)
    protecao.examinar(destino, acao, d.id_mensagem, "RESPOSTA", d.resultado)
    log.info("tarefa %s → %s: %s em %s ms", acao, destino, d.resultado["status"], d.duracao_ms)
    return d


def _json_seguro(resposta: httpx.Response):
    try:
        return resposta.json()
    except ValueError:
        return {"texto": resposta.text[:500]}


def testar_conexao(agente: str) -> dict:
    """Botão "Testar conexão": GET /saude e /cartao do agente."""
    ag = cadastro.obter(agente)
    if not ag or not ag["host"]:
        return {"ok": False, "mensagem": "Agente ainda não cadastrado."}
    verificar: bool | str = True
    if ag["esquema"] == "https":
        verificar = (ag["caminho_certificado"] or True) if ag["verificar_certificado"] else False
    try:
        inicio = time.monotonic()
        with httpx.Client(timeout=5, verify=verificar, transport=transporte) as cli:
            saude = cli.get(f"{cadastro.url_base(ag)}/saude").json()
            cartao = cli.get(f"{cadastro.url_base(ag)}/cartao").json()
        ms = int((time.monotonic() - inicio) * 1000)
        return {"ok": True, "mensagem": f"Conexão ok em {ms} ms · modo {saude.get('modo')} · {saude.get('tarefas_pendentes', 0)} pendente(s)",
                "saude": saude, "cartao": cartao}
    except (httpx.HTTPError, ValueError) as exc:
        return {"ok": False, "mensagem": f"Falhou: {exc.__class__.__name__}: {str(exc)[:200]}"}
