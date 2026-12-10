"""Jobs do agendador. Cada função devolve um texto curto com o que fez (vai para configuracao.job).

Tabelas: orquestracao.entrega, tarefa_agente, caso, caso_transicao, sessao, verificacao_contato.
"""

from __future__ import annotations

from datetime import timedelta

from sinergia_comum import tempo

from .. import bd, modelos_mensagem, parametros
from ..agentes import cliente, resultados
from ..casos import estados, processador
from ..entrega import acompanhamento as saidas_a3
from ..entrega import servico as entrega

CTX_SISTEMA = {"id_colaborador": None, "perfil": "SISTEMA", "canal": "painel"}


def job_entregas() -> str:
    r = entrega.entregar_pendentes()
    return f"painel liberado: {r['painel']} · e-mails enviados: {r['emails']}/{r['tentados']}"


def job_assincronas() -> str:
    vencidas = resultados.expirar_vencidas()
    return f"{len(vencidas)} tarefa(s) expirada(s)"


def job_confirmacoes() -> str:
    """Casos RECEBIDO sem conferência: lembrete em 24 h, escala ao RH em 72 h. Também encerra no retorno."""
    h_lembrete = parametros.obter("prazo_confirmacao_lembrete_h", 24)
    h_rh = parametros.obter("prazo_confirmacao_rh_h", 72)
    lembrados = escalados = encerrados = 0
    for c in bd.linhas("""SELECT k.*, u.id_usuario, (extract(epoch FROM now() - t.ultima) / 3600) AS horas
                          FROM orquestracao.caso k JOIN cadastro.usuario u ON u.id_colaborador = k.id_colaborador
                          JOIN LATERAL (SELECT max(ocorrido_em) AS ultima FROM orquestracao.caso_transicao x
                                        WHERE x.id_caso = k.id_caso AND x.para = 'RECEBIDO' AND x.aceita) t ON true
                          WHERE k.estado = 'RECEBIDO'"""):
        with bd.transacao() as con:
            if c["horas"] >= h_rh:
                estados.mover(con, c["id_caso"], "ESCALADO", "AGENDADOR", f"Sem conferência em {h_rh} h")
                processador._abrir_conversa_rh(con, c["id_caso"], f"Caso {c['id_caso']}: atestado sem conferência",
                                               f"O funcionário não conferiu os dados lidos do atestado em {h_rh} h.")
                entrega.avisar_perfil("RH", f"Caso {c['id_caso']} escalado", f"Atestado sem conferência há mais de {h_rh} h.",
                                      origem=f"escalado:{c['id_caso']}:conferencia", id_caso=c["id_caso"], con=con)
                escalados += 1
            elif c["horas"] >= h_lembrete:
                n = entrega.entregar_simples(c["id_usuario"], "Confira os dados do seu atestado",
                                             "Lemos seu atestado, mas falta você confirmar os dados no chat do SinergIA.",
                                             origem=f"lembrete-conferencia:{c['id_caso']}", id_caso=c["id_caso"], email=True, con=con)
                entrega.mandar_emails(n)
                lembrados += 1
    hoje = tempo.hoje()
    for c in bd.linhas("""SELECT k.id_caso, u.id_usuario, c.nome FROM orquestracao.caso k
                          JOIN cadastro.usuario u ON u.id_colaborador = k.id_colaborador
                          JOIN cadastro.colaborador c ON c.id_colaborador = k.id_colaborador
                          WHERE k.estado = 'EM_ACOMPANHAMENTO' AND (k.dados_atestado ->> 'fim')::date < :h""", h=hoje):
        with bd.transacao() as con:
            if estados.mover(con, c["id_caso"], "ENCERRADO", "AGENDADOR", "Retorno do afastamento"):
                titulo, texto = modelos_mensagem.texto("retorno_afastamento", nome=c["nome"].split()[0])
                entrega.entregar_simples(c["id_usuario"], titulo, texto, origem=f"retorno:{c['id_caso']}", id_caso=c["id_caso"], con=con)
                encerrados += 1
    return f"lembretes: {lembrados} · escalados: {escalados} · encerrados no retorno: {encerrados}"


def _rodar_agente(acao: str, payload: dict) -> str:
    d = cliente.despachar(acao, contexto=CTX_SISTEMA, payload=payload)
    if d.status == "RESPONDIDA" and d.resultado:
        processador.aplicar(processador.tarefa(d.id_mensagem), d.resultado)
        return f"{acao}: {d.resultado['status']} · {len(d.resultado.get('saidas') or [])} saída(s)"
    if d.status == "AGUARDANDO":
        return f"{acao}: aguardando resposta assíncrona do {d.destino}"
    return f"{acao}: erro — {d.erro}"


def job_rotina_a3() -> str:
    return _rodar_agente("a3.rotina_diaria", {"data_referencia": tempo.hoje().isoformat()})


def job_lembretes_pausa() -> str:
    agora = tempo.agora()
    return _rodar_agente("a2.gerar_lembretes", {"janela": {"de": agora.isoformat(), "ate": (agora + timedelta(minutes=15)).isoformat()}})


def job_recomendacao() -> str:
    return _rodar_agente("a2.recomendar_beneficios", {"competencia": tempo.hoje().replace(day=1).isoformat()})


def job_limpeza() -> str:
    s = bd.executar("DELETE FROM orquestracao.sessao WHERE expira_em < now()")
    v = bd.executar("DELETE FROM orquestracao.verificacao_contato WHERE confirmado_em IS NULL AND expira_em < now() - interval '1 day'")
    return f"sessões vencidas apagadas: {s} · códigos de e-mail vencidos: {v} · links de arquivo expiram sozinhos (15 min)"


JOBS = {"entregas": job_entregas, "assincronas": job_assincronas, "confirmacoes": job_confirmacoes, "rotina_a3": job_rotina_a3,
        "lembretes_pausa": job_lembretes_pausa, "recomendacao": job_recomendacao, "limpeza": job_limpeza, "saidas_a3": saidas_a3.processar}
