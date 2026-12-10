"""Regras determinísticas do A3 (sem LLM): uma função por intenção, escolhida pela tabela INTENCOES.

Quem chama: api.py (ação a3.acompanhar). Idempotência: um id_evento é processado uma vez e as restrições únicas
do banco impedem duplicar ofertas, retornos, e-mails, contatos e encaminhamentos.
Tabelas (apoio): a3_evento, a3_oferta_teste, a3_retorno, a3_consulta, a3_contato, a3_comunicacao, a3_notificacao, a3_transicao.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

from sinergia_comum import tempo
from sqlalchemy import Connection

from . import banco, config
from .config import mensagem
from .contratos import Acao, Opcao, Requisicao, Resposta

BOTAO_CONTATO = Opcao(rotulo="Conversar com alguém", botao="a3:contato")
BOTAO_PSICOLOGO = Opcao(rotulo="Falar com um psicólogo", botao="a3:psicologo")
DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def data_extenso(d: date) -> str:
    return f"{DIAS[d.weekday()]}, {d:%d/%m/%Y}"


def _info(modelo: str, opcoes: list[Opcao] | None = None, tipo: str = "informar_status", **variaveis) -> Acao:
    return Acao(tipo=tipo, modelo_mensagem=modelo, texto=mensagem(modelo, **variaveis), opcoes=opcoes or [])


# ------------------------------------------------------------------ entrada única
def processar(r: Requisicao) -> Resposta:
    with banco.do_colaborador(r.id_colaborador) as con:
        repetido = banco.linha(con, "SELECT id_colaborador, resposta FROM apoio.a3_evento WHERE id_evento = :i", i=str(r.id_evento))
        if repetido:
            if repetido["id_colaborador"] != r.id_colaborador:
                return Resposta(status="erro_validacao")
            resposta = Resposta.model_validate(repetido["resposta"])
            return resposta.model_copy(update={"status": "ja_registrado"}) if resposta.status == "registrado" else resposta
        if not banco.linha(con, "SELECT 1 AS ok FROM cadastro.colaborador WHERE id_colaborador = :c AND situacao = 'ATIVO'",
                           c=r.id_colaborador):
            return Resposta(status="erro_validacao")
        resposta = INTENCOES[r.intencao](con, r)
        banco.executar(con, """INSERT INTO apoio.a3_evento (id_evento, id_colaborador, intencao, ocorrido_em, resposta)
                               VALUES (:i, :c, :n, :o, CAST(:r AS jsonb))""", i=str(r.id_evento), c=r.id_colaborador,
                       n=r.intencao, o=r.ocorrido_em, r=resposta.model_dump_json())
        return resposta


# ------------------------------------------------------------------ teste de estresse
def _acao_formulario(id_oferta: int, modelo: str) -> Acao:
    return Acao(tipo="abrir_formulario", modelo_mensagem=modelo, texto=mensagem(modelo), rotulo="Fazer o teste de estresse laboral",
                url=f"/chat/teste/{id_oferta}", id_oferta=id_oferta,
                opcoes=[Opcao(rotulo="Já preenchi o teste", botao=f"a3:preenchido:{id_oferta}"),
                        Opcao(rotulo="Agora não", botao="a3:recusa_teste")])


def _pendente(con: Connection, id_conversa: int, id_colaborador: int) -> dict | None:
    return banco.linha(con, """SELECT * FROM apoio.a3_oferta_teste WHERE id_conversa = :v AND id_colaborador = :c
                               AND estado = 'pendente'""", v=id_conversa, c=id_colaborador)


def estresse_relatado(con: Connection, r: Requisicao) -> Resposta:
    oferta = _pendente(con, r.id_conversa, r.id_colaborador)
    status = "ja_registrado" if oferta else "registrado"
    if not oferta:
        oferta = banco.linha(con, """INSERT INTO apoio.a3_oferta_teste (id_colaborador, id_conversa) VALUES (:c, :v)
                                     RETURNING *""", c=r.id_colaborador, v=r.id_conversa)
        banco.transicao(con, "oferta", oferta["id_oferta"], None, "pendente", "A3")
    return Resposta(status=status, acoes=[_acao_formulario(oferta["id_oferta"], "oferta_teste")],
                    estado_registrado={"evento": "teste_oferecido", "id_oferta": oferta["id_oferta"]})


def teste_preenchido(con: Connection, r: Requisicao) -> Resposta:
    """Oferta pedida (botão), a pendente da conversa ou a última concluída da pessoa."""
    oferta = None
    if r.dados.id_oferta:
        oferta = banco.linha(con, "SELECT * FROM apoio.a3_oferta_teste WHERE id_oferta = :o AND id_colaborador = :c",
                             o=r.dados.id_oferta, c=r.id_colaborador)
    else:
        oferta = _pendente(con, r.id_conversa, r.id_colaborador) or banco.linha(
            con, """SELECT * FROM apoio.a3_oferta_teste WHERE id_colaborador = :c AND estado = 'concluida'
                    ORDER BY concluida_em DESC LIMIT 1""", c=r.id_colaborador)
    if not oferta:
        return Resposta(status="indisponivel", acoes=[_info("sem_teste", [BOTAO_CONTATO])])
    if oferta["estado"] == "pendente":
        return Resposta(status="aguardando_teste", acoes=[_acao_formulario(oferta["id_oferta"], "teste_pendente")],
                        estado_registrado={"id_oferta": oferta["id_oferta"]})
    return Resposta(status="resultado_disponivel", acoes=[Acao(tipo="mostrar_resultado", id_oferta=oferta["id_oferta"])],
                    estado_registrado={"id_oferta": oferta["id_oferta"]})


# ------------------------------------------------------------------ consulta com psicólogo
def encaminhar(con: Connection, id_colaborador: int) -> tuple[int, bool]:
    """(id da consulta em aberto, se foi criada agora). Uma só em aberto por colaborador."""
    atual = banco.linha(con, """SELECT id_consulta FROM apoio.a3_consulta WHERE id_colaborador = :c
                                AND estado IN ('pendente_agendamento', 'agendado')""", c=id_colaborador)
    if atual:
        return atual["id_consulta"], False
    idc = banco.linha(con, "INSERT INTO apoio.a3_consulta (id_colaborador) VALUES (:c) RETURNING id_consulta",
                      c=id_colaborador)["id_consulta"]
    banco.transicao(con, "consulta", idc, None, "pendente_agendamento", "A3")
    _notificar(con, "consulta", idc, id_colaborador, "SAUDE")
    return idc, True


def _notificar(con: Connection, tipo: str, ident: int, id_colaborador: int, destino: str) -> None:
    banco.executar(con, """INSERT INTO apoio.a3_notificacao (tipo, id_referencia, id_colaborador, destino)
                           VALUES (:t, :i, :c, :d) ON CONFLICT DO NOTHING""", t=tipo, i=ident, c=id_colaborador, d=destino)


def pedido_psicologo(con: Connection, r: Requisicao) -> Resposta:
    _, nova = encaminhar(con, r.id_colaborador)
    modelo = "consulta_encaminhada" if nova else "consulta_ja_encaminhada"
    return Resposta(status="registrado" if nova else "ja_registrado",
                    acoes=[_info(modelo, [BOTAO_CONTATO], tipo="informar_consulta")],
                    estado_registrado={"evento": "consulta_psicologica_encaminhada"})


def recusa_consulta(con: Connection, r: Requisicao) -> Resposta:
    c = banco.linha(con, """SELECT id_consulta, estado FROM apoio.a3_consulta WHERE id_colaborador = :c
                            AND estado IN ('pendente_agendamento', 'agendado')""", c=r.id_colaborador)
    if not c:
        return Resposta(status="ja_registrado", acoes=[_info("consulta_sem_encaminhamento", [BOTAO_CONTATO])])
    mudar_consulta(con, c["id_consulta"], "recusado_pelo_colaborador", "colaborador")
    return Resposta(status="registrado", acoes=[_info("consulta_recusada", [BOTAO_CONTATO], tipo="informar_consulta")],
                    estado_registrado={"evento": "consulta_recusada"})


TRANSICOES_CONSULTA = {"pendente_agendamento": {"agendado", "cancelado", "recusado_pelo_colaborador"},
                       "agendado": {"agendado", "realizado", "cancelado", "recusado_pelo_colaborador"}}
TRANSICOES_CONTATO = {"aberta": {"primeiro_contato", "encerrada"}, "primeiro_contato": {"encerrada"}}


class TransicaoInvalida(ValueError):
    pass


def mudar_consulta(con: Connection, id_consulta: int, para: str, quem: str, data_hora: datetime | None = None) -> None:
    c = banco.linha(con, "SELECT * FROM apoio.a3_consulta WHERE id_consulta = :i FOR UPDATE", i=id_consulta)
    if not c or para not in TRANSICOES_CONSULTA.get(c["estado"], set()):
        raise TransicaoInvalida("mudança de estado não permitida")
    if para == "agendado":
        if data_hora is None:
            raise TransicaoInvalida("informe a data e a hora da consulta")
        data_hora = data_hora if data_hora.tzinfo else data_hora.replace(tzinfo=tempo.FUSO)
        if data_hora <= tempo.agora():
            raise TransicaoInvalida("a data da consulta precisa ser futura")
    banco.executar(con, """UPDATE apoio.a3_consulta SET estado = :e, data_hora = COALESCE(:d, data_hora), atualizada_em = now()
                           WHERE id_consulta = :i""", e=para, d=data_hora, i=id_consulta)
    banco.transicao(con, "consulta", id_consulta, c["estado"], para, quem)
    # O que ainda não saiu deixa de valer: aviso à Saúde Ocupacional e e-mail de uma data antiga.
    if para != "agendado":
        banco.executar(con, """UPDATE apoio.a3_notificacao SET estado = 'cancelada' WHERE tipo = 'consulta' AND id_referencia = :i
                               AND estado = 'pendente'""", i=id_consulta)
    banco.executar(con, """UPDATE apoio.a3_comunicacao SET estado = 'cancelado' WHERE id_consulta = :i
                           AND estado IN ('agendado', 'falha_envio')""", i=id_consulta)
    if para == "agendado":
        criar_comunicacao(con, c["id_colaborador"], "consulta_agendada", tempo.agora(), id_consulta=id_consulta,
                          dados={"data_hora": tempo.iso(data_hora)})


def mudar_contato(con: Connection, id_contato: int, para: str, quem: str) -> None:
    c = banco.linha(con, "SELECT * FROM apoio.a3_contato WHERE id_contato = :i FOR UPDATE", i=id_contato)
    if not c or para not in TRANSICOES_CONTATO.get(c["estado"], set()):
        raise TransicaoInvalida("mudança de estado não permitida")
    banco.executar(con, "UPDATE apoio.a3_contato SET estado = :e, atualizada_em = now() WHERE id_contato = :i", e=para, i=id_contato)
    banco.transicao(con, "contato", id_contato, c["estado"], para, quem)


# ------------------------------------------------------------------ contato humano
def solicitacao_apoio(con: Connection, r: Requisicao) -> Resposta:
    motivo = r.dados.motivo_apoio or "outro"
    destino = config.DESTINO_CONTATO[motivo]
    nome = config.NOME_DESTINO[destino]
    aberto = banco.linha(con, """SELECT id_contato FROM apoio.a3_contato WHERE id_colaborador = :c AND motivo = :m
                                 AND estado <> 'encerrada'""", c=r.id_colaborador, m=motivo)
    if aberto:
        return Resposta(status="ja_registrado", acoes=[_info("contato_ja_aberto", tipo="confirmar_contato", destino=nome)])
    if not r.dados.confirmado:
        return Resposta(status="precisa_confirmacao", acoes=[_info("contato_confirmar", [
            Opcao(rotulo="Sim, abrir pedido", botao=f"a3:contato_sim:{motivo}"), Opcao(rotulo="Agora não", botao="a3:nao")],
            tipo="pedir_confirmacao", destino=nome)])
    idc = banco.linha(con, """INSERT INTO apoio.a3_contato (id_colaborador, motivo, destino) VALUES (:c, :m, :d)
                              RETURNING id_contato""", c=r.id_colaborador, m=motivo, d=destino)["id_contato"]
    banco.transicao(con, "contato", idc, None, "aberta", "colaborador")
    _notificar(con, "contato", idc, r.id_colaborador, destino)
    return Resposta(status="registrado", acoes=[_info("contato_aberto", tipo="confirmar_contato", destino=nome)],
                    estado_registrado={"evento": "contato_aberto", "destino": destino})


# ------------------------------------------------------------------ retorno ao trabalho
def _confirmar_data(d: date, tipo: str) -> Resposta:
    modelo = "retorno_confirmar_previsto" if tipo == "previsto" else "retorno_confirmar_feito"
    return Resposta(status="precisa_confirmacao", acoes=[_info(modelo, [
        Opcao(rotulo="Sim, está certo", botao=f"a3:retorno:{tipo}:{d.isoformat()}"), Opcao(rotulo="Não é essa data", botao=f"a3:outra_data:{tipo}")],
        tipo="pedir_confirmacao", data=data_extenso(d))])


def _hoje(r: Requisicao) -> date:
    return r.ocorrido_em.astimezone(tempo.FUSO).date()


def retorno_previsto(con: Connection, r: Requisicao) -> Resposta:
    d, hoje = r.dados.data_prevista, _hoje(r)
    if not d:
        return Resposta(status="precisa_confirmacao", acoes=[_info("retorno_pedir_data", tipo="pedir_confirmacao")])
    if not hoje <= d <= hoje + timedelta(days=730):
        return Resposta(status="erro_validacao", acoes=[_info("retorno_data_invalida")])
    if not r.dados.confirmado:
        return _confirmar_data(d, "previsto")
    aberto = banco.linha(con, "SELECT * FROM apoio.a3_retorno WHERE id_colaborador = :c AND data_confirmada IS NULL", c=r.id_colaborador)
    if aberto and aberto["data_prevista"] == d:
        status = "ja_registrado"
    elif aberto:
        banco.executar(con, "UPDATE apoio.a3_retorno SET data_prevista = :d WHERE id_retorno = :i", d=d, i=aberto["id_retorno"])
        status = "registrado"
    else:
        banco.executar(con, "INSERT INTO apoio.a3_retorno (id_colaborador, data_prevista) VALUES (:c, :d)", c=r.id_colaborador, d=d)
        status = "registrado"
    return Resposta(status=status, acoes=[_info("retorno_previsto_ok", data=data_extenso(d))],
                    estado_registrado={"evento": "retorno_previsto", "data_prevista": d.isoformat()})


def retorno_confirmado(con: Connection, r: Requisicao) -> Resposta:
    d, hoje = r.dados.data_confirmada, _hoje(r)
    if not d:
        return _confirmar_data(hoje, "confirmado")
    if not hoje - timedelta(days=180) <= d <= hoje:
        return Resposta(status="erro_validacao", acoes=[_info("retorno_data_invalida")])
    if d != hoje and not r.dados.confirmado:
        return _confirmar_data(d, "confirmado")
    ok = _info("retorno_confirmado_ok", data=data_extenso(d))
    registrado = {"evento": "retorno_confirmado", "data_confirmada": d.isoformat(), "email_boas_vindas": "agendado"}
    if banco.linha(con, "SELECT 1 AS ok FROM apoio.a3_retorno WHERE id_colaborador = :c AND data_confirmada = :d",
                   c=r.id_colaborador, d=d):
        return Resposta(status="ja_registrado", acoes=[ok], estado_registrado=registrado)
    # A data prevista continua guardada na mesma linha.
    ret = banco.linha(con, """UPDATE apoio.a3_retorno SET data_confirmada = :d, confirmado_em = now()
                              WHERE id_colaborador = :c AND data_confirmada IS NULL RETURNING id_retorno""", c=r.id_colaborador, d=d)
    if not ret:
        ret = banco.linha(con, """INSERT INTO apoio.a3_retorno (id_colaborador, data_confirmada, confirmado_em)
                                  VALUES (:c, :d, now()) RETURNING id_retorno""", c=r.id_colaborador, d=d)
    agora = tempo.agora()
    lembrete = max(agora, datetime.combine(d + timedelta(days=config.LEMBRETE_DIAS), time(9), tzinfo=tempo.FUSO))
    criar_comunicacao(con, r.id_colaborador, "boas_vindas", agora, id_retorno=ret["id_retorno"])
    criar_comunicacao(con, r.id_colaborador, "lembrete_retorno", lembrete, id_retorno=ret["id_retorno"])
    return Resposta(status="registrado", acoes=[ok], estado_registrado=registrado)


# ------------------------------------------------------------------ comunicações
def criar_comunicacao(con: Connection, id_colaborador: int, tipo: str, quando: datetime, *, id_retorno: int | None = None,
                      id_consulta: int | None = None, dados: dict | None = None) -> None:
    nova = banco.linha(con, """INSERT INTO apoio.a3_comunicacao (id_colaborador, tipo, id_retorno, id_consulta, agendar_para, dados)
                               VALUES (:c, :t, :r, :k, :q, CAST(:d AS jsonb)) ON CONFLICT DO NOTHING RETURNING id_comunicacao""",
                       c=id_colaborador, t=tipo, r=id_retorno, k=id_consulta, q=quando, d=json.dumps(dados or {}))
    if nova:
        banco.transicao(con, "comunicacao", nova["id_comunicacao"], None, "agendado", "A3")


def confirmacao_recebimento(con: Connection, r: Requisicao) -> Resposta:
    esperando = banco.linhas(con, """SELECT id_comunicacao, tipo, estado FROM apoio.a3_comunicacao WHERE id_colaborador = :c
                                     AND estado IN ('enviado', 'entregue') ORDER BY id_comunicacao""", c=r.id_colaborador)
    if r.dados.id_comunicacao:
        ja = banco.linha(con, """SELECT tipo FROM apoio.a3_comunicacao WHERE id_comunicacao = :i AND id_colaborador = :c
                                 AND estado = 'confirmado_pelo_colaborador'""", i=r.dados.id_comunicacao, c=r.id_colaborador)
        if ja:
            return Resposta(status="ja_registrado", acoes=[_info("recebimento_ok", comunicacao=config.NOME_COMUNICACAO[ja["tipo"]])])
        esperando = [e for e in esperando if e["id_comunicacao"] == r.dados.id_comunicacao]
    if not esperando:
        return Resposta(status="indisponivel", acoes=[_info("recebimento_nenhuma")])
    if len(esperando) > 1:
        return Resposta(status="precisa_confirmacao", acoes=[_info("recebimento_qual", [
            Opcao(rotulo=config.NOME_COMUNICACAO[e["tipo"]], botao=f"a3:receb:{e['id_comunicacao']}") for e in esperando],
            tipo="escolher_comunicacao")])
    e = esperando[0]
    banco.executar(con, "UPDATE apoio.a3_comunicacao SET estado = 'confirmado_pelo_colaborador' WHERE id_comunicacao = :i",
                   i=e["id_comunicacao"])
    banco.transicao(con, "comunicacao", e["id_comunicacao"], e["estado"], "confirmado_pelo_colaborador", "colaborador")
    return Resposta(status="registrado", acoes=[_info("recebimento_ok", comunicacao=config.NOME_COMUNICACAO[e["tipo"]])],
                    estado_registrado={"evento": "recebimento_confirmado"})


INTENCOES = {"estresse_relatado": estresse_relatado, "teste_preenchido": teste_preenchido, "retorno_previsto": retorno_previsto,
             "retorno_confirmado": retorno_confirmado, "confirmacao_recebimento": confirmacao_recebimento,
             "solicitacao_apoio": solicitacao_apoio, "pedido_psicologo": pedido_psicologo, "recusa_consulta": recusa_consulta}
