# Changelog

## Várias intenções: revisão (2026-12-11)
- Pedido sem palavra-chave exata ("Quais EPIs…") não é mais engolido pelo vizinho (`segmentar.agrupar`); palavras-chave
  aceitam plural só na separação de pedidos; as regras conferem o LLM quando ele junta assuntos diferentes.
- Anexo + pergunta: o anexo vai só à subtarefa de atestado (a1.processar_documento); a pergunta segue sozinha.
- Subtarefa com id estável; títulos para o colaborador ("Equipamentos de proteção", "Envio de atestado"…); botões e
  conferência do documento dentro do bloco, com o id da subtarefa: só o bloco respondido avança, clique repetido não repete.

## Atestado de teste em PDF (2026-12-11)
- Botão "Gerar atestado de teste" em Meus atestados e em Registrar ausência (só com `AMBIENTE=desenvolvimento` ou
  `homologacao`; fora disso o botão some e as rotas respondem 404). Página `/atestado-teste`: nome da sessão em
  somente leitura, período como único campo editável, validação e duração no servidor; `POST /atestado-teste/pdf`
  devolve `atestado-teste.pdf` sem abrir caso nem chamar agente.
- PDF escrito à mão (sem dependência nova): carimbo "DOCUMENTO SEM VALIDADE — PARA TESTE" no topo, rodapé e margem,
  emissor e assinatura fictícios, sem conselho/registro, sem CID; rótulos que o extrator do A1 reconhece.
- Testes: `testes/atestado_teste/` (`make teste-atestado-teste`).

## Várias intenções na mesma mensagem do chat (2026-12-11)
- Causa: o roteamento escolhia um assunto só (primeira palavra-chave pela ordem: "Atestado" vencia "Férias e benefícios")
  e o grafo guardava uma rota e um despacho; o segundo pedido era descartado.
- `roteamento/segmentar.py` (pontos de corte, agrupamento sem LLM, contexto compartilhado mínimo) e `llm.segmentar_pedidos`
  (separação pelo significado). `grafo/multiplos.py`: subtarefa por pedido pelos nós de sempre, resposta única com uma
  seção por pedido, falha/confirmação/espera por seção, retomada sem repetir chamadas. Sem migração; contratos iguais.
- Testes: `testes/unitarios/test_segmentar.py`, `testes/multiplas_intencoes/` (chat em memória, agentes falsos) e
  `testes/e2e/test_multiplas_intencoes.py` (A0, A1, A2 e LLM de verdade).

## Proteção de dados, fase 1 (2026-12-10)
- Detector de dados sensíveis (Microsoft Presidio em português) num contêiner isolado; o A0 examina as trocas com o A1
  em segundo plano, sem alterá-las. Página Admin → Proteção de dados. Migração 0011. Guia: `docs/PROTECAO-DADOS.md`.

## A3 Acompanhamento (2026-12-10)
- O A3 simulado deu lugar a um serviço próprio (`agentes_sim/agente_sim/modelos/A3-sinergia`), sem LLM: teste de estresse,
  retorno ao trabalho, pedido de contato e encaminhamento ao psicólogo. As seis ações antigas seguem simuladas dentro dele.
- Formulário do teste (`modelos/A3/sinergia-testes-estresse`, porta 8200) com link de uso único vindo do chat e o visual do SinergIA.
- A0: ação `a3.acompanhar`, página Acompanhamento (RH e Saúde Ocupacional), job `saidas_a3`, checagem de risco à vida antes
  de oferecer o teste. Migração 0010. Guia: `docs/A3-ACOMPANHAMENTO.md`.

## AgentOps, etapa 1 — Observabilidade e monitoramento (2026-12-07)
- Pacote `pacotes/sinergia_observabilidade` (opcional, no-op quando desligado): métricas Prometheus em porta interna
  9464, traces no Langfuse 5.3 (OpenTelemetry, W3C `traceparent`), máscara de privacidade por lista de permissões.
- A0: span por execução do grafo (nós e decisões das arestas pelo callback do LangChain), por chamada a agente e no chat
  do RH; métricas por agente/ação/resultado e falhas de comunicação. Sem mudança de lógica, prompts, contratos ou portas.
- A1, A2 e A3 instrumentados sem editar o código deles (lançador `servir` + adaptadores: OCR, extração, RAG, embeddings).
  A2 ganhou `Dockerfile.integracao` (contexto na raiz); versões dos pacotes existentes do A1/A2 inalteradas.
- Pilha separada `observabilidade/` (projeto `sinergia2-obs`): Langfuse 4.94 self-hosted, Prometheus 3.16, Grafana 13.0
  com 3 dashboards provisionados, cAdvisor 0.61. Portas só em 127.0.0.1 (3000, 3001, 9090).
- Alvos `make obs-*`, `tudo-obs`, `teste-obs`; testes unitários (10) e fumaça ponta a ponta. Guia: `tools-agent-ops.md`.

## Fase 9 — Acabamento (2026-11-24)
- Revisão visual das telas no celular (390 px) e no desktop (1440 px) com capturas do Chrome sem janela; correções
  (item ativo do menu, nomes dos tipos de atestado, total de alertas, rótulo do modo).
- `docs/COMO_RODAR.md`, `docs/ROTEIRO_DE_TESTE.md` (14 roteiros), `docs/ARQUITETURA.md` (inclui agente em outro computador), `docs/FRONTEND.md`, README.
- Restaurar demonstração pela tela do admin conferido (backup + recriação, agentes continuam aprovados).
- Do zero (`make reset && make up && make agentes`): `make teste` verde — 263 testes.

## Fase 8 — LLM (2026-11-24)
- Cliente único `a0/llm.py` (langchain-groq, saída estruturada `json_schema` validada por Pydantic, até 2 repetições em 429/5xx pelo SDK,
  modo falso sem chave), usado na classificação de assuntos, no chat do RH e na decisão das exceções (com regra de reserva).
- Testar conexão lista os modelos em `{url_base}/models` e confere os configurados; chamadas registradas (modelo, tokens, latência, falso).
- Testes unitários com a Groq simulada.

## Fase 7 — Agendador e chat do RH (2026-11-24)
- Jobs com Executar agora testados (os que chamam agentes aparecem no tráfego; a rotina do A3 gera avisos, alertas e trata `prazo_legal` e `alerta.sem_resposta`).
- Chat de dados do RH: intenções por palavra-chave (LLM se ambíguo), tabelas do A3, normas do A2, ações com confirmação, rastro em cada resposta.
- Resultado assíncrono no chat do RH (modo manual) publicado na conversa.

## Fase 6 — Painéis (2026-11-24)
- RH: início com os números do dia, casos (linha do tempo, baixa do original, retomar acompanhamento), alertas, médicos e clínicas
  (incluir, editar, desativar, importar CSV), modelos de mensagem (editor com pré-visualização), colaboradores (busca e ficha).
- Admin: usuários (proteções: não se desativar, nunca sem admin), assuntos (ordem, Testar roteamento, aviso de palavra repetida),
  integrações (Groq com chave mascarada e Testar; SMTP), parâmetros, agendamentos (Executar agora), histórico, restaurar demonstração.
- Dashboards Chart.js com recorte por perfil (gestor só os seus setores) e grupo mínimo; migração 0007 (`vw_alertas_resumo`).
- Testes: cada perfil em cada página (403 no resto), roteiros 12–14.

## Fase 5 — Conversa e casos (2026-11-24)
- Roteamento por assuntos (botão/anexo → palavra-chave → LLM → menu); mensagem sensível, falar com o RH, fora do escopo.
- Grafo LangGraph da conversa com checkpoint no PostgreSQL e `interrupt`/`resume` para respostas assíncronas.
- Chat (balões, anexo, chips, "aguardando o agente", conferir/corrigir campos, rastro), formulário em 3 passos, Meus atestados.
- Fila de validação do RH (validar, validar e adicionar à lista, pedir correção, rejeitar) e caixa de mensagens do RH.
- Entregas no painel e por e-mail (Mailpit) com link "marcar como lida"; Mensagens; Meus dados com confirmação de e-mail por código.
- `make teste-unit` (67) e `make teste-e2e` (roteiros 1–9).

## Fase 4 — Núcleo do A0 (2026-11-24)
- Login (Argon2id, bloqueio após 5 falhas, mesma mensagem para tudo), sessão no servidor, CSRF, aviso de privacidade, troca de senha.
- Layout base com a identidade SinergIA (barra lateral, menu por perfil, modo escuro, toasts), CSP sem `unsafe-inline` em scripts.
- Cadastro dos agentes com código, aprovação, desativação, edição da conexão (http/https, certificado, tempos), Testar conexão, TAREFA de teste.
- Cliente REST síncrono/assíncrono com repetição em erro de rede; `POST /agentes/resultados` idempotente; expiração; link de arquivo (15 min).
- Tráfego entre agentes (atualiza a cada 2 s, filtros, JSON lado a lado) e Saúde do sistema.
- Máquina de estados e tabela de eventos como dados; processador de resultados; fila de entrega (painel/e-mail); agendador; cliente LLM com modo falso.
- `make teste-integracao` (21 testes).

## Fase 3 — Contratos e agentes simulados (2026-11-24)
- `sinergia_contratos`: envelope `sinergia/1` (Tarefa, Resultado, Saída, Evento...), catálogo de ações e eventos, JSON Schema (`make contratos`).
- `agente_sim`: `/tarefas` (síncrono e assíncrono), `/saude`, `/cartao`, cadastro e sinal de vida, console HTMX, 37 modelos de resposta.
- Imagem `sinergia2-agente-sim` e `agentes_sim/docker-compose.yml` (A1 :8101, A2 :8102, A3 :8103).
- Uma TAREFA de exemplo por ação em `testes/tarefas_exemplo/`; `make teste-agentes` (17 testes).

## Fase 2 — Dados fictícios (2026-11-24)
- Gerador `servicos/dados_ficticios` (SEED=42, datas relativas): empresa, 400 colaboradores, ponto, férias, atestados,
  SST, EPIs, benefícios, bem-estar, alertas, histórico do A0 (30 casos, tráfego, conversas, caixa do RH, entregas).
- Configuração inicial: assuntos (4 fixos + 6 editáveis), agentes, código de registro dev, integrações, modelos, jobs, parâmetros.
- Padrões plantados A3.1–A3.7 documentados em `docs/BANCO.md`.
- `python -m db_init.restaurar` (backup + recriação). `make teste-dados` (52 testes).

## Fase 1 — Banco (2026-11-24)
- Migrações 0001–0006: schemas, tabelas de todos os donos, triggers de só inserção, visões de `relatorio` com grupo mínimo.
- Papéis `a0_orquestrador`, `a1_recepcao`, `a2_bem_estar`, `a3_apoio`, `rh_consulta`, `carga_dados`, `manutencao` e `db/permissoes.sql`.
- `db-init` aplicando papéis, migrações (com hash), permissões e data de referência.
- `make teste-banco`: matriz de acesso, triggers, GRANT por coluna, grupo mínimo, controle de migrações.
- `docs/BANCO.md` com diagrama e matriz de acesso.

## Fase 0 — Preparação (2026-11-24)
- Repositório, `CLAUDE.md`, estrutura de pastas, `.env.example`, `Makefile`.
- Compose do núcleo (`db`, `db-init` provisório, `a0`, `mailpit`, `adminer`) na rede `sinergia2-rede`.
- Imagem `sinergia2-app` com Tailwind 4 compilado no build (CLI standalone, sem Node).
- Página de boas-vindas do A0 com o logotipo SinergIA e as cores da marca; `GET /saude`.
- Bibliotecas de frontend e fontes dentro do projeto; versões verificadas e fixadas; modelos da Groq atualizados.
