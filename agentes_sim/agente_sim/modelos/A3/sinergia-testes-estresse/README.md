# SinergIA - Testes de Estresse

Aplicação web (Python + Flask, em Docker) que estima a presença de estresse ocupacional a partir de respostas sobre o contexto de trabalho, usando a MLP **39 → 8 (ReLU) → 1 (sigmoid)** já treinada no notebook `MLP_Estresse_Ocupacional.ipynb`. Nenhum peso, variável ou pré-processamento foi alterado.

> O resultado é uma estimativa preditiva, não um diagnóstico clínico.

## Execução

```bash
# 1. verificar se a porta 8200 está livre (nenhuma saída = livre)
ss -ltn | grep ':8200 '

# 2. construir e subir
docker compose up -d --build

# 3. acessar
#    http://localhost:8200
```

Se a porta 8200 estiver ocupada, use outra sem editar arquivos:

```bash
SINERGIA_ESTRESSE_PORTA=8210 docker compose up -d --build
```

Comandos úteis:

| Ação | Comando |
|---|---|
| Ver estado e saúde | `docker compose ps` |
| Ver logs | `docker compose logs -f` |
| Parar | `docker compose down` |
| Reconstruir após mudanças | `docker compose up -d --build` |

O serviço tem nome, rede e container próprios (`sinergia-testes-estresse`) e não altera outros serviços do SinergIA.

## Estrutura

```
sinergia-testes-estresse/
├── app/
│   ├── main.py                  # rotas Flask (páginas + API)
│   ├── avaliacao.py             # validação, inversão dos itens (-), médias, vetor, JSON da avaliação
│   ├── inferencia.py            # MLP em numpy (pesos do notebook, sem alteração)
│   ├── questionario.py          # carrega questionário, papéis das variáveis e metadados
│   ├── modelo/
│   │   ├── mlp_pesos.npz        # W1 (8×39), b1, W2 (1×8), b2 — pesos treinados
│   │   ├── preprocessamento.json# ordem das 39 entradas + mínimo/máximo do Min-Max
│   │   ├── valores_medios.json  # médias de treino (247 pessoas) usadas no preenchimento
│   │   └── metadados.json       # versão, hash dos pesos, importância, métricas
│   ├── dados/questionario_ptbr.json   # 83 perguntas traduzidas + códigos
│   ├── templates/               # base, avaliacao, sobre, _questionario_treinamento, 404
│   └── static/                  # css/estilo.css, js/avaliacao.js, img/icone.svg
├── tests/                       # pytest (inclui referência gerada com PyTorch)
├── ferramentas/gerar_artefatos.py   # gera médias e metadados a partir do modelo treinado
├── requirements.txt  requirements-dev.txt
├── Dockerfile  docker-compose.yml  .dockerignore
└── README.md
```

## API

`POST /api/prever` — respostas na **escala natural** (1 = discordo totalmente … 5 = concordo totalmente). A aplicação inverte os itens (-) antes da rede.

```bash
curl -s -X POST http://localhost:8200/api/prever \
  -H 'Content-Type: application/json' \
  -d '{"respostas": {"JS23":5,"JS32":2,"JS24":5,"JS35":4,"JS30":2,"JS31":3,"JS33":2,"JS36":4},
       "modo": "simplificada", "id_funcionario": null}'
```

- `respostas` (obrigatório): as 8 prioritárias (`JS23, JS32, JS24, JS35, JS30, JS31, JS33, JS36`) e, opcionalmente, complementares.
- `modo` (opcional): `simplificada` ou `detalhada`. Sem ele: `detalhada` se houver complementares, senão `simplificada`.
- `id_funcionario` (opcional): repassado ao JSON; nulo por padrão.
- Respostas para as 6 variáveis de referência fixa são ignoradas (com aviso).
- Erros de validação devolvem HTTP 400 com `erro` e detalhes.

Outras rotas: `GET /api/questionario` (perguntas da avaliação), `GET /api/modelo` (metadados), `GET /saude` (healthcheck).

## Páginas

| Endereço | Conteúdo |
|---|---|
| `/` | Avaliação de estresse (página inicial) |
| `/sobre` | Sobre a aplicação: alcance, metodologia, arquitetura, variáveis, desempenho, limitações e o questionário de treinamento completo (`/sobre#dados-treinamento`) |
| `/avaliacao`, `/questionario` | endereços da versão anterior; redirecionam (301) para `/` e `/sobre#dados-treinamento` |

## Privacidade

Sem banco de dados e sem armazenamento: cada avaliação existe só na resposta HTTP. O log de acesso registra apenas data, método, rota, status e duração; respostas, vetores e resultados nunca são registrados.

## Testes

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

## Pendências

- O build da imagem não foi executado no ambiente de desenvolvimento (sem acesso ao Docker Hub); a aplicação foi testada com o mesmo comando gunicorn do container.
- Tradução feita para esta aplicação; recomenda-se revisão por especialista. As escalas do codebook definem só os extremos; os rótulos intermediários seguem a convenção Likert.
- Os itens JS vêm do Job Satisfaction Survey (P. E. Spector), de uso livre para fins não comerciais de pesquisa e educação; verificar licença antes de uso comercial.
- Persistência das avaliações e integração com a plataforma SinergIA ficam para a próxima versão (o JSON já está pronto para isso).
