A camada de observabilidade está implementada e funcionando. Com ela desligada, o
  Sinergia2 se comporta como antes, e com o Langfuse, o Prometheus e o Grafana fora do ar
  ele continua atendendo normalmente. Testei os dois casos. O guia completo é o
  tools-agent-ops.md, na raiz do projeto.

  O que encontrei antes de mexer

  - A0: FastAPI com um grafo LangGraph de 11 nós e 4 decisões de roteamento. Usa LLM da
    Groq (openai/gpt-oss-20b e openai/gpt-oss-120b), com a chave guardada cifrada no
    banco.
  - A1 e A2 são agentes reais, não simulados como a descrição indicava. O A1 faz OCR e
    extração (está em modo mock de LLM); o A2 faz RAG com embeddings MiniLM e, sem chave
    da Groq, responde de forma extrativa. Só o A3 é simulado.
  - Todos falam com o A0 por POST /tarefas. Não havia nenhuma observabilidade além de logs
    em texto.

  O que foi implementado

  - Langfuse 4.94 instalado localmente, em uma composição Docker separada
    (observabilidade/), junto com Prometheus 3.16, Grafana 13.0 (3 dashboards) e cAdvisor
    0.61.
  - Rastreamento distribuído: uma mensagem que sai do A0 e vai ao A2 aparece como uma
    única trace no Langfuse, mesmo passando por dois containers. A trace mostra:
    - os nós do grafo e as decisões de roteamento;
    - o LLM real com modelo, tokens e latência;
    - no A2, a recuperação de documentos (RAG) e os embeddings; no A1, o OCR.
  - Sem mudar o código do A1, A2 e A3: um lançador instrumenta cada agente por fora e
    depois executa o mesmo comando de antes.
  - No A0, mudei poucas linhas em 5 arquivos. Não alterei a lógica, os prompts, os
    contratos HTTP, o frontend nem as portas.
  - Portas novas, todas só em 127.0.0.1: Langfuse 3000, Grafana 3001, Prometheus 9090. As
    métricas ficam na porta interna 9464, que não é publicada no host. Os senhas e chaves
    são gerados em observabilidade/.env, que fica fora do Git.
  - Privacidade: só valores técnicos vão para o Langfuse. Texto das mensagens, nomes, CPF,
    IDs e prompts aparecem como [omitido], e a conversa é identificada por um pseudônimo.

  Resultados dos testes

  - As suítes existentes deram os mesmos resultados antes e depois. Já havia 11 falhas e
    55 testes pulados antes de eu mexer, e nenhum tem relação com esta mudança.
    - Os testes de integração e e2e são pulados porque esperam os A1/A2 simulados nas
      portas 8101 e 8102 do host, mas hoje rodam os reais, só na rede interna.
  - Testes unitários: passaram de 74 para 84, com 10 testes novos da camada.
  - make teste-obs: 13 aprovados. Cobre o percurso funcional A0→A1, A2 e A3, a coleta do
    Prometheus, a trace distribuída no Langfuse e a ausência de um CPF sintético e do
    texto das mensagens na telemetria.
  - Nas imagens do A1 e do A2, nenhum pacote que já existia mudou de versão; só houve
    acréscimos.
  - O consumo da pilha de observabilidade em repouso é de cerca de 2,3 GB de RAM.

  Pontos que você precisa saber

  - Nada foi commitado. Os arquivos Proposta_testes.md e README-API-OMS.md continuam como
    estavam. Posso commitar se quiser.
  - Não rodei make reset, porque ele apaga dados. Testei a subida com make down, depois
    make obs-up e make up. O make down parou o console do A1, que já estava rodando antes;
    eu o religuei.
  - O custo do LLM não aparece no Langfuse porque ele não conhece o preço dos modelos da
    Groq. É preciso cadastrar o preço nas configurações do Langfuse; o passo a passo está
    no guia, §5.
  - Resultados assíncronos do A3 chegam ao A0 sem o identificador de rastreamento (para
    não alterar o A3) e por isso viram uma trace separada.
  - Usar o sistema já instrumentado: depois de make obs-up, o próximo make up já sobe com
    a instrumentação ligada. Para voltar ao estado anterior, use make obs-desligar.

  Para acessar:
  - Langfuse: http://localhost:3000, usuário admin@sinergia2.local
  - Grafana: http://localhost:3001, usuário admin

  As senhas estão em observabilidade/.env.

