"""Configuração inicial do sistema (seção 7.2).

Gravada a cada execução do db-init com ON CONFLICT DO NOTHING: nunca sobrescreve o que já foi
mudado no painel. Tabelas: configuracao.assunto, agente, codigo_registro, integracao,
modelo_mensagem, job; cadastro.parametro_sistema.
"""

from __future__ import annotations

import hashlib
import json

from sinergia_comum.cifra import cifrar
from sinergia_comum.config import carregar
from sqlalchemy import Connection, text

ASSUNTOS = [
    # nome, palavras-chave, descrição, exemplos, agente, ação, intenção, ordem, prioridade, fixo
    ("Mensagem sensível",
     ["suicídio", "suicidio", "me matar", "quero morrer", "depressão", "assédio", "assedio", "humilhação", "humilhado",
      "não aguento", "violência", "agressão", "abuso", "ameaça", "me machucar", "acabar com tudo"],
     "Sofrimento, assédio, violência ou risco à pessoa. O SinergIA acolhe com texto fixo e chama o RH na hora.",
     ["Não aguento mais, penso em acabar com tudo", "Estou sofrendo assédio do meu líder", "Fui humilhado na frente da equipe"],
     "RH", None, "SENSIVEL", 1, "ALTA", True),
    ("Atestado",
     ["atestado", "declaração de comparecimento", "declaracao de comparecimento", "faltei", "vou faltar", "licença médica",
      "afastamento", "consulta médica", "dentista", "fui ao médico", "registrar ausência"],
     "Envio de atestado médico, odontológico, declaração de comparecimento ou acompanhamento familiar.",
     ["Quero mandar meu atestado", "Faltei ontem porque fui ao médico", "Tenho uma declaração de comparecimento"],
     "A1", "a1.conversar", "ATESTADO", 2, "NORMAL", True),
    ("Falar com o RH",
     ["holerite", "contracheque", "contrato", "salário", "salario", "demissão", "demissao", "rescisão", "falar com o rh",
      "falar com alguém do rh", "pagamento", "banco de horas", "13º"],
     "Assuntos que só o RH resolve: pagamento, contrato, desligamento. O SinergIA pergunta antes de abrir a conversa.",
     ["Quero falar sobre meu holerite", "Meu salário veio errado", "Preciso falar com o RH"],
     "RH", None, "RH", 3, "NORMAL", True),
    ("EPI — relato de avaria",
     ["rasgou", "quebrou", "furou", "perdi meu", "perdi a", "perdi o", "estragou", "danificou", "trincou"],
     "Relato de EPI danificado ou perdido: o A2 abre uma solicitação de troca.",
     ["Minha luva rasgou", "O capacete trincou", "Perdi meu protetor auricular"],
     "A2", "a2.responder", "F5:avaria", 10, "NORMAL", False),
    ("Férias e benefícios",
     ["férias", "ferias", "abono", "benefício", "beneficio", "benefícios", "plano de saúde", "plano odontológico",
      "vale-refeição", "vale-alimentação", "vale-transporte", "auxílio-creche", "seguro de vida", "previdência"],
     "Regras de férias (divisão, abono, prazos) e benefícios da empresa (plano de saúde, vales, auxílios).",
     ["Posso dividir minhas férias?", "Como incluo dependente no plano de saúde?", "Quando cai o vale-alimentação?"],
     "A2", "a2.responder", "F2", 20, "NORMAL", False),
    ("Procedimentos e treinamentos",
     ["treinamento", "curso", "procedimento", "norma", "nr-", "integração", "capacitação", "reciclagem", "instrução de trabalho"],
     "Treinamentos obrigatórios, normas regulamentadoras e procedimentos de trabalho.",
     ["Quando vence meu treinamento de NR-35?", "Qual o procedimento para travar a máquina?", "Tem curso de empilhadeira?"],
     "A2", "a2.responder", "F3", 30, "NORMAL", False),
    ("Saúde ocupacional",
     ["exame periódico", "aso", "exame admissional", "exame de retorno", "vacina", "vacinação", "pcmso", "audiometria",
      "ambulatório", "sesmt"],
     "Exames ocupacionais, vacinação e atendimento do SESMT (sem diagnóstico).",
     ["Quando é meu exame periódico?", "Onde tomo a vacina da gripe?", "Preciso de exame de retorno?"],
     "A2", "a2.responder", "F4", 40, "NORMAL", False),
    ("EPI",
     ["epi", "luva", "capacete", "botina", "óculos de proteção", "protetor auricular", "máscara", "respirador", "uniforme"],
     "Uso, troca e retirada de equipamentos de proteção individual.",
     ["Qual luva devo usar na prensa?", "Quando troco meu protetor auricular?", "Onde retiro botina nova?"],
     "A2", "a2.responder", "F5", 50, "NORMAL", False),
    ("Pausas e ergonomia",
     ["pausa", "alongamento", "ergonomia", "postura", "descanso", "ginástica laboral", "lembrete de pausa", "dor nas costas"],
     "Pausas, alongamentos, ergonomia e lembretes de pausa.",
     ["Quero lembretes de pausa", "Que alongamento faço para o punho?", "Como ajustar a cadeira?"],
     "A2", "a2.responder", "F1", 60, "NORMAL", False),
    ("Fora do escopo",
     ["futebol", "jogo", "novela", "piada", "receita de", "horóscopo", "previsão do tempo", "política"],
     "Assuntos que não são do trabalho. O SinergIA responde com educação, sem ocupar o RH.",
     ["Quem ganhou o jogo?", "Me conta uma piada", "Vai chover amanhã?"],
     "A0", None, "FORA_ESCOPO", 99, "NORMAL", True),
]

AGENTES = [("A1", "A1 — Recepção de atestados"), ("A2", "A2 — Bem-estar e orientação"), ("A3", "A3 — Acompanhamento")]

MODELOS = {
    "atestado_recebido": ("Recebemos seu atestado nº {numero}",
                          "Olá, {nome}! Recebemos seu atestado nº {numero}. Entregue o original ao RH até {prazo}."),
    "atestado_validado": ("Atestado nº {numero} validado", "{nome}, seu atestado nº {numero} foi validado. Melhoras!"),
    "atestado_em_analise": ("Atestado nº {numero} em análise",
                            "{nome}, seu atestado nº {numero} está em análise pelo RH. Você recebe um aviso quando terminar."),
    "atestado_rejeitado": ("Atestado nº {numero} não aceito", "{nome}, seu atestado nº {numero} não foi aceito. Motivo: {motivo}."),
    "correcao_pedida": ("Correção pedida no atestado nº {numero}",
                        "{nome}, o RH pediu uma correção no atestado nº {numero}: {motivo}. Envie de novo pelo SinergIA."),
    "nova_mensagem_rh": ("Nova mensagem do RH", "{nome}, você tem uma nova mensagem do RH sobre \"{assunto}\"."),
    "exame_vencendo": ("Seu exame periódico vence em {prazo}", "{nome}, agende seu exame periódico no SESMT até {prazo}."),
    "epi_troca": ("Hora de trocar um EPI", "{nome}, a troca do seu {epi} está prevista para {prazo}. Retire no almoxarifado."),
    "original_prazo": ("Entregue o original do atestado nº {numero}", "{nome}, o prazo para entregar o original é {prazo}."),
    "retorno_afastamento": ("Bem-vindo de volta", "{nome}, que bom ter você de volta! Se precisar de algo, fale com o SinergIA."),
    "email_confirmacao_codigo": ("Código de confirmação do SinergIA",
                                 "Seu código para confirmar este e-mail é {codigo}. Ele vale por 30 minutos."),
    "email_alterado": ("Seu e-mail no SinergIA foi alterado",
                       "{nome}, o e-mail da sua conta foi alterado para {email} em {data}. Se não foi você, fale com o RH."),
    "acolhimento_sensivel": ("Estamos com você",
                             "Obrigado por contar. Você não está sozinho: a equipe do RH já foi avisada e vai falar com você "
                             "com prioridade. Se estiver em risco agora, ligue 188 (CVV, 24 horas, gratuito) ou 192 (SAMU)."),
    "fora_escopo": ("Fora do meu alcance",
                    "Esse assunto foge do que eu sei fazer. Posso ajudar com atestados, férias, benefícios, EPI, "
                    "treinamentos, saúde ocupacional e pausas."),
}

JOBS = [
    # nome, descrição, tipo, agendamento, chama agente
    ("entregas", "Entrega as mensagens da fila que já venceram", "INTERVALO", "1", False),
    ("assincronas", "Marca como EXPIRADA a tarefa assíncrona sem resposta no prazo", "INTERVALO", "1", False),
    ("confirmacoes", "Lembra em 24 h e escala ao RH em 72 h os casos sem conferência", "INTERVALO", "60", False),
    ("rotina_a3", "Rotina diária do A3 (avisos e alertas de prazo)", "CRON", "0 7 * * *", True),
    ("lembretes_pausa", "Lembretes de pausa do A2", "INTERVALO", "15", True),
    ("recomendacao", "Recomendação mensal de benefícios do A2", "CRON", "0 9 1 * *", True),
    ("saidas_a3", "Entrega os e-mails e avisos do acompanhamento (A3)", "INTERVALO", "1", False),
    ("limpeza", "Apaga sessões e links de arquivo vencidos", "CRON", "0 3 * * *", False),
]


def parametros(dev: bool) -> list[tuple]:
    return [
        ("grupo_minimo_agregado", "5", "INTEIRO", "privacidade", "Grupos menores aparecem como \"menos de N\" nos agregados"),
        ("login_falhas_bloqueio", "5", "INTEIRO", "acesso", "Falhas de login seguidas que bloqueiam o usuário"),
        ("login_bloqueio_min", "15", "INTEIRO", "acesso", "Minutos de bloqueio após as falhas"),
        ("senha_padrao_usuario", "1234", "TEXTO", "acesso", "Senha dada a usuários novos e na redefinição (só desenvolvimento)"),
        ("forcar_troca_senha_colaborador", "false" if dev else "true", "BOOLEANO", "acesso",
         "Obriga o funcionário a trocar a senha no primeiro acesso"),
        ("prazo_entrega_original_dias_uteis", "2", "INTEIRO", "atestado", "Dias úteis para entregar o original ao RH"),
        ("prazo_confirmacao_lembrete_h", "24", "INTEIRO", "atestado", "Horas sem conferência até o lembrete ao funcionário"),
        ("prazo_confirmacao_rh_h", "72", "INTEIRO", "atestado", "Horas sem conferência até escalar ao RH"),
        ("envio_max_tentativas", "3", "INTEIRO", "entrega", "Tentativas de envio antes de avisar o RH"),
        ("tamanho_max_arquivo_mb", "10", "INTEIRO", "arquivos", "Tamanho máximo do anexo"),
        ("sessao_horas", "8", "INTEIRO", "acesso", "Duração da sessão do frontend"),
    ]


def aplicar(con: Connection) -> dict[str, int]:
    cfg = carregar()
    dev = cfg.desenvolvimento
    novos: dict[str, int] = {}

    def ins(tabela: str, sql: str, linhas: list[dict]) -> None:
        n = 0
        for p in linhas:
            n += con.execute(text(sql), p).rowcount
        novos[tabela] = n

    ins("configuracao.assunto", """
        INSERT INTO configuracao.assunto (nome, palavras_chave, descricao, exemplos, agente_destino, acao_destino, intencao,
                                          ordem, prioridade, ativo, fixo, atualizado_por)
        VALUES (:nome, :pc, :descricao, :ex, :agente, :acao, :intencao, :ordem, :prioridade, true, :fixo, 'carga')
        ON CONFLICT (nome) DO NOTHING""",
        [dict(nome=a[0], pc=a[1], descricao=a[2], ex=a[3], agente=a[4], acao=a[5], intencao=a[6], ordem=a[7],
              prioridade=a[8], fixo=a[9]) for a in ASSUNTOS])
    ins("configuracao.agente", "INSERT INTO configuracao.agente (agente, nome) VALUES (:a, :n) ON CONFLICT DO NOTHING",
        [dict(a=a, n=n) for a, n in AGENTES])
    if dev and cfg.codigo_registro_dev:
        ins("configuracao.codigo_registro", """
            INSERT INTO configuracao.codigo_registro (codigo_hash, agente, reutilizavel, expira_em, criado_por)
            VALUES (:h, NULL, true, NULL, 'carga') ON CONFLICT (codigo_hash) DO NOTHING""",
            [dict(h=hashlib.sha256(cfg.codigo_registro_dev.encode()).hexdigest())])
    chave = cifrar(cfg.groq_api_key) if cfg.groq_api_key else None
    ins("configuracao.integracao", """
        INSERT INTO configuracao.integracao (nome, tipo, url_base, chave_cifrada, parametros, ativo)
        VALUES (:nome, :tipo, :url, :chave, CAST(:p AS jsonb), true) ON CONFLICT (nome) DO NOTHING""", [
        dict(nome="groq", tipo="LLM", url=cfg.groq_url_base, chave=chave,
             p=json.dumps({"modelo_rapido": cfg.groq_modelo_rapido, "modelo_principal": cfg.groq_modelo_principal,
                           "tempo_limite_s": 20})),
        dict(nome="smtp", tipo="SMTP", url=f"smtp://{cfg.smtp_host}:{cfg.smtp_porta}", chave=None,
             p=json.dumps({"host": cfg.smtp_host, "porta": cfg.smtp_porta, "remetente": cfg.email_remetente})),
    ])
    # A chave da Groq colada no .env depois da primeira carga entra se o painel ainda não tiver uma.
    if chave:
        con.execute(text("UPDATE configuracao.integracao SET chave_cifrada = :c WHERE nome = 'groq' AND chave_cifrada IS NULL"),
                    {"c": chave})
    ins("configuracao.modelo_mensagem", """
        INSERT INTO configuracao.modelo_mensagem (codigo, titulo, texto, atualizado_por) VALUES (:c, :t, :x, 'carga')
        ON CONFLICT (codigo) DO NOTHING""", [dict(c=c, t=t, x=x) for c, (t, x) in MODELOS.items()])
    ins("configuracao.job", """
        INSERT INTO configuracao.job (nome, descricao, tipo, agendamento, chama_agente, ativo)
        VALUES (:n, :d, :t, :a, :c, :ativo) ON CONFLICT (nome) DO NOTHING""",
        [dict(n=n, d=d, t=t, a=a, c=c, ativo=not (c and dev)) for n, d, t, a, c in JOBS])
    ins("cadastro.parametro_sistema", """
        INSERT INTO cadastro.parametro_sistema (chave, valor, tipo, grupo, descricao, atualizado_por)
        VALUES (:k, :v, :t, :g, :d, 'carga') ON CONFLICT (chave) DO NOTHING""",
        [dict(k=k, v=v, t=t, g=g, d=d) for k, v, t, g, d in parametros(dev)])
    return novos
