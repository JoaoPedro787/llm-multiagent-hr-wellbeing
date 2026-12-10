# A3 — Acompanhamento

Serviço sem LLM. O A0 conversa e reconhece a intenção; o A3 registra e decide; o formulário executa a MLP.

## Caminho do teste
1. A pessoa relata estresse; o A0 acolhe e o A3 registra a oferta.
2. O botão abre `/chat/teste/{id}` no A0, que confere a sessão e redireciona ao formulário com um token de 30 minutos.
3. O formulário roda a MLP e manda ao A3 só a classificação. O A3 avisa o A0, e o resultado aparece no chat em até 2 s.
   Se o aviso se perder, o A0 busca o resultado quando a pessoa volta ao chat.

## Endereços
| Onde | O quê |
|---|---|
| `http://<endereço>:8000/chat` | conversa |
| `http://<endereço>:8000/acompanhamento` | RH: contatos; login da Saúde Ocupacional: consultas e contatos de saúde |
| `http://<endereço>:8200/` | formulário (sem token, funciona sozinho) |
| `127.0.0.1:8103/saude` | saúde do A3 |

## Variáveis (`.env` da raiz)
| Variável | Padrão | Para quê |
|---|---|---|
| `A3_SEGREDO_FORMULARIO` | (obrigatória) | segredo entre A3 e formulário; assina os links |
| `A3_SAUDE_OCUPACIONAL_LOGIN` | `tst` | quem recebe os encaminhamentos |
| `A3_LEMBRETE_DIAS` | 7 | dias até o e-mail de lembrete |
| `A3_RETENCAO_RESULTADO_DIAS` | 30 | quando a classificação é apagada |
| `A3_LINK_MINUTOS` | 30 | validade do link |
| `SINERGIA_URL_PUBLICA`, `SINERGIA_URL_FORMULARIO` | vazio | só se houver um endereço fixo |

Os textos ficam em `A3-sinergia/src/agente_a3/modelos_mensagem.json`.

## Subir só o A3 (sem recriar A1 e A2)
```
docker compose --env-file .env --env-file agentes_sim/.env -f agentes_sim/docker-compose.yml up -d --build --no-deps agente-a3 a3-formulario
```

## Testes (gravam dados: banco separado)
```
docker run -d --name sinergia2-lab-a3 -e POSTGRES_USER=admin -e POSTGRES_PASSWORD=1234 -e POSTGRES_DB=sinergia -p 127.0.0.1:5544:5432 --tmpfs /var/lib/postgresql/data postgres:16
DB_HOST=127.0.0.1 DB_PORTA=5544 CHAVE_MESTRA=<chave de testes/conftest.py> uv run python -m db_init
make teste-a3
docker rm -f sinergia2-lab-a3
```

## Limites conhecidos
- A MLP, com as 8 perguntas, tende a "associado": num sorteio de 5.000 respostas, 91% deram esse resultado, inclusive todas
  neutras. Só respostas claramente positivas dão "não associado". Precisa de revisão de quem treinou o modelo.
- O agendamento da consulta é manual, na página Acompanhamento.
- Reconhecer risco à vida por texto não é infalível.
