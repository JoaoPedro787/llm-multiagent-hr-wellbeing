# SinergIA 2 — atalhos. Veja docs/COMO_RODAR.md (observabilidade: tools-agent-ops.md).
NUCLEO  = docker compose
AGENTES = docker compose --env-file .env --env-file agentes_sim/.env -f agentes_sim/docker-compose.yml
OBS     = docker compose --env-file observabilidade/.env -f observabilidade/docker-compose.yml
OBS_INSTR = observabilidade/.env.instrumentacao
# Os testes rodam no computador (fora dos contêineres) e alcançam os serviços por localhost.
TESTE_ENV = DB_HOST=localhost SMTP_HOST=localhost A0_URL_PUBLICA=http://localhost:8000
PYTEST = $(TESTE_ENV) uv run --all-extras pytest -q

.PHONY: up agentes a1-console a2-indice a2-console tudo down reset status logs logs-init logs-a0 restaurar-demo contratos \
        teste teste-unit teste-banco teste-dados teste-agentes teste-integracao teste-e2e teste-tela lint css

up:            ## sobe o núcleo (banco, carga, A0, Mailpit, Adminer)
	$(NUCLEO) up -d --build

agentes:       ## sobe A1-Sinergia, A2-Sinergia e A3 simulado (núcleo precisa estar no ar)
	$(AGENTES) build a1-sinergia
	$(AGENTES) --profile retorno-a1 stop agente-a1
	$(AGENTES) up -d --build

a1-console:    ## sobe o painel local do A1-Sinergia em 127.0.0.1:8101
	$(AGENTES) up -d --build --no-deps a1-console

a2-indice:     ## prepara o índice do A2 com as bases da imagem
	$(AGENTES) run --rm --build --no-deps a2-console python -m agente_a2 ingerir

a2-console:    ## abre o chat próprio do A2 em 127.0.0.1:8112 no host Linux
	$(AGENTES) run --rm --no-deps a2-console

tudo: up agentes

down:          ## para tudo, mantém os dados (inclusive a observabilidade, se estiver no ar)
	-$(AGENTES) --profile retorno-a1 --profile console-a1 --profile retorno-a2 --profile console-a2 down
	-@if [ -f observabilidade/.env ]; then $(OBS) down; fi
	$(NUCLEO) down

reset:         ## para tudo e APAGA os volumes (banco, arquivos, histórico dos agentes); os dados da observabilidade ficam
	-$(AGENTES) --profile retorno-a1 --profile console-a1 --profile retorno-a2 --profile console-a2 down -v
	-@if [ -f observabilidade/.env ]; then $(OBS) down; fi
	$(NUCLEO) down -v

status:
	$(NUCLEO) ps
	-$(AGENTES) ps

logs:
	$(NUCLEO) logs -f --tail=100

logs-init:
	$(NUCLEO) logs -f db-init

logs-a0:
	$(NUCLEO) logs -f --tail=200 a0

restaurar-demo: ## faz backup e recria os dados fictícios (só em desenvolvimento)
	$(NUCLEO) run --rm db-init python -m db_init.restaurar

contratos:     ## exporta o JSON Schema do envelope para docs/contratos/
	uv run --all-extras python -m sinergia_contratos.exportar

css:           ## compila o Tailwind localmente (precisa do binário em ~/.cache/sinergia2/tailwindcss)
	~/.cache/sinergia2/tailwindcss -i servicos/a0/static/css/entrada.css -o servicos/a0/static/css/app.css

teste: lint teste-unit teste-banco teste-dados teste-agentes teste-multiplas teste-atestado-teste teste-integracao teste-e2e

teste-unit:
	$(PYTEST) testes/unitarios

teste-banco:
	$(PYTEST) testes/banco

teste-dados:
	$(PYTEST) testes/dados

teste-agentes:
	$(PYTEST) testes/agentes

teste-a3:      ## acompanhamento, num banco de laboratório (docs/A3-ACOMPANHAMENTO.md)
	SINERGIA_LAB=1 DB_HOST=127.0.0.1 DB_PORTA=$${DB_PORTA_LAB:-5544} $(PYTEST) testes/acompanhamento

medir-protecao:  ## mede o detector de dados sensíveis nas frases fictícias
	docker run --rm --network none -v $(CURDIR)/testes/protecao:/t:ro -e PYTHONPATH=/app sinergia2-presidio python -W ignore /t/medir.py /t/frases.json /t/frases_conferencia.json

teste-multiplas:  ## várias intenções numa mensagem do chat (A0 em memória, agentes falsos; núcleo no ar)
	$(PYTEST) testes/multiplas_intencoes

teste-atestado-teste:  ## atestado fictício em PDF (regras, PDF e rotas; as rotas precisam do núcleo no ar)
	$(PYTEST) testes/atestado_teste

teste-integracao:
	$(PYTEST) testes/integracao

teste-e2e:
	$(PYTEST) testes/e2e

teste-tela:
	@echo "Testes de tela (Playwright) são opcionais e não foram incluídos nesta construção."

lint:
	uv run ruff check .

# Use PG* ou PGSERVICE para selecionar o banco e o papel de leitura.
MONITOR = uv run --locked --extra app python scripts/monitoramento/monitor.py
.PHONY: monitor-trafego monitor-casos monitor-agentes

monitor-trafego:
	$(MONITOR) trafego $(ARGS)

monitor-casos:
	$(MONITOR) casos $(ARGS)

monitor-agentes:
	$(MONITOR) agentes $(ARGS)

# ------------------------------------------------------------------------------------------------
# Observabilidade (opcional): Langfuse, Prometheus, Grafana e cAdvisor. Guia: tools-agent-ops.md.
.PHONY: obs-config obs-rede obs-up obs-down obs-status obs-logs obs-reiniciar obs-ligar obs-desligar \
        obs-dashboards obs-verificar tudo-obs teste-obs

obs-config:    ## gera observabilidade/.env e observabilidade/.env.instrumentacao (segredos locais, fora do Git)
	bash observabilidade/configurar.sh

obs-rede:      ## garante a rede sinergia2-rede (criada pelo núcleo; criada aqui só se o núcleo nunca subiu)
	@docker network inspect sinergia2-rede >/dev/null 2>&1 || docker network create \
	  --label com.docker.compose.project=sinergia2 --label com.docker.compose.network=rede sinergia2-rede

obs-up: obs-config obs-rede ## sobe SÓ a observabilidade (não mexe no núcleo nem nos agentes)
	$(OBS) up -d

obs-down:      ## para SÓ a observabilidade (mantém os dados)
	$(OBS) down

obs-status:
	$(OBS) ps

obs-logs:
	$(OBS) logs -f --tail=100

obs-reiniciar: ## reinicia os serviços de observabilidade (ex.: make obs-reiniciar S=grafana)
	$(OBS) restart $(S)

obs-ligar: obs-config ## liga métricas e traces no A0 e nos agentes (recria só os contêineres que mudaram)
	sed -i 's/^OBS_METRICAS=.*/OBS_METRICAS=1/; s/^OBS_LANGFUSE=.*/OBS_LANGFUSE=1/' $(OBS_INSTR)
	$(NUCLEO) up -d
	$(AGENTES) up -d

obs-desligar:  ## desliga a instrumentação no A0 e nos agentes (o sistema segue igual)
	@if [ -f $(OBS_INSTR) ]; then sed -i 's/^OBS_METRICAS=.*/OBS_METRICAS=0/; s/^OBS_LANGFUSE=.*/OBS_LANGFUSE=0/' $(OBS_INSTR); fi
	$(NUCLEO) up -d
	$(AGENTES) up -d

obs-dashboards: ## regenera os JSON dos dashboards do Grafana a partir do gerador
	python3 observabilidade/grafana/gerar_dashboards.py

obs-verificar: ## confere endpoints: saúde, alvos do Prometheus e métricas internas
	bash observabilidade/verificar.sh

tudo-obs: up agentes obs-up obs-ligar ## sistema completo com observabilidade

teste-obs:     ## testes da camada (unitários + fumaça ponta a ponta com a telemetria)
	$(PYTEST) testes/unitarios/test_observabilidade.py testes/observabilidade
