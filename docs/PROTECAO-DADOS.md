# Proteção de dados entre A0 e A1 (LGPD)

**Fase 1, no ar: só observa.** Nada é escondido nem bloqueado, e o A1 recebe exatamente o que recebia.

## Como funciona
1. O A0 troca mensagens com o A1 normalmente.
2. Em segundo plano, o A0 examina cada envio e cada resposta:
   - **campos conhecidos** (nome, médico, clínica, documento) por regra, em `servicos/a0/protecao.py`;
   - **texto livre** pelo Presidio (contêiner `presidio`).
3. O banco guarda campo, tipo e quantidade. **Nunca o valor.**
4. O resultado aparece em **Admin → Proteção de dados** (`/admin/protecao`).

Se o Presidio cair, a conversa segue e a página mostra "sem análise completa".

## Isolamento
O contêiner não tem porta publicada, internet, acesso ao banco nem log do texto. Só o A0 fala com ele, pela rede `protecao`.

## Qualidade medida (`make medir-protecao`)
| Conjunto | Achou | Alarmes falsos |
|---|---|---|
| `frases.json` (usado para criar as regras) | 24 de 25 | 0 de 17 frases sem dado |
| `frases_conferencia.json`, **antes** de ajustar | **17 de 23** | 0 de 15 |
| `frases_conferencia.json`, depois de ajustar | 22 de 23 | 0 de 15 |

O número honesto é o do meio. Números e contatos saem bem; nomes em minúscula e doenças ditas de modo informal ainda escapam.

## Para a fase 2
- O A1 reage a um telefone no texto: "vou encaminhar ao RH o pedido de atualização do seu contato". Esconder o telefone não pode quebrar isso.
- O histórico da conversa (`historico_resumo`) repete os dados das mensagens anteriores: precisa do mesmo filtro.

## Comandos
```
docker compose up -d --no-deps presidio     # subir
PROTECAO_DADOS=0 no .env e recriar o a0     # desligar a análise
make medir-protecao                         # medir o detector
```
