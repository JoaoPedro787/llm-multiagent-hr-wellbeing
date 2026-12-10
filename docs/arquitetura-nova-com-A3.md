# Arquitetura nova, com o A3 Acompanhamento

Como o sistema está rodando em 10/12/2026. Portas e redes conferidas nos contêineres no ar.

## 1. Resumo

- **O A0 é o centro.** As pessoas falam só com ele, e só ele aciona A1, A2 e A3.
- **A1** cuida de atestados, **A2** responde dúvidas e **A3** cuida de estresse, retorno ao trabalho e pedidos de ajuda.
- **O A3 não usa LLM.** Quem entende a mensagem é o A0. Quem calcula o estresse é a rede neural (MLP) do formulário.
- **O formulário do teste (porta 8200)** é a única outra página que o colaborador abre.

## 2. Mapa das conexões

```mermaid
flowchart LR
  P["Colaborador"]
  EQ["RH e Saúde Ocupacional"]
  A0["A0 :8000<br/>chat, painéis, agendador"]
  A1["A1 :8101<br/>atestados"]
  A2["A2 :8102<br/>dúvidas"]
  A3["A3 :8103<br/>acompanhamento"]
  FO["Formulário :8200<br/>teste de estresse + MLP"]
  DB[("PostgreSQL :5432")]
  MP["Mailpit :1025<br/>e-mails"]
  GQ{{"Groq, na internet"}}

  P -- "chat" --> A0
  EQ -- "painéis" --> A0
  P -- "link do teste" --> FO
  A0 -- "POST /tarefas" --> A1
  A0 -- "POST /tarefas" --> A2
  A0 -- "POST /tarefas e /interno" --> A3
  FO -- "valida o link, manda a classificação" --> A3
  A3 -- "avisa: teste concluído" --> A0
  A0 --> DB
  A1 --> DB
  A3 --> DB
  A0 -- "SMTP" --> MP
  A0 -. "LLM" .-> GQ
```

A1, A2 e A3 também se cadastram no A0 e mandam um sinal de vida a cada minuto (seta omitida no mapa).

## 3. Portas

### Abertas na rede (outros computadores acessam)

| Porta | O que é | Quem usa |
|---|---|---|
| **8000** | A0: chat e painéis | todos |
| **8200** | formulário do teste | colaborador, pelo link do chat |
| 8025 | Mailpit: ver os e-mails de teste | você |
| 1025 | Mailpit: recebe os e-mails (SMTP) | o A0 |
| 8080 | Adminer: ver o banco | você |

> **Atenção:** Adminer e Mailpit estão abertos a toda a rede. Feche as portas 8080, 8025 e 1025 antes de usar dados reais.

### Só neste computador (`127.0.0.1`)

| Porta | O que é |
|---|---|
| 5432 | PostgreSQL |
| 8101 | console do A1 (ferramenta à parte, **não** é o A1 que o A0 usa) |
| 8103 | A3 |
| 3000 | Langfuse |
| 3001 | Grafana |
| 9090 | Prometheus |

### Só dentro do Docker

| Endereço | O que é |
|---|---|
| `a0:8000` | A0, visto pelos agentes |
| `a1-sinergia:8101` | A1 |
| `a2-sinergia:8102` | A2 |
| `agente-a3:8103` | A3 |
| `db:5432` | banco |
| `mailpit:1025` | e-mail |
| `presidio:8300` | detector de dados sensíveis, só para o A0 (`docs/PROTECAO-DADOS.md`) |
| `:9464` em A0, A1, A2 e A3 | métricas para o Prometheus |

## 4. Contêineres

| Contêiner | Imagem | Papel |
|---|---|---|
| `sinergia2-a0-1` | `sinergia2-app` | A0 |
| `sinergia2-db-1` | `postgres:16` | banco |
| `sinergia2-presidio-1` | `sinergia2-presidio` | detector de dados sensíveis |
| `sinergia2-mailpit-1` | `axllent/mailpit` | e-mail de teste |
| `sinergia2-adminer-1` | `adminer` | ver o banco |
| `sinergia2-agentes-a1-sinergia-1` | `sinergia2-a1` | A1 |
| `sinergia2-agentes-a2-sinergia-1` | `sinergia2-a2` | A2 |
| `sinergia2-agentes-agente-a3-1` | `sinergia2-a3` | **A3 (novo)** |
| `sinergia2-agentes-a3-formulario-1` | `sinergia2-a3-formulario` | **formulário (novo)** |
| `sinergia2-obs-*` | várias | observabilidade |

Todos, menos o console do A1 e parte da observabilidade, ficam na rede Docker `sinergia2-rede`.

## 5. Quem fala com quem

| De | Para | Como | Protegido por |
|---|---|---|---|
| Navegador | A0 | páginas e chat | login e sessão |
| Navegador | formulário | `GET /?t=…`, `POST /api/enviar` | token de uso único, 30 min |
| A0 | A1, A2, A3 | `POST /tarefas` (contrato `sinergia/1`) | token de cada agente |
| A0 | A3 | `/interno/*` (resultado, painel, e-mails) | token do A3 |
| Formulário | A3 | `/formulario/validar` e `/formulario/concluir` | `A3_SEGREDO_FORMULARIO` |
| A3 | A0 | `POST /agentes/a3/oferta-concluida` | token do A3 |
| A1, A2, A3 | A0 | `/agentes/registrar`, `/agentes/{agente}/sinal` | código de registro, depois token |
| A0 | Groq | API do LLM | chave em Admin → Integrações |

**Por que o A3 tem dois canais com o A0?** O que passa por `/tarefas` fica gravado no monitor de tráfego. O resultado
do teste vai por `/interno`, que não é gravado.

## 6. Como o A0 escolhe o agente

```mermaid
flowchart TD
  M["Mensagem no chat"] --> X{"Tem anexo?"}
  X -- sim --> A1["A1: atestado"]
  X -- não --> R{"Sinal de risco à vida?"}
  R -- sim --> S["CVV 188 / SAMU 192<br/>e alerta ao RH"]
  R -- não --> T{"Estresse, retorno,<br/>psicólogo ou ajuda?"}
  T -- sim --> A3["A3: acompanhamento"]
  T -- "ambíguo" --> E["A0 pergunta antes"]
  T -- não --> K["Palavra-chave do assunto<br/>ou, sem ela, o LLM"]
  K --> A1
  K --> A2["A2: dúvidas"]
  K --> O["RH, menu ou fora do escopo"]
```

Os botões do A3 vão direto para ele. Só relato da própria pessoa aciona o A3: "meu colega está estressado" não.

## 7. Fluxos do A3

### 7.1 Teste de estresse

```mermaid
sequenceDiagram
  actor P as Colaborador
  participant A0
  participant A3
  participant F as Formulário e MLP
  P->>A0: Estou estressado no trabalho
  A0->>A3: estresse_relatado
  A3-->>A0: oferta do teste
  A0-->>P: acolhimento e botão do teste
  P->>A0: clica no botão
  A0->>A3: pede um link novo
  A3-->>A0: token de 30 minutos
  A0-->>P: redireciona para a porta 8200
  P->>F: abre o teste
  F->>A3: o token vale?
  P->>F: responde às 8 perguntas
  F->>F: MLP calcula
  F->>A3: só a classificação
  A3->>A0: teste concluído
  A0->>A3: pede o texto e registra o encaminhamento
  A0-->>P: resultado aparece no chat
```

| Resultado | O que acontece |
|---|---|
| sem estresse | mensagem de incentivo; nenhum encaminhamento |
| com estresse | abre um encaminhamento ao psicólogo e avisa a Saúde Ocupacional, sem contar o resultado |
| MLP falhou | avisa que não conseguiu processar e oferece contato; nunca inventa |

O chat busca mensagens novas a cada 2 segundos. Se o aviso do A3 se perder, o resultado aparece quando a pessoa voltar ao chat.

### 7.2 Retorno ao trabalho

| A pessoa diz | O que acontece |
|---|---|
| "Volto do afastamento na segunda" | confirma a data por botão e guarda como **prevista** |
| "Voltei do afastamento hoje" | guarda como **confirmada**; e-mail de boas-vindas agora e lembrete em 7 dias |
| "Voltei do trabalho" | pergunta se foi de um afastamento |
| "Recebi o e-mail" | marca o e-mail como confirmado |

### 7.3 Psicólogo e contato humano

| A pessoa diz | O que acontece | Quem atende em `/acompanhamento` |
|---|---|---|
| "Quero falar com um psicólogo" | abre o encaminhamento, mesmo sem teste | login `tst` |
| "Não quero a consulta" | marca como recusada; mantém o contato humano | — |
| "Quero conversar com alguém" | pede confirmação e abre o pedido | RH (sobrecarga, organização e outros) ou `tst` (saúde, retorno) |

### 7.4 E-mails e avisos

A cada minuto, e logo depois de cada ação, o A0 pergunta ao A3 o que há para enviar (job `saidas_a3`). O A0 envia e devolve o
estado. Sem e-mail confirmado, ou se a pessoa só aceita avisos no painel, fica `falha_envio` com o motivo.

### 7.5 Estados

```
Teste:     pendente → concluida
Consulta:  pendente_agendamento → agendado → realizado      (ou cancelado / recusado_pelo_colaborador)
Contato:   aberta → primeiro_contato → encerrada
E-mail:    agendado → enviado → confirmado_pelo_colaborador (ou falha_envio / cancelado)
```

## 8. Banco

Um único PostgreSQL (`sinergia`). Cada serviço entra com o seu papel:

| Serviço | Papel | Alcance |
|---|---|---|
| A0 | `a0_orquestrador` | conversas, casos e configuração; **não lê as tabelas `apoio.a3_*`** |
| A1 | `a1_recepcao` | atestados |
| A2 | — | o contêiner não recebe acesso ao banco; usa uma base local de documentos |
| A3 | `a3_apoio` | esquema `apoio`; só leitura no cadastro e nos relatórios |
| Formulário | — | sem banco |

Tabelas novas, em `apoio` (migração 0010):

| Tabela | Guarda |
|---|---|
| `a3_evento` | pedidos já processados (evita duplicar) |
| `a3_oferta_teste` | testes oferecidos e a classificação |
| `a3_retorno` | datas prevista e confirmada |
| `a3_consulta` | encaminhamentos ao psicólogo |
| `a3_contato` | pedidos de contato |
| `a3_comunicacao` | e-mails e seus estados |
| `a3_notificacao` | avisos ao RH e à Saúde Ocupacional |
| `a3_transicao` | histórico de mudanças |

## 9. Privacidade

- As **respostas** do teste não são gravadas. A **classificação** fica só no A3 e é apagada após 30 dias.
- O chat grava apenas `[resultado do teste enviado ao colaborador]`; o texto vem do A3 na hora de exibir.
- O resultado não vai para o LLM, os logs, o Langfuse nem o monitor de tráfego.
- O RH não vê as consultas. A Saúde Ocupacional vê o encaminhamento, sem saber se veio de teste ou de pedido.

## 10. O que ainda é simulado ou está desligado

- **Seis ações antigas do A3** (confirmar atestado, conferir ponto, alertas, dados do RH) ainda respondem com modelos prontos.
- **O LLM próprio do A1** está em modo simulado (`A1_MODO_LLM=mock`).
- **Jobs desligados:** `rotina_a3`, `lembretes_pausa` e `recomendacao`.
- **E-mails** vão para o Mailpit, não para caixas reais.
- **A MLP tende a dar "associado ao estresse"**: 91% num sorteio de 5.000 respostas. Precisa de revisão.

## 11. Se algo falhar

| Sintoma | Primeiro passo |
|---|---|
| chat não abre | `docker logs --tail 50 sinergia2-a0-1` |
| "acompanhamento indisponível" | `curl localhost:8103/saude` e Admin → Agentes (o A3 precisa estar aprovado) |
| o teste não abre | `curl localhost:8200/saude`; a porta 8200 precisa estar liberada na rede |
| o resultado não aparece | recarregue o chat; depois `docker logs --tail 50 sinergia2-agentes-agente-a3-1` |
| e-mail não chega | abra `http://localhost:8025` e confira o job `saidas_a3` |

Para reconstruir só o A3 e o formulário, sem tocar em A1 e A2:

```bash
docker compose --env-file .env --env-file agentes_sim/.env -f agentes_sim/docker-compose.yml up -d --build --no-deps agente-a3 a3-formulario
```

Não use `make agentes` para isso: ele reconstrói A1 e A2 também.

## 12. Onde está o código

| Parte | Pasta ou arquivo |
|---|---|
| A3 | `agentes_sim/agente_sim/modelos/A3-sinergia/src/agente_a3/` |
| Textos do A3 | `modelos_mensagem.json`, na pasta acima |
| Formulário e MLP | `agentes_sim/agente_sim/modelos/A3/sinergia-testes-estresse/` |
| Como o A0 reconhece as frases | `servicos/a0/roteamento/acompanhamento.py` |
| Conversa e exibição do resultado | `servicos/a0/grafo/acompanhamento.py` |
| Envio de e-mails e avisos | `servicos/a0/entrega/acompanhamento.py` |
| Página do RH e da Saúde Ocupacional | `servicos/a0/web/acompanhamento.py` |
| Banco | `db/migracoes/0010_a3_acompanhamento.sql` |
| Variáveis e testes | `docs/A3-ACOMPANHAMENTO.md` |
