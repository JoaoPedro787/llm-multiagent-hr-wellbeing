# Decisões tomadas durante a construção

Formato: contexto → decisão → alternativa considerada.

## Fase 0

**D-0.1 Um projeto uv com extras em vez de workspace com vários membros.**
Contexto: a especificação pede `uv` (workspace) e lista vários pacotes. → Decisão: um único `pyproject.toml` na raiz,
com os pacotes `sinergia_comum`, `sinergia_contratos`, `a0`, `db_init`, `dados_ficticios` e `agente_sim` empacotados
juntos (hatchling) e dois extras (`app`, `agente`) para que a imagem do agente simulado fique leve. Um lock só.
→ Alternativa: workspace com 6 membros e 6 `pyproject.toml` (mais peças, mesmo resultado).

**D-0.2 Modelos padrão da Groq.** Em 24/11/2026 a Groq já desligou `llama-3.1-8b-instant` e `llama-3.3-70b-versatile`
(16/08/2026). → Padrões: rápido `openai/gpt-oss-20b`, principal `openai/gpt-oss-120b`. Ambos configuráveis no painel.

**D-0.3 Versões fixadas.** Python 3.12, FastAPI 0.165, SQLAlchemy 2.1, psycopg 3.3, LangGraph 1.2, langgraph-checkpoint-postgres 3.2,
langchain-groq 1.2, APScheduler 3.11 (a 4.x não é estável), Tailwind 4.3.5 (CLI standalone), HTMX 2.0.11, Alpine 3.17.5,
Chart.js 4.6.2, fontes Inter e Poppins (fontsource 5.3). Tudo no `uv.lock` e em `servicos/a0/static/`.

**D-0.4 Pastas de teste extras.** Além de `unitarios/`, `integracao/`, `e2e/`, existem `testes/banco`, `testes/dados` e
`testes/agentes`, um por alvo do Makefile. → Alternativa: marcadores do pytest numa pasta só (menos claro).

**D-0.5 SinergIA antigo parado.** As portas do sinergia2 (5432, 8000, 8025, 1025, 8080, 8101–8103) estavam ocupadas
pelo sistema anterior; por decisão do usuário, os contêineres antigos foram parados (sem apagar volumes).

**D-0.6 Tailwind v4.** Configuração do tema em CSS (`@theme`) em `servicos/a0/static/css/entrada.css`; classes próprias
reutilizáveis (`btn`) declaradas com `@utility`, as demais em `@layer components`.

## Fase 1

**D-1.1 Permissões fora das migrações.** `db/permissoes.sql` é reaplicado a cada db-init (revoga e concede), em vez
de GRANTs espalhados em migrações. → Mantém a matriz num lugar só e cobre tabelas novas. Alternativa: GRANT em cada migração.

**D-1.2 Grupo mínimo com GROUPING SETS.** As visões entregam os níveis empresa/área/setor já agregados, para que
somar grupos protegidos nunca seja necessário. Contagens protegidas saem como NULL + coluna `_exib` com "menos de 5".

**D-1.3 `online` do agente em visão.** Coluna gerada não pode usar `now()`; `configuracao.vw_agente` calcula.

**D-1.4 Scripts SQL pelo cursor do psycopg.** O migrador executa cada arquivo pelo cursor cru (sem parâmetros) para
que `%` dentro do SQL não seja interpretado como marcador.

## Fase 2

**D-2.1 Gerador em memória + COPY.** O gerador monta todas as linhas com ids explícitos e grava com COPY numa
transação só; depois acerta as sequências. Assim os ids dos padrões plantados são estáveis (atestados 1–14 etc.).

**D-2.2 Um hash de senha para todos.** Os 418 usuários de demonstração recebem o mesmo hash Argon2id de `1234`
(calcular 418 hashes levaria ~20 s). Só desenvolvimento.

**D-2.3 Restauração preserva `configuracao`.** "Restaurar dados de demonstração" limpa cadastro, afastamento,
bem_estar, apoio, orquestracao e langgraph, mas mantém assuntos, agentes aprovados, integrações e jobs: os agentes
continuam aprovados e o que o admin configurou não se perde. As sessões caem (todos entram de novo).

**D-2.4 Anexos do histórico em SVG.** Os casos do histórico vindos do chat têm um "atestado" fictício em SVG
(marcado como DOCUMENTO FICTÍCIO), gravado no volume `arquivos` em `seed/`. Sem biblioteca de imagem.

**D-2.5 Subtipo "relato de avaria" como assunto próprio.** "EPI — relato de avaria" é um assunto editável com intenção
`F5:avaria` (o A0 envia `intencao=F5` e `subtipo=avaria` ao A2), em ordem antes do assunto EPI.

**D-2.6 Indicadores por setor calculados no gerador** (mesma regra da visão de absenteísmo), porque `carga_dados`
não lê o schema `relatorio`.

## Fase 3

**D-3.1 Variantes "virtuais" nos simulados.** `conforme_decisao` e `conforme_intencao` fazem o modo automático seguir
a própria TAREFA (decisão do RH; relato de avaria), para os roteiros funcionarem sem trocar variante à mão.

**D-3.2 Recadastro exige nova aprovação.** Se o A0 não reconhece o token (banco recriado, volume do agente apagado),
o agente se cadastra de novo e volta para "Aguardando aprovação". Mais seguro que reaproveitar a aprovação.

**D-3.3 Mesmo CSS para A0 e consoles.** A imagem do agente compila o mesmo `entrada.css` com os templates dos dois e
copia js/fontes/imagens do A0. Fora do contêiner, o agente usa `servicos/a0/static` direto.

**D-3.4 `X-Sinergia-Teste: 1`** marca a chamada do botão "Testar" do painel (aceita sem token só antes da aprovação).

## Fase 4

**D-4.1 Sem Alpine.js.** A CSP do A0 usa `script-src 'self'` (sem `unsafe-eval`), e o Alpine precisa avaliar
expressões. Os poucos comportamentos de interface (menu no celular, toasts, passos do formulário, tema) ficam em
`static/js/sinergia.js`. HTMX configurado com `allowEval: false`. Estilos inline permitidos (`style-src 'unsafe-inline'`).

**D-4.2 A0 síncrono.** Rotas, banco (SQLAlchemy), chamadas aos agentes (httpx) e o grafo rodam em código síncrono
no threadpool do FastAPI: menos peças que asyncio de ponta a ponta. As reações da tabela de eventos e os e-mails vão
para um ThreadPoolExecutor (`a0/fundo.py`), para a pessoa não esperar o A3.

**D-4.3 TAREFA de teste do painel** usa `thread_id = "teste:<login>"` e nunca é aplicada a casos (só aparece no tráfego).

**D-4.4 Resultado assíncrono atrasado** (depois de EXPIRADA) é aceito e aplicado, com a nota "resposta chegou depois do prazo".

## Fase 5

**D-5.1 Assunto escolhido no menu vale para a próxima mensagem.** Clicar num chip do A2 faz o A0 perguntar "qual é a
sua dúvida?" e guardar o assunto no estado do grafo; a mensagem sensível continua tendo prioridade.

**D-5.2 Saídas do agente na conversa.** No chat, as saídas `mensagem` para a própria pessoa aparecem como balão do
agente; as que sugerem e-mail também viram entrega (painel + e-mail). Fora do chat, tudo vira entrega.

**D-5.3 RESULTADO assíncrono depois que a conversa seguiu.** Se a pessoa mandou outra mensagem antes do agente
responder, o grafo já não está em `aguardar_resultado`; o A0 aplica o resultado do mesmo jeito e publica na conversa.

**D-5.4 Modo manual na resposta 202.** O agente simulado informa `"modo": "manual"` no corpo do 202, para o chat
mostrar a indicação na hora (sem esperar o próximo sinal de vida).

**D-5.5 Anexos.** JPG, PNG, WEBP e PDF até `tamanho_max_arquivo_mb`; SVG enviado por pessoas é recusado. Anexos são
servidos com CSP `sandbox`.

## Fase 6

**D-6.1 Alertas só em leitura no A0.** O A0 não grava em `apoio` (papel sem permissão); a tela de alertas do RH
mostra os alertas do A3 com filtros e destaca os "sem resposta". Tratar o alerta é trabalho do A3 real.

**D-6.2 Dashboards no nível certo.** O dashboard consulta as visões no nível do filtro (empresa, área ou setor) em vez
de somar setores; o gestor vê só os setores dele. Paleta dos gráficos validada para daltonismo (claro e escuro):
violeta da marca, laranja e aqua; toda figura tem "Ver tabela".

**D-6.3 Abrir a ficha do colaborador fica no log de acesso**, como abrir documento de saúde.

## Fase 8

**D-8.1 Validação com chave real pendente.** Este ambiente de construção não tem `GROQ_API_KEY`; o caminho real foi
conferido até a API (a Groq responde 401 com chave falsa, e o A0 mostra "assistente indisponível" + menu). Com uma
chave, o roteiro 5 deve mostrar `llm` no rastro; a lógica está coberta por testes com a Groq simulada.

**D-8.2 Repetição em 429/5xx pelo SDK.** `ChatGroq(max_retries=2)` usa o cliente oficial da Groq, que já respeita
`retry-after`. Erro que sobra vira `LLMIndisponivel` e o sistema segue pelas regras.

**D-8.3 Registro das chamadas em memória** (últimas 50, nas telas Integrações e Saúde) e no log do contêiner. As
decisões nas exceções ficam também em `orquestracao.decisao` e a classificação no rastro da mensagem.

## Fase 9

**D-9.1 Teste de tela (Playwright) não incluído no `make teste`.** É opcional na especificação; a revisão visual foi feita
com capturas do Chrome sem janela durante a construção. `make teste-tela` só explica isso. Ponto de extensão: um
`testes/tela/` com Playwright (`channel="chrome"`) cobrindo login, chat e fila do RH.

## AgentOps, etapa 1 (observabilidade)

**D-O.1 Camada opcional e à prova de falhas.** Sem `observabilidade/.env.instrumentacao` (ou com `OBS_*=0`) nada muda;
com a pilha fora do ar, o envio de spans falha em segundo plano sem afetar a resposta. Detalhes em `tools-agent-ops.md`.

**D-O.2 TracerProvider próprio (não global).** O FastAPI 0.16x liga telemetria OpenTelemetry nativa quando há provider
global; isso criaria spans não exportados no meio da cadeia. O Langfuse recebe um provider só dele.

**D-O.3 Métricas na porta interna 9464.** `/metrics` na porta da aplicação ficaria publicado (A0 em 0.0.0.0:8000).

**D-O.4 Agentes instrumentados por fora.** Lançador `sinergia_observabilidade.servir` + adaptadores, sem editar o
código do A1-Sinergia, A2-Sinergia e do A3 simulado; nas imagens do A1/A2 o `pip freeze` vira restrição para nenhum
pacote existente mudar de versão.

**D-O.5 Privacidade por lista de permissões.** Só valores técnicos saem para o Langfuse; textos, nomes, ids e prompts
viram `[omitido]`; sessão = pseudônimo do `thread_id`; do baggage W3C só atravessa `langfuse_trace_id`.

**D-O.6 PostgreSQL do SinergIA não é fonte do Grafana nesta etapa.** Exigiria visão agregada nova e papel só-leitura;
as contagens por agente já vêm do Prometheus.

## A3 Acompanhamento

**D-A3.1 O resultado do teste não passa pelo A0.** A conversa guarda só um marcador; o texto vem do A3 na hora de exibir,
por rotas internas que não entram no monitor de tráfego. O papel `a0_orquestrador` não lê as tabelas `apoio.a3_*`.

**D-A3.2 Encaminhamento com origem neutra.** Todo aviso diz "Origem: SinergIA": distinguir teste de pedido revelaria o resultado.

**D-A3.3 Na dúvida, segurança.** Relato de sofrimento com qualquer sinal de risco vai ao fluxo sensível (CVV/SAMU), sem teste.
Regras primeiro; o LLM do A0 confere o que elas não veem.

**D-A3.4 Endereço pelo navegador.** O link do teste usa o mesmo endereço por onde a pessoa entrou (localhost ou IP da rede).

## Várias intenções na mesma mensagem

**D-MI.1 Uma subtarefa por pedido, pelos nós de sempre.** O segundo pedido se perdia porque o roteamento devolvia uma
`Rota` só (a primeira palavra-chave pela `ordem`, ou o único assunto escolhido pelo LLM) e o estado do grafo tinha um
`tipo_rota`/`acao`/`despacho`. Agora `grafo/multiplos.py` cria uma subtarefa por pedido e a executa pelos mesmos nós
(responder_a0, abrir_ou_carregar_caso, preparar_a2, despachar, aplicar_resultado, tratar_eventos, acompanhar): valem
as mesmas regras de caso, confirmação, eventos e proteção de dados. Intenção única não passa por nada disso.

**D-MI.2 Segmentar só com indício; o significado decide.** Sem ponto de corte (fim de frase ou conjunção seguida de
abertura de pedido), a mensagem é de intenção única e nada muda (nem custo de LLM). Com ponto de corte, o LLM separa
pelo significado; sem LLM, as regras juntam fragmentos do mesmo assunto e fragmentos sem assunto (na dúvida, um pedido).

**D-MI.3 Contexto mínimo por pedido.** Cada agente recebe o seu pedido e só o que ele precisa do resto da mensagem
(o trecho anterior quando há referência, ou as datas citadas), em `historico_resumo`; nunca o pedido feito a outro agente.

**D-MI.4 Segurança vale para a mensagem inteira.** Palavra sensível ou sinal de risco em qualquer parte → fluxo sensível,
sem dividir. Pedidos do acompanhamento (A3) viram uma subtarefa só, porque o A3 já trata várias intenções numa chamada.

**D-MI.5 Resposta única, atualizada no lugar.** Uma mensagem do A0 com uma seção por pedido (`dados.secoes`), na ordem.
Falha, confirmação ou espera ficam na seção; as demais seguem. Com 202, a resposta sai com o que já há e é reescrita quando
o agente responde. O nó de espera começa pelo `interrupt` (o LangGraph reexecuta o nó ao retomar), então nada se repete.

**D-MI.6 Nenhum pedido some.** Fragmento que é pedido ("Quais…", "Como…", pergunta) nunca vira contexto de outro; sem
assunto, aparece como "Pedido sem assunto identificado". Se as regras reconhecem mais assuntos distintos do que o LLM
devolveu, valem as regras; sem essa evidência, vale o LLM.

**D-MI.7 Anexo só para quem precisa.** Com anexo, o pedido de atestado recebe o arquivo; os outros pedidos não.

**D-MI.8 Resposta ao bloco pelo id da subtarefa.** Botões do bloco levam `subtarefa`; RH e conferência do documento
avançam só esse bloco e não repetem ação já feita.

## Atestado de teste

**D-AT.1 Só fora de produção, pela variável que já existe.** `AMBIENTE` em `desenvolvimento` ou `homologacao`
(`Config.ferramentas_de_teste`); em qualquer outro valor o botão não aparece e as rotas dão 404.

**D-AT.2 Quem é a pessoa vem só da sessão.** O nome é lido de novo a cada geração pelo `id_colaborador` da sessão;
o formulário só tem o período. Campos extras enviados (nome, id, login) são ignorados.

**D-AT.3 Fictício e marcado.** Carimbo nas faixas e na margem (fora dos campos lidos pelo OCR), emissor e assinatura
textual declarados fictícios, sem conselho/número de registro, logotipo ou imagem de assinatura; motivo é um cenário de
teste sem doença. Sem profissional cadastrado, o A1 aponta `PROFISSIONAL_FORA_DA_LISTA` e o caso vai para o RH: o
documento de teste nunca é validado automaticamente.

**D-AT.4 Gerar não é enviar.** A geração não abre caso nem chama agente; o envio é pelo fluxo normal (chat ou formulário).

## Pontos de extensão (fora desta construção)

- **Agentes reais**: implementar o mesmo contrato `sinergia/1` (`POST /tarefas`, `/saude`, `/cartao`), cadastrar com
  código e aprovar; o A0 não muda. Os papéis `a1_recepcao`, `a2_bem_estar`, `a3_apoio` já existem e estão testados.
- **Leitura de documentos (OCR/visão), RAG, redes neurais**: dentro dos agentes reais.
- **Judge**: tabela `orquestracao.avaliacao_judge` pronta.
- **Canais reais (WhatsApp, Teams)**: novo canal em `entrega/servico.py` (hoje PAINEL e EMAIL).
- **A2A, multiempresa, autenticação externa, HTTPS obrigatório**: não implementados.
