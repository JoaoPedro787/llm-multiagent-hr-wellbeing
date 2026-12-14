# API da OMS no A1-Sinergia

A integração consulta o catálogo de CID-10 e CID-11 durante a avaliação de um documento e novamente na confirmação. O ponto de entrada é `_resolver_cid_com_fallback`, no serviço de recepção do A1.

No **A1 autônomo**, a consulta depende da política de extração de CID e da configuração do cliente da OMS. No **A1 integrado ao A0**, o adaptador força `politica_extrair_cid=False` e o Compose define `WHO_ICD_ENABLED=false`. Portanto, a integração do portal opera com a consulta desativada.

Referências [serviço de recepção](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/servico.py#L602) · [adaptador do A0](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/api_a0.py#L199) · [Compose dos agentes](agentes_sim/docker-compose.yml#L53).

## Ordem da consulta

1. **Catálogo local.** Quando a política permite extrair CID e há um código, o A1 normaliza o valor, verifica a sintaxe e procura em `afastamento.cid`. Se o código estiver no catálogo, o A1 usa o registro local e encerra a consulta.
2. **Contêiner da OMS.** Se o código estiver ausente do catálogo, o cliente tenta o contêiner `whoicd/icd-api`, quando configurado. Essa consulta usa HTTP sem OAuth. Um resultado encontrado encerra a busca. Uma resposta de código não encontrado para **CID-11** também encerra a busca nessa etapa.
3. **API externa da OMS.** Nos demais casos de fallback, o cliente usa HTTPS se as credenciais estiverem configuradas. Obtém um token por OAuth 2.0 Client Credentials e o reutiliza até perto da expiração. Para **CID-10**, consulta a categoria do código. Para **CID-11**, consulta `codeinfo` e depois a entidade referenciada. A consulta envia o código. O documento e os dados do colaborador ficam no fluxo local do A1.
4. **Resultado.** Um código encontrado na OMS é salvo no catálogo local. Código com sintaxe inválida ou declarado inexistente recebe uma conclusão negativa. Indisponibilidade ou falta de configuração deixa a consulta inconclusiva.

Referências [cliente HTTP da OMS](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/cliente_cid_who.py#L257) · [ordem do fallback](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/cliente_cid_who.py#L521) · [Compose autônomo](agentes_sim/agente_sim/modelos/A1-sinergia/docker-compose.yml).

## Gravação no banco

- **`afastamento.cid`** é o catálogo de referência. Após encontrar o código na OMS, o A1 usa um `INSERT ... ON CONFLICT DO UPDATE` para gravar código, nome, descrição e capítulo. Consultas posteriores podem ser resolvidas no catálogo.
- **`afastamento.cid_restrito`** guarda o vínculo entre o atestado e o CID. A gravação ocorre no fluxo separado de persistência do atestado quando há um código a registrar e a política permite. Consultar um código no catálogo, por si só, não cria o vínculo.
- No modo autônomo em memória, o repositório da sessão desempenha essas funções. O diagrama representa a execução com o repositório PostgreSQL do A1 autônomo.

Referências [gravação no catálogo](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/repositorio.py#L800) · [gravação do vínculo restrito](agentes_sim/agente_sim/modelos/A1-sinergia/src/sinergia/agentes/a1_recepcao/repositorio.py#L1276).

## Diagrama de comunicação e persistência

```mermaid
flowchart TD
    IN["Avaliação ou confirmação no A1"] --> P{"Política permite e há CID?"}
    P -->|Não| FIM["Segue sem validar CID"]
    P -->|Sim| S{"Sintaxe válida?"}
    S -->|Não| INV["Código inválido"]
    S -->|Sim| Q["A1 consulta o catálogo"]
    Q <-->|"SELECT e retorno"| DB[("PostgreSQL · afastamento.cid")]
    Q -->|Encontrado| OK["A1 recebe código validado"]
    Q -->|Ausente| C{"Contêiner configurado?"}
    C -->|Sim| L["Contêiner WHO ICD · HTTP"]
    C -->|Não| E{"API externa configurada?"}
    L -->|Encontrado| U["A1 salva ou atualiza a entrada"]
    L -->|CID-11 não encontrado| NF["Código não encontrado"]
    L -->|Demais casos de fallback| E
    E -->|Não| I["Validação inconclusiva"]
    E -->|Sim| EXT["API externa da OMS · HTTPS e OAuth 2.0"]
    EXT -->|Encontrado| U
    EXT -->|Não encontrado| NF
    EXT -->|Indisponível| I
    U -->|"INSERT ou UPDATE"| DB
    U --> OK
    OK -->|"Quando o atestado é persistido com CID"| R[("PostgreSQL · afastamento.cid_restrito")]
```

O fluxo foi conferido no código e na configuração, sem executar consultas à OMS ou gravar dados.
